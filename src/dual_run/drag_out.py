"""Session-private Explorer drag offers for the QEMU GTK viewer."""
import contextlib
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import re
import secrets
import shutil
import socketserver
import subprocess
import tempfile
import threading
from urllib.parse import unquote

LIMIT = 16 * 1024**2


def tools_image(folder, key, env):
    image = folder / "tools.img"
    with image.open("xb") as out:
        out.truncate(4 * 1024**2)
    key_file = folder / "key.txt"
    key_file.write_text(key, encoding="ascii")
    subprocess.run(["mformat", "-i", image, "-v", "DUALRUN", "::"], env=env, check=True)
    app = Path(__file__).with_name("Transfer.exe")
    subprocess.run(["mcopy", "-i", image, app, key_file, "::/"], env=env, check=True)
    return f"if=none,id=dragtools,format=raw,readonly=on,file={image}"


class Requests(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def reply(self, status, data=b""):
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def gesture(self):
        try:
            return (self.server.folder / "press").read_text().strip()
        except FileNotFoundError:
            return ""

    def do_GET(self):
        if self.headers.get("Host") != "10.0.2.4:8765":
            return self.reply(403)
        if self.path == "/ready" and self.headers.get("X-Dual-Run") == self.server.key:
            print("Windows Explorer drag agent ready.", flush=True)
            return self.reply(200)
        if self.path == "/gesture" and self.headers.get("X-Dual-Run") == self.server.key:
            gesture = self.gesture()
            return self.reply(200 if gesture else 409, gesture.encode())
        self.reply(404)

    def do_PUT(self):
        if (self.headers.get("Host") != "10.0.2.4:8765" or
                self.headers.get("X-Dual-Run") != self.server.key):
            return self.reply(403)
        match = re.fullmatch(r"/offer/([0-9a-f-]{36})/([^/?]+)", self.path)
        if not match or match[1] != self.gesture():
            return self.reply(409)
        try:
            name = unquote(match[2], errors="strict")
            size = int(self.headers.get("Content-Length", "-1"))
            if (name in ("", ".", "..") or "/" in name or "\\" in name or
                    any(ord(c) < 32 for c in name) or len(name.encode()) > 255 or not 0 <= size <= LIMIT):
                return self.reply(400)
            folder = self.server.folder
            if shutil.disk_usage(folder).free < size + 32 * 1024**2:
                return self.reply(507)
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                file = Path(tmp) / name
                with file.open("xb") as out:
                    while size:
                        chunk = self.rfile.read(min(size, 65536))
                        if not chunk:
                            return self.reply(400)
                        out.write(chunk)
                        size -= len(chunk)
                if self.gesture() != match[1]:
                    return self.reply(409)
                # The directory rename publishes a single complete file for this press.
                Path(tmp).rename(folder / match[1])
            print(f"Explorer offered {name!r} to the viewer.", flush=True)
            self.reply(201)
        except (ValueError, OSError):
            self.reply(400)


@contextlib.contextmanager
def native_drag(env, *, network=False):
    cc = shutil.which("cc")
    if not cc or not shutil.which("pkg-config") or not shutil.which("socat"):
        raise ValueError("--drag-out requires cc, pkg-config, GTK 3 headers and socat.")
    with tempfile.TemporaryDirectory(prefix="dual-drag-", dir="/tmp") as tmp:
        folder = Path(tmp)
        module = folder / "dualdrag.so"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "gtk+-3.0"], text=True).split()
        subprocess.run([cc, "-shared", "-fPIC", "-O2", "-o", str(module),
                        str(Path(__file__).with_name("viewer_drag.c")), *flags], check=True)
        with socketserver.UnixStreamServer(str(folder / "stream"), Requests) as server:
            server.folder = folder
            server.key = secrets.token_hex(16)
            drive = tools_image(folder, server.key, env)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                guest_env = dict(env, DUAL_RUN_DRAG_DIR=tmp,
                                 GTK_MODULES=":".join(filter(None, [env.get("GTK_MODULES"), str(module)])))
                restriction = "off" if network else "on"
                nic = (f"user,model=e1000e,restrict={restriction},ipv6=off,guestfwd=tcp:10.0.2.4:8765-"
                       f"cmd:{shutil.which('socat')} - UNIX-CONNECT:{folder}/stream")
                print("In Windows, open This PC → DUALRUN → Transfer.exe.", flush=True)
                yield guest_env, nic, drive
            finally:
                server.shutdown()
                thread.join()
