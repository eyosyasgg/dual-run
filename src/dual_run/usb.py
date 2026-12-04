"""Select one physical USB disk for writable USB mass-storage presentation."""
import contextlib
import json
from pathlib import Path
import sys

from .storage import handles, run


def usb_disks():
    columns = "PATH,TYPE,SIZE,TRAN,MODEL,RO,MOUNTPOINTS,MAJ:MIN,LOG-SEC"
    rows = json.loads(run(["lsblk", "--json", "--bytes", "--tree", "-o", columns],
                          capture_output=True).stdout)["blockdevices"]
    return [d for d in rows if d["type"] == "disk" and d["tran"] == "usb" and not d["ro"] and d["size"]]


def describe(disk):
    return f"{disk['path']}  {disk['model'] or 'USB disk'}  {disk['size'] / 1024**3:.1f} GiB"


def select_usb(selector):
    disks = usb_disks()
    if not disks:
        raise ValueError("Connect the USB flash drive to Omarchy before launching.")
    if selector == "choose":
        for n, disk in enumerate(disks, 1):
            print(f"{n}. {describe(disk)}")
        if not sys.stdin.isatty():
            raise ValueError("Specify the flash drive explicitly with --usb /dev/disk/by-id/usb-...")
        index = input("Select the writable USB disk for Windows (number): ").strip()
        if not index.isdecimal() or not 1 <= int(index) <= len(disks):
            raise ValueError("No USB disk selected.")
        disk = disks[int(index) - 1]
    else:
        path = str(Path(selector).resolve(strict=True))
        disk = next((d for d in disks if d["path"] == path), None)
        if disk is None:
            raise ValueError("--usb requires a whole writable USB disk.")
    disk["diskseq"] = int((Path("/sys/dev/block") / disk["maj:min"] / "diskseq").read_text())
    return disk


@contextlib.contextmanager
def usb_handoff(disk):
    sysdev = Path("/sys/dev/block") / disk["maj:min"] / "diskseq"
    current = next((d for d in usb_disks() if d["maj:min"] == disk["maj:min"]), None)
    if current is None or int(sysdev.read_text()) != disk["diskseq"]:
        raise ValueError("Selected USB disk was disconnected or replaced.")
    mounted = []
    for row in [current, *current.get("children", [])]:
        if row is not current and (row["type"] != "part" or row.get("children")):
            raise ValueError("USB disk has dependent devices in use.")
        for target in filter(None, row["mountpoints"] or []):
            if not target.startswith(("/run/media/", "/media/")):
                raise ValueError(f"USB disk is in use at {target}.")
            if row["path"] not in mounted:
                mounted.append(row["path"])
    for path in mounted:
        if int(sysdev.read_text()) != disk["diskseq"]:
            raise ValueError("USB disk changed before unmount.")
        run(["udisksctl", "unmount", "-b", path])
    part = (disk["path"], disk["maj:min"], disk["size"])
    with handles([part], usb_seq=disk["diskseq"]) as fds:
        yield tuple(fds)
