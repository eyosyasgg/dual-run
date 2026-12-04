"""Command-line interface for dual-run."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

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


def firmware(args):
    if args.ovmf_code and args.ovmf_vars:
        return args.ovmf_code.resolve(), args.ovmf_vars.resolve()
    if args.ovmf_code or args.ovmf_vars:
        raise ValueError("Supply both --ovmf-code and --ovmf-vars.")
    for root in ("/usr/share/edk2/x64", "/usr/share/OVMF", "/usr/share/edk2/ovmf"):
        for suffix in (".4m", "_4M", ""):
            pair = tuple(Path(root) / f"OVMF_{name}{suffix}.fd" for name in ("CODE", "VARS"))
            if all(p.is_file() for p in pair):
                return pair
    raise ValueError("Supply a matching firmware pair with --ovmf-code and --ovmf-vars.")


def launch(rows, args):
    if platform.machine() != "x86_64" or os.geteuid() == 0:
        raise ValueError("Launch from a normal account on an x86-64 Linux host.")
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise ValueError("KVM is unavailable to this account.")
    disk, win = choose([(d,p) for d,p in rows if role(p).startswith("Windows")],
                       args.windows, "--windows")
    _, esp = choose([(d,p) for d,p in rows if d == disk and role(p) == "EFI"], args.efi, "--efi")
    if disk["pttype"] != "gpt" or disk["log-sec"] != 512 or not disk["ptuuid"]:
        raise ValueError("This launcher supports GPT disks with 512-byte logical sectors.")
    parts = [win, esp]
    if any(any(p["mountpoints"] or []) or p.get("children") for p in parts):
        raise ValueError("A selected boot partition is in use. Launch requires both sources offline.")
    code, variables = firmware(args)
    if args.cpus < 1 or args.memory < 1:
        raise ValueError("CPU count and memory in GiB must be positive.")
    tools = ["qemu-system-x86_64", "qemu-img", "sfdisk", "mdir", "mmd", "mcopy", "ntfsls", "swtpm"]
    missing = [t for t in tools if not shutil.which(t)]
    if missing:
        raise ValueError("Missing host programs: " + ", ".join(missing))
    with handles([(p["path"], p["maj:min"], p["size"]) for p in parts]) as (winfd, espfd):
        with tempfile.TemporaryDirectory(prefix="dual-run-", dir=args.scratch) as tmp:
            folder = Path(tmp).resolve()
            specs = [(int((Path("/sys/class/block") / p["name"] / "partition").read_text()), int(p["start"]), p["size"], p["partuuid"], p["parttype"])
                     for p in parts]
            extent = prepare(folder, *specs, disk["size"], disk["ptuuid"], espfd, os.environ)
            shutil.copyfile(variables, folder / "vars.fd")
            (folder / "tpm").mkdir()
            with subprocess.Popen(["swtpm", "socket", "--tpm2", "--tpmstate", "dir=tpm",
                    "--ctrl", "type=unixio,path=tpm.sock", "--terminate"], cwd=folder,
                    start_new_session=True) as tpm:
                try:
                    import time
                    for _ in range(100):
                        if (folder / "tpm.sock").is_socket():
                            break
                        if tpm.poll() is not None:
                            raise ValueError("Virtual TPM failed to start.")
                        time.sleep(.05)
                    else:
                        raise ValueError("Virtual TPM startup timed out.")
                    drive = (f"if=none,id=os,format=qcow2,file=session.qcow2,werror=stop,"
                             f"backing.driver=vmdk,backing.read-only=on,backing.file.driver=file,"
                             f"backing.file.filename=layout.vmdk,backing.extents.{extent}.driver=host_device")
                    run(["qemu-system-x86_64", "-no-user-config", "-nodefaults", "-machine",
                         "q35,accel=kvm,hpet=on", "-cpu", "host,hypervisor=off,tsc-deadline=off",
                         "-smp", str(args.cpus), "-m", f"{args.memory}G", "-nic", "none",
                         "-device", "VGA", "-device", "qemu-xhci", "-device", "usb-tablet",
                         "-drive", f"if=pflash,format=raw,readonly=on,file={str(code).replace(',', ',,')}",
                         "-drive", "if=pflash,format=raw,file=vars.fd", "-add-fd", f"fd={winfd},set=21",
                         "-drive", drive, "-device", "ide-hd,bus=ide.0,drive=os,bootindex=1",
                         "-chardev", "socket,id=t,path=tpm.sock", "-tpmdev", "emulator,id=tp,chardev=t",
                         "-device", "tpm-crb,tpmdev=tp"], pass_fds=(winfd,), cwd=folder)
                finally:
                    tpm.terminate()


def main():
    parser = argparse.ArgumentParser(prog="dual-run", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="discover local partitions and boot candidates")
    mount = sub.add_parser("mount", help="mount a selected data partition read-only on Linux")
    mount.add_argument("partition", help="device path or partition UUID from list")
    boot = sub.add_parser("launch", help="boot Windows with a disposable write overlay")
    boot.add_argument("--windows")
    boot.add_argument("--efi")
    boot.add_argument("--cpus", type=int, default=min(2, os.cpu_count() or 1))
    boot.add_argument("--memory", type=int, default=4, help="guest RAM in GiB")
    boot.add_argument("--scratch", type=Path, help="existing directory for disposable disk writes")
    boot.add_argument("--ovmf-code", type=Path)
    boot.add_argument("--ovmf-vars", type=Path)
    args = parser.parse_args()
    try:
        rows = inventory()
        if args.action == "list":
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
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"dual-run: {exc}")
