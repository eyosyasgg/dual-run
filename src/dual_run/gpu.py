"""Validate a preconfigured VFIO GPU without changing host driver bindings."""
import os
from pathlib import Path
import re


def vfio_args(address):
    if not re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", address):
        raise ValueError("Use a full PCI address for --gpu (domain:bus:slot.function).")
    root = Path("/sys/bus/pci/devices")
    gpu = root / address.lower()
    if not (gpu / "class").is_file() or not (gpu / "class").read_text().startswith("0x03"):
        raise ValueError("The specified PCI function is not a display controller.")
    if (gpu / "boot_vga").is_file() and (gpu / "boot_vga").read_text().strip() == "1":
        raise ValueError("This profile requires a secondary GPU.")
    devices = sorted(root.glob(gpu.name[:-1] + "*"))
    result = []
    for device in devices:
        group = device / "iommu_group"
        if not group.is_dir():
            raise ValueError(f"No IOMMU group is visible for {device.name}.")
        if any(peer.name not in {d.name for d in devices} for peer in (group / "devices").iterdir()):
            raise ValueError("This GPU shares its IOMMU group with another PCI slot.")
        if (device / "driver").resolve().name != "vfio-pci":
            raise ValueError(f"{device.name} must be assigned to vfio-pci before launch.")
        if not os.access(Path("/dev/vfio") / group.resolve().name, os.R_OK | os.W_OK):
            raise ValueError(f"VFIO group {group.resolve().name} is unavailable to this user.")
        result += ["-device", f"vfio-pci,host={device.name}"]
    return result
