"""Read-only choices for the desktop launcher."""
from pathlib import Path

from .gpu import vfio_args
from .usb import usb_disks


def choices(rows, role):
    devices = {name: [] for name in ("windows", "efi", "data", "gpu", "usb")}
    for disk, part in rows:
        kind = role(part)
        title = f"{part['label'] or part['path']} · {part['size'] / 1024**3:.1f} GiB"
        if part["label"]:
            title += f" · {part['path']}"
        entry = {"label": title, "value": part["partuuid"] or part["path"], "disk": disk["path"]}
        offline = not any(part["mountpoints"] or []) and not part.get("children")
        if kind.startswith("Windows"):
            devices["data"].append(entry)
            if offline:
                devices["windows"].append(entry)
        elif kind == "EFI" and offline:
            devices["efi"].append(entry)
    for device in sorted(Path("/sys/bus/pci/devices").iterdir()):
        if not (device / "class").read_text().startswith("0x03"):
            continue
        try:
            vfio_args(device.name)
            reason = ""
        except ValueError as exc:
            reason = str(exc)
        devices["gpu"].append({"label": device.name, "value": device.name, "reason": reason})
    for disk in usb_disks():
        seq = Path("/sys/dev/block") / disk["maj:min"] / "diskseq"
        try:
            generation = seq.read_text().strip()
        except FileNotFoundError:
            continue
        devices["usb"].append({"label": f"{disk['model'] or 'USB disk'} · {disk['path']} · {disk['size'] / 1024**3:.1f} GiB",
                               "value": disk["path"], "diskseq": generation})
    return devices
