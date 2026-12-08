"""Command-line interface for dual-run."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

from .session import background_session, cold_boot
from .handoff import disk_layout, handoff
from .usb import describe, select_usb, usb_disks, usb_handoff
from .gpu import vfio_args
from .provision import provision, WindowsShutdownNeeded
from .drag_out import native_drag, legacy_marker
from .storage import handles, prepare, run

EFI = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
BASIC = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
COLS = "NAME,PATH,TYPE,PTTYPE,PTUUID,PARTUUID,PARTTYPE,FSTYPE,LABEL,START,SIZE,LOG-SEC,MAJ:MIN,MOUNTPOINTS"


def inventory():
    tree = json.loads(run(["lsblk", "--json", "--bytes", "--output", COLS],
                          capture_output=True).stdout)
    return [(disk, part) for disk in tree["blockdevices"] if disk["type"] == "disk"
            for part in disk.get("children", []) if part["type"] == "part"]


def role(part):
    if part["parttype"] == EFI and part["fstype"] == "vfat":
        return "EFI"
    if part["parttype"] == BASIC and part["fstype"] in ("ntfs", "ntfs3"):
        return "Windows/data candidate"
    return "other"


def choose(rows, selector, option):
    if selector:
        rows = [(d, p) for d, p in rows if selector in (p["path"], p["partuuid"])]
    if len(rows) != 1:
        matches = ", ".join(p["path"] for _, p in rows) or "none"
        raise ValueError(f"Select one partition with {option}. Matching candidates: {matches}")
    return rows[0]


def default_runtime():
    checkout = Path(__file__).resolve().parents[2]
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    locations = [data_home / "dual-run/runtime"]
    if (checkout / "src/dual_run/cli.py").is_file():
        locations.insert(0, checkout / ".runtime")
    for location in locations:
        if location.is_symlink() or location.exists():
            if not (location / "bin/qemu-system-x86_64").is_file():
                raise ValueError(f"Runtime at {location} is incomplete or its target moved.")
            return location.resolve()
    return None


def firmware(args):
    if args.ovmf_code and args.ovmf_vars:
        return args.ovmf_code.resolve(), args.ovmf_vars.resolve()
    if args.ovmf_code or args.ovmf_vars:
        raise ValueError("Supply both --ovmf-code and --ovmf-vars.")
    roots = [args.runtime / "share/edk2/x64"] if args.runtime else []
    for root in (*roots, "/usr/share/edk2/x64", "/usr/share/OVMF", "/usr/share/edk2/ovmf"):
        for suffix in (".4m", "_4M", ""):
            pair = tuple(Path(root) / f"OVMF_{name}{suffix}.fd" for name in ("CODE", "VARS"))
            if all(p.is_file() for p in pair):
                return pair
    raise ValueError("Supply a matching firmware pair with --ovmf-code and --ovmf-vars.")


def resolution(value):
    match = re.fullmatch(r"([1-9][0-9]{0,3})[xX]([1-9][0-9]{0,3})", value)
    if not match:
        raise argparse.ArgumentTypeError("Use WIDTHxHEIGHT, such as 1920x1080.")
    width, height = map(int, match.groups())
    if width > 4096 or height > 4096:
        raise argparse.ArgumentTypeError("The VGA profile supports up to 4096 pixels per axis.")
    return width, height


def host_resolution():
    connectors = Path("/sys/class/drm").glob("card*-*")
    for connector in sorted(connectors, key=lambda p: ("-eDP-" not in p.name, p.name)):
        try:
            if (connector / "enabled").read_text().strip() != "enabled":
                continue
            modes = (connector / "modes").read_text().splitlines()
            if modes:
                return resolution(modes[0])
        except (OSError, argparse.ArgumentTypeError):
            continue
    return None


@contextlib.contextmanager
def virtual_tpm(folder, env):
    import time

    with subprocess.Popen(["swtpm", "socket", "--tpm2", "--tpmstate", "dir=tpm",
                           "--ctrl", "type=unixio,path=tpm.sock", "--terminate"],
                          cwd=folder, start_new_session=True, env=env) as tpm:
        try:
            for _ in range(100):
                if tpm.poll() is not None:
                    raise ValueError("Virtual TPM failed to start.")
                if (folder / "tpm.sock").is_socket():
                    break
                time.sleep(.05)
            else:
                raise ValueError("Virtual TPM startup timed out.")
            yield
        finally:
            tpm.terminate()
            tpm.wait()
            (folder / "tpm.sock").unlink(missing_ok=True)


def launch(rows, args):
    if platform.machine() != "x86_64" or os.geteuid() == 0:
        raise ValueError("Launch from a normal account on an x86-64 Linux host.")
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise ValueError("KVM is unavailable to this account.")
    flash = select_usb(args.usb) if args.usb else None
    if flash:
        rows = [(d, p) for d, p in rows if d["maj:min"] != flash["maj:min"]]
    gpu = vfio_args(args.gpu) if args.gpu else []
    data = [(d, p) for d, p in rows if role(p).startswith("Windows")]
    shared = None
    if args.attach_volume:
        matches = [(d, p) for d, p in data if args.attach_volume in
                   (p["label"], p["path"], p["partuuid"])]
        _, shared = choose(matches, None, "--attach-volume")
    candidates = [(d, p) for d, p in data if p != shared]
    if not args.windows and len(candidates) > 1:
        verified = []
        for d, p in candidates:
            if any(p["mountpoints"] or []) or p.get("children"):
                continue
            probe = ["/usr/bin/ntfsls", "-p", "/Windows/System32/config", p["path"]]
            if not os.access(p["path"], os.R_OK):
                probe = ["/usr/bin/sudo", "--", *probe]
            result = subprocess.run(probe, stdout=subprocess.PIPE)
            if result.returncode == 0 and b"system" in [line.strip() for line in result.stdout.lower().splitlines()]:
                verified.append((d, p))
        candidates = verified
    disk, win = choose(candidates, args.windows, "--windows")
    esp_candidates = [(d, p) for d, p in rows if d == disk and role(p) == "EFI"]
    if not args.efi:
        esp_candidates = [(d, p) for d, p in esp_candidates
                          if not any(p["mountpoints"] or []) and not p.get("children")]
    _, esp = choose(esp_candidates, args.efi, "--efi")
    if disk["pttype"] != "gpt" or disk["log-sec"] != 512 or not disk["ptuuid"]:
        raise ValueError("This launcher supports GPT disks with 512-byte logical sectors.")
    parts = [win, esp]
    if any(any(p["mountpoints"] or []) or p.get("children") for p in parts):
        raise ValueError("A selected boot partition is in use. Launch requires both sources offline.")
    env = os.environ.copy()
    args.runtime = args.runtime or default_runtime()
    if args.runtime:
        args.runtime = args.runtime.expanduser().resolve()
        env["PATH"] = str(args.runtime / "bin") + os.pathsep + env["PATH"]
        env["LD_LIBRARY_PATH"] = f"{args.runtime}/lib:{args.runtime}/lib/swtpm"
        env["QEMU_MODULE_DIR"] = str(args.runtime / "lib/qemu")
    code, variables = firmware(args)
    if args.memory is None:
        available = next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                         if line.startswith("MemAvailable:"))
        args.memory = max(4, min(6, available // 1024**2 - 3)) if args.background else 4
    if args.cpus is None:
        args.cpus = 4
    if args.cpus < 1 or args.memory < 1:
        raise ValueError("CPU count and memory in GiB must be positive.")
    vga = "VGA"
    mode = args.resolution or host_resolution()
    if mode:
        width, height = mode
        vga += f",xres={width},yres={height},vgamem_mb=64"
    tools = ["qemu-system-x86_64", "qemu-img", "sfdisk", "mdir", "mmd", "mcopy", "ntfsls", "swtpm"]
    if not args.overlay:
        tools.append("ntfs-3g.probe")
    if shared:
        tools += ["udisksctl", "findmnt", "ntfs-3g.probe"]
    missing = [t for t in tools if not shutil.which(t, path=env["PATH"])]
    if missing:
        raise ValueError("Missing host programs: " + ", ".join(missing))
    if args.background and args.scratch is None:
        args.scratch = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "dual-run"
        args.scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.background and shutil.disk_usage(args.scratch).free < (3 if args.overlay else 1) * 1024**3 + esp["size"]:
        raise ValueError("Scratch storage needs space for the EFI copy, selected write mode and 1 GiB reserve.")
    print(f"Windows {win['path']}: " + ("disposable overlay." if args.overlay else "persistent physical writes."), flush=True)
    with handles([(p["path"], p["maj:min"], p["size"]) for p in parts],
                 persistent=not args.overlay) as boot_fds:
        winfd, espfd = boot_fds[:2]
        with tempfile.TemporaryDirectory(prefix="dual-run-", dir=args.scratch) as tmp:
            folder = Path(tmp).resolve()
            specs = [(int((Path("/sys/class/block") / p["name"] / "partition").read_text()), int(p["start"]), p["size"], p["partuuid"], p["parttype"])
                     for p in parts]
            extent = prepare(folder, *specs, disk["size"], disk["ptuuid"], espfd, env, overlay=args.overlay)
            if args.background or not args.overlay:
                cold_boot(folder, env, args.runtime)
            shutil.copyfile(variables, folder / "vars.fd")
            (folder / "tpm").mkdir()
            with contextlib.ExitStack() as cleanup:
                drive = (f"if=none,id=os,format=qcow2,file=session.qcow2,werror=stop,"
                         f"backing.driver=vmdk,backing.read-only=on,backing.file.driver=file,"
                         f"backing.file.filename=layout.vmdk,backing.extents.{extent}.driver=host_device")
                if not args.overlay:
                    drive = (f"if=none,id=os,format=vmdk,file=layout.vmdk,extents.{extent}.driver=host_device,"
                             "cache=writeback,werror=stop,rerror=stop")
                if shared:
                    disk_layout(folder, shared, env)
                cpu = "host,hypervisor=off,tsc-deadline=off"
                if args.background or not args.overlay:
                    cpu += ",vmx=off"
                command = ["qemu-system-x86_64", "-no-user-config", "-nodefaults", "-machine",
                     "q35,accel=kvm,hpet=on,dump-guest-core=off", "-cpu", cpu,
                     "-smp", f"{args.cpus},sockets=1,cores={args.cpus},threads=1", "-m", f"{args.memory}G", "-nic", "user,model=e1000e" if args.network else "none",
                     "-device", vga, "-device", "qemu-xhci", "-device", "usb-tablet",
                     "-drive", f"if=pflash,format=raw,readonly=on,file={str(code).replace(',', ',,')}",
                     "-drive", "if=pflash,format=raw,file=vars.fd", "-add-fd", f"fd={winfd},set=21",
                     "-drive", drive, "-device", "ide-hd,bus=ide.0,drive=os,bootindex=1",
                     "-chardev", "socket,id=t,path=tpm.sock", "-tpmdev", "emulator,id=tp,chardev=t",
                     "-device", "tpm-crb,tpmdev=tp"]
                if args.drag_out:
                    env, nic, marker = cleanup.enter_context(native_drag(env, network=args.network))
                    prep_fds = (winfd,) if args.overlay else (winfd, boot_fds[2])
                    prep_args = [word for fd in prep_fds for word in ("-add-fd", f"fd={fd},set=21")]
                    prep = (folder, env, prep_args, prep_fds, drive, specs[0][0])
                    try:
                        mode = provision(*prep)
                    except WindowsShutdownNeeded:
                        if not args.overlay:
                            raise
                        print("Windows must finish its cached NTFS work in this overlay. When the "
                              "desktop opens, run shutdown /s /t 0 inside Windows. Dual-run will "
                              "then prepare the agent and boot the same overlay again.", flush=True)
                        recovery = [*command, "-display", "gtk,window-close=off", "-rtc", "base=localtime"]
                        if args.runtime:
                            recovery += ["-L", str(args.runtime / "share/qemu")]
                        clean_shutdown = [False]
                        with virtual_tpm(folder, env):
                            background_session(recovery, folder, env, prep_fds, clean_shutdown,
                                               background=args.background, overlay=True)
                        if not clean_shutdown[0]:
                            raise ValueError("Recovery boot ended without a confirmed guest shutdown.")
                        mode = provision(*prep)
                    if mode == "legacy":
                        command += ["-smbios", legacy_marker()]
                    command += ["-smbios", marker]
                    if not args.background and args.overlay:
                        command += ["-display", "gtk"]
                    command[command.index("-nic") + 1] = nic
                if args.fullscreen:
                    command.append("-full-screen")
                command += gpu
                fds = (winfd,)
                if not args.overlay:
                    command += ["-add-fd", f"fd={boot_fds[2]},set=21"]
                    fds += (boot_fds[2],)
                clean = None
                if args.runtime:
                    command += ["-L", str(args.runtime / "share/qemu")]
                if shared:
                    data_fds, clean = cleanup.enter_context(handoff(shared))
                    for fd in data_fds:
                        command += ["-add-fd", f"fd={fd},set=22"]
                    command += ["-drive",
                                "if=none,id=data,format=vmdk,file=data.vmdk,extents.1.driver=host_device,"
                                "cache=writeback,werror=stop,rerror=stop",
                                "-device", "ide-hd,bus=ide.1,drive=data"]
                    fds += data_fds
                    print(f"Windows has exclusive writable access to {shared['path']}.", flush=True)
                if flash:
                    usb_fds = cleanup.enter_context(usb_handoff(flash))
                    for fd in usb_fds:
                        command += ["-add-fd", f"fd={fd},set=23"]
                    command += ["-drive", "if=none,id=flash,format=raw,file.driver=host_device,"
                                "file.filename=/dev/fdset/23,werror=stop,rerror=stop",
                                "-device", f"usb-storage,drive=flash,removable=on,logical_block_size={flash['log-sec']}"]
                    fds += usb_fds
                    print(f"Windows USB flash drive: {describe(flash)} (writable).", flush=True)
                cleanup.enter_context(virtual_tpm(folder, env))
                if args.background or not args.overlay:
                    command += ["-display", "gtk,window-close=off", "-rtc", "base=localtime",
                                "-boot", "menu=on", "-monitor", "none", "-serial", "none"]
                    print(f"Starting Windows with {args.cpus} vCPUs and {args.memory} GiB RAM.", flush=True)
                    background_session(command, folder, env, fds, clean, background=args.background, overlay=args.overlay)
                else:
                    run(command, pass_fds=(winfd,), cwd=folder, env=env)



def main():
    parser = argparse.ArgumentParser(prog="dual-run", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="discover local partitions and boot candidates")
    sub.add_parser("devices", help="print graphical launcher choices as JSON")
    sub.add_parser("list-usb", help="list whole writable USB disks for Rufus")
    mount = sub.add_parser("mount", help="mount a selected data partition read-only on Linux")
    mount.add_argument("partition", help="device path or partition UUID from list")
    boot = sub.add_parser("launch", help="boot Windows with persistent system-volume writes")
    boot.add_argument("--overlay", action="store_true", help="discard Windows system-volume writes on exit")
    boot.add_argument("--windows")
    boot.add_argument("--efi")
    boot.add_argument("--background", action="store_true", help="cold compatibility boot at lower CPU priority")
    boot.add_argument("--network", action="store_true", help="enable outbound internet through the host")
    boot.add_argument("--usb", nargs="?", const="choose", metavar="DISK", help="select a physical USB disk for writable guest access")
    boot.add_argument("--attach-volume", metavar="VOLUME", help="unmount an NTFS data volume and give Windows exclusive write access")
    boot.add_argument("--runtime", type=Path, help="optional extracted QEMU/OVMF/hivex usr directory")
    boot.add_argument("--gpu", metavar="PCI", help="attach a secondary GPU already prepared for VFIO")
    boot.add_argument("--cpus", type=int, help="guest vCPUs (default: 4)")
    boot.add_argument("--resolution", type=resolution, metavar="WIDTHxHEIGHT",
                      help="preferred guest display mode (default: host panel preference)")
    boot.add_argument("--drag-out", action="store_true", help="experimental Explorer-to-host drag through the right edge")
    boot.add_argument("--fullscreen", action="store_true", help="start the console fullscreen")
    boot.add_argument("--memory", type=int, help="guest RAM in GiB")
    boot.add_argument("--scratch", type=Path, help="existing directory for disposable disk writes")
    boot.add_argument("--ovmf-code", type=Path)
    boot.add_argument("--ovmf-vars", type=Path)
    args = parser.parse_args(sys.argv[1:] or ["launch"])
    try:
        if args.action == "list-usb":
            print("\n".join(map(describe, usb_disks())) or "No writable USB disks detected.")
            return
        if args.action == "launch" and (args.attach_volume or args.usb):
            args.background = True
        rows = inventory()
        if args.action == "devices":
            from .devices import choices
            print(json.dumps(choices(rows, role)))
        elif args.action == "list":
            for disk, p in rows:
                print(disk["path"], p["path"], role(p), p["fstype"] or "-", p["label"] or "-",
                      p["partuuid"] or "-", ",".join(filter(None, p["mountpoints"] or [])) or "-",
                      sep="\t")
        elif args.action == "mount":
            _, part = choose(rows, args.partition, "partition")
            if part["parttype"] != BASIC or not part["fstype"] or part.get("children"):
                raise ValueError("Select a data partition containing a filesystem.")
            if any(part["mountpoints"] or []):
                raise ValueError("Partition already mounted. See dual-run list for its mount point.")
            run(["udisksctl", "mount", "--block-device", part["path"], "--options", "ro"])
        else:
            launch(rows, args)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"dual-run: {exc}")
