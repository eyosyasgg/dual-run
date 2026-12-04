"""Configure and supervise a disposable compatibility boot."""
import functools
import contextlib
import ctypes
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import uuid

from .storage import run


def cold_boot(folder, env, runtime):
    if runtime:
        ctypes.CDLL(str(runtime / "lib/libhivex.so.0"))
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        sys.path.insert(0, str(runtime / "lib" / version / "site-packages"))
    try:
        import hivex
    except ImportError as exc:
        raise ValueError("Compatibility mode requires Python hivex bindings.") from exc

    store = "::/EFI/Microsoft/Boot/BCD"
    copy = folder / "trial.bcd"
    mcopy = ["mcopy", "-i", "esp.raw"]
    run([*mcopy, store, str(copy)], cwd=folder, env=env)
    hive = hivex.Hivex(str(copy), write=True)

    def child(h, parent, name):
        node = h.node_get_child(parent, name)
        if not node:
            raise ValueError(f"Boot setting {name} is missing from the copied BCD.")
        return node

    manager = "{9dea862c-5cdd-4e70-acc1-f32b344d4795}"

    def elements(h, guid):
        objects = child(h, h.root(), "Objects")
        return child(h, child(h, objects, guid), "Elements")

    mgr = elements(hive, manager)
    default = child(hive, mgr, "23000003")
    key = hive.node_get_value(default, "Element")
    if not key:
        raise ValueError("The copied BCD has no default loader.")
    loader = "{" + str(uuid.UUID(hive.value_string(key))) + "}"
    settings = [(manager, "26000005", 3, bytes(1)),
                (loader, "250000f0", 3, bytes(8))]
    for obj, name, value_type, value in settings:
        parent = elements(hive, obj)
        node = hive.node_get_child(parent, name) or hive.node_add_child(parent, name)
        hive.node_set_value(node, {"key": "Element", "t": value_type, "value": value})
    patched = folder / "menu.bcd"
    hive.commit(str(patched))
    run([*mcopy, "-o", str(patched), store], cwd=folder, env=env)
    check = folder / "verify.bcd"
    run([*mcopy, store, str(check)], cwd=folder, env=env)
    saved = hivex.Hivex(str(check))
    for obj, name, value_type, value in settings:
        node = child(saved, elements(saved, obj), name)
        if saved.value_value(saved.node_get_value(node, "Element")) != (value_type, value):
            raise ValueError("Private Windows boot settings failed readback.")


def limits(background, overlay):
    if background:
        os.nice(5)
    if overlay:
        resource.setrlimit(resource.RLIMIT_FSIZE, (2 * 1024**3,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)


def background_session(command, folder, env, fds, volume_clean=None, *, background=True, overlay=True):
    requests = 0

    def on_signal(sig, frame):
        nonlocal requests
        requests = requests + 1 if sig == signal.SIGINT else max(1, requests)

    with contextlib.ExitStack() as cleanup:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            cleanup.callback(signal.signal, sig, signal.signal(sig, on_signal))
        proc = cleanup.enter_context(subprocess.Popen(
            [*command, "-S", "-qmp", "stdio"], cwd=folder, env=env, pass_fds=fds,
            start_new_session=True, preexec_fn=functools.partial(limits, background, overlay), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True))
        clean = False

        def message(line):
            nonlocal clean
            reply = json.loads(line)
            if reply.get("event") == "SHUTDOWN":
                data = reply.get("data", {})
                clean = data.get("guest") is True and data.get("reason") == "guest-shutdown"
            if reply.get("event") == "BLOCK_IO_ERROR":
                print("Guest disk I/O error:", reply.get("data"), flush=True)
            return reply

        try:
            def request(name):
                proc.stdin.write(json.dumps({"execute": name}) + "\n")
                proc.stdin.flush()
                for line in proc.stdout:
                    reply = message(line)
                    if "error" in reply:
                        raise ValueError(f"QEMU {name} failed: {reply['error']}")
                    if "return" in reply:
                        return

            if "QMP" not in json.loads(proc.stdout.readline() or "{}"):
                raise ValueError("QEMU failed before opening its control channel.")
            request("qmp_capabilities")
            if volume_clean is not None:
                volume_clean[0] = False
            request("cont")
            print("Windows Shut down or Ctrl+C once requests shutdown. Ctrl+C again forces a stop.", flush=True)
            sent = False
            while proc.poll() is None:
                if requests >= 2:
                    request("quit")
                    break
                if requests and not sent:
                    request("system_powerdown")
                    sent = True
                    print("Windows power button pressed. Waiting for shutdown.", flush=True)
                try:
                    proc.wait(timeout=.5)
                except subprocess.TimeoutExpired:
                    pass
        except BrokenPipeError:
            pass
        finally:
            if sys.exc_info()[0] and proc.poll() is None:
                proc.terminate()
        if proc.wait():
            raise ValueError("QEMU exited with an error.")
        for line in proc.stdout:
            message(line)
        if volume_clean is not None and not volume_clean[0]:
            volume_clean[0] = clean and requests < 2
