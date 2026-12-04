"""Prepare the Explorer startup entry through the same disk graph Windows will use."""
import gzip
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

STARTUP = "/ProgramData/Microsoft/Windows/Start Menu/Programs/Startup"
ENTRY = "DualRun-Explorer-Drag-v2.cmd"


class WindowsShutdownNeeded(ValueError):
    """Offline writes require a full Windows shutdown."""


def startup_entry():
    agent = Path(__file__).with_name("explorer_drag.ps1").read_text()
    header = r"""@echo off
setlocal
reg query "HKLM\HARDWARE\DESCRIPTION\System\BIOS" /v SystemProductName | findstr /e /c:"DualRunDrag" >nul || exit /b
set "DUAL_RUN_ENTRY=%~f0"
powershell.exe -NoProfile -STA -WindowStyle Hidden -Command "$s=[IO.File]::ReadAllText($env:DUAL_RUN_ENTRY); & ([ScriptBlock]::Create(($s -split ('#---DUAL'+'RUN---'),2)[1]))"
exit /b
#---DUALRUN---
"""
    return (header + agent).replace("\n", "\r\n").encode("ascii")


def rescue_image(folder, release, partition):
    kernel = Path("/usr/lib/modules") / release / "vmlinuz"
    if not kernel.is_file():
        raise ValueError(f"--drag-out needs the host kernel image at {kernel}.")
    root = folder / "initramfs"
    root.mkdir()
    for name in ("bin", "proc", "dev"):
        (root / name).mkdir()
    libraries = set()
    for tool in ("bash", "mount", "insmod", "ntfsls", "ntfscp", "ntfscat", "cmp", "ntfs-3g.probe", "sync", "sleep"):
        exe = shutil.which(tool)
        if not exe:
            raise ValueError(f"--drag-out needs {tool} to prepare the Windows startup entry.")
        shutil.copy2(exe, root / "bin" / tool)
        listing = subprocess.check_output(["ldd", exe], text=True)
        libraries.update(re.findall(r"^\s*(/\S+)\s+=>", listing, re.M))
        libraries.update(re.findall(r"(?:=>\s+|^\s*)(/\S+)\s+\(", listing, re.M))
    for lib in libraries:
        target = root / lib.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lib, target)
    modules = []
    for driver in ("virtio_pci", "virtio_blk"):
        listing = subprocess.check_output(["modprobe", "-S", release, "--show-depends", driver], text=True)
        for line in listing.splitlines():
            if line.startswith("insmod "):
                src = Path(line.split()[1])
                if src.name not in modules:
                    shutil.copy2(src, root / src.name)
                    modules.append(src.name)
    (root / "entry").write_bytes(startup_entry())
    script = """#!/bin/bash
export PATH=/bin
mount -t proc proc /proc || exit 1
mount -t devtmpfs dev /dev || exit 1
exec >/dev/ttyS0 2>&1
set -eu
poweroff() {
    echo o >/proc/sysrq-trigger
    while :; do sleep 1; done
}
trap 'echo DUAL_RUN_PREP_FAILED; poweroff' EXIT
"""
    script += "".join(f"insmod /{name}\n" for name in modules)
    script += f'dev=/dev/vda{partition}\ndir="{STARTUP}"\nentry="{ENTRY}"\n'
    script += r"""set -o pipefail
if ntfscat "$dev" "$dir/$entry" 2>/dev/null | cmp -s - /entry; then
    echo DUAL_RUN_PREP_VERIFIED
elif ntfs-3g.probe --readwrite "$dev"; then
    listing=$(ntfsls -p "$dir" "$dev")
    if [[ $'\n'${listing,,}$'\n' == *$'\n'"${entry,,}"$'\n'* ]]; then
        echo 'The existing startup file differs; refusing to overwrite it.'
        exit 1
    fi
    ntfscp "$dev" /entry "$dir/$entry"
    ntfscat "$dev" "$dir/$entry" | cmp - /entry
    sync
    echo DUAL_RUN_PREP_VERIFIED
else
    status=$?
    case $status in
        14|15) ;;
        *) echo "NTFS write probe failed (status $status)."; exit 1 ;;
    esac
    users=$(ntfsls -p /Users "$dev" 2>/dev/null || true)
    mode=SHUTDOWN_NEEDED
    while IFS= read -r user; do
        [[ -n $user ]] || continue
        app="/Users/$user/AppData"
        shortcuts="$app/Roaming/Microsoft/Windows/Start Menu/Programs/Startup"
        if ntfscat "$dev" "$app/Local/DualRunDrag/startup.ps1" >/dev/null 2>&1 &&
           ntfscat "$dev" "$shortcuts/Dual-run Explorer drag.lnk" >/dev/null 2>&1; then
            mode=LEGACY
            break
        fi
    done <<< "$users"
    echo "DUAL_RUN_PREP_$mode"
fi
trap - EXIT
poweroff
"""
    init = root / "init"
    init.write_text(script)
    init.chmod(0o755)
    names = [str(p.relative_to(root)) for p in sorted(root.rglob("*"))]
    archive = subprocess.check_output(["cpio", "--quiet", "--owner=0:0", "-o", "-H", "newc", "-0"],
                                      input=("\0".join(names) + "\0").encode(), cwd=root)
    image = folder / "startup.cpio.gz"
    image.write_bytes(gzip.compress(archive, compresslevel=1))
    return kernel, image


def provision(folder, env, fd_args, fds, drive, partition, *, accel="kvm"):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        kernel, image = rescue_image(Path(tmp), os.uname().release, partition)
        command = ["qemu-system-x86_64", "-nodefaults", "-no-user-config", "-M", f"q35,accel={accel}",
                   "-cpu", "host" if accel == "kvm" else "max", "-m", "384", "-kernel", str(kernel), "-initrd", str(image),
                   "-append", "console=ttyS0 quiet panic=1", "-display", "none", "-nic", "none",
                   "-no-reboot", "-serial", "stdio", *fd_args, "-drive", drive,
                   "-device", "virtio-blk-pci,drive=os"]
        # The extracted QEMU package may live outside the system firmware search path.
        bindir = Path(shutil.which(command[0], path=env["PATH"])).resolve().parent
        if (bindir.parent / "share/qemu").is_dir():
            command += ["-L", str(bindir.parent / "share/qemu")]
        result = subprocess.run(command, cwd=folder, env=env, pass_fds=fds, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        lines = result.stdout.splitlines()
        if not result.returncode and b"DUAL_RUN_PREP_LEGACY" in lines:
            print("Found the earlier per-user drag shortcut. Sign in with the account that installed it.", flush=True)
            return "legacy"
        if not result.returncode and b"DUAL_RUN_PREP_SHUTDOWN_NEEDED" in lines:
            raise WindowsShutdownNeeded("Windows retained NTFS state. A full Windows shutdown is required.")
        if result.returncode or b"DUAL_RUN_PREP_VERIFIED" not in lines:
            raise ValueError("Windows startup entry preparation failed: " +
                             result.stdout[:3000].decode(errors="replace").strip())
    print("Verified the Explorer startup entry on the guest disk.", flush=True)
    return "provisioned"
