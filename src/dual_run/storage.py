"""Open verified partition handles and construct the guest disk layout."""
import array
import contextlib
import fcntl
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile

def run(cmd, **kwargs):
    return subprocess.run(cmd, check=True, **kwargs)

# The privileged helper returns exclusive descriptors after checking identity and size.
OPENER = """
import array, fcntl, json, os, socket, stat, struct, subprocess, sys
fds = []
data = sys.argv[3] == 'data'
persistent = sys.argv[3] == 'persistent'
usb = sys.argv[3].startswith('usb:')
for index, (path, expected, size) in enumerate(json.loads(sys.argv[2])):
    writable = usb or data or (persistent and index == 0)
    if writable and not usb:
        sig = subprocess.run(['/usr/bin/ntfs-3g.probe', '--readwrite', path])
        if sig.returncode:
            raise SystemExit(f'NTFS is unavailable for writing (probe status {sig.returncode}).')
    fd = os.open(path, (os.O_RDWR if writable else os.O_RDONLY) | os.O_EXCL | os.O_NOFOLLOW)
    st = os.fstat(fd)
    actual = f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}'
    if not stat.S_ISBLK(st.st_mode) or actual != expected:
        raise SystemExit('The block device identity changed.')
    if struct.unpack('=Q', fcntl.ioctl(fd, 0x80081272, bytes(8)))[0] != size:
        raise SystemExit('The block device size changed.')
    if usb:
        from pathlib import Path
        node = Path('/sys/dev/block', actual).resolve(strict=True)
        seq = struct.unpack('=Q', fcntl.ioctl(fd, 0x80081280, bytes(8)))[0]
        if (seq != int(sys.argv[3].split(':')[1]) or (node / 'partition').exists()
                or not any((parent / 'subsystem').resolve().name == 'usb' for parent in node.parents)
                or any((node / 'holders').iterdir())):
            raise SystemExit('The selected USB disk changed or is in use.')
    elif writable:
        sysdev = f'/sys/dev/block/{actual}'
        if not os.path.isfile(sysdev + '/partition') or os.listdir(sysdev + '/holders'):
            raise SystemExit('Expected an unused data partition.')
        if struct.unpack('=I', fcntl.ioctl(fd, 0x1268, bytes(4)))[0] != 512:
            raise SystemExit('The data partition needs 512-byte logical sectors.')
    fds.append(fd)
if not usb and os.pread(fds[0], 8, 3) != b'NTFS    ':
    raise SystemExit('The Windows candidate is not plain NTFS.')
if data or persistent or usb:
    # QEMU probes an extent read-only before opening it for guest writes.
    # Reopen the verified descriptor and keep the exclusive writer alive.
    fds.append(os.open('/proc/self/fd/' + str(fds[0]), os.O_RDONLY))
if data:
    listing = subprocess.check_output(['/usr/bin/ntfsls', '-p', '/', '/proc/self/fd/' + str(fds[0])],
                                      pass_fds=(fds[0],))
    if b'windows' in [line.strip().lower() for line in listing.splitlines()]:
        raise SystemExit('Refusing writable handoff of a volume containing a Windows directory.')
elif not usb:
    listing = subprocess.run(['/usr/bin/ntfsls', '-p', '/Windows/System32/config',
                              '/proc/self/fd/' + str(fds[0])], pass_fds=(fds[0],),
                             stdout=subprocess.PIPE, check=True)
    if b'system' not in [s.strip().lower() for s in listing.stdout.splitlines()]:
        raise SystemExit('The Windows SYSTEM registry hive was not found.')
sock = socket.socket(socket.AF_UNIX)
sock.connect(sys.argv[1])
sock.sendmsg([b'R'], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', fds))])
"""

@contextlib.contextmanager
def handles(parts, *, data=False, persistent=False, usb_seq=None):
    with tempfile.TemporaryDirectory(prefix="win-ro-", dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as listener:
        address = str(Path(tmp) / "handles")
        listener.bind(address)
        listener.listen(1)
        cmd = ["/usr/bin/python3", "-I", "-c", OPENER, address, json.dumps(parts), f"usb:{usb_seq}" if usb_seq is not None else "data" if data else "persistent" if persistent else "boot"]
        if any(not os.access(path, os.R_OK | (os.W_OK if data or persistent or usb_seq is not None else 0)) for path, _, _ in parts):
            print("Opening the exclusive USB disk handle." if usb_seq is not None else
                  "Opening the exclusive data-volume handle." if data else
                  "Opening Windows for persistent writes and EFI for reading." if persistent else
                  "Opening Windows and EFI exclusively for reading.", flush=True)
            cmd = ["/usr/bin/sudo", "--", *cmd]
        run(cmd)
        listener.settimeout(5)
        modes = (os.O_RDWR, os.O_RDONLY) if data or usb_seq is not None else (os.O_RDONLY,) * len(parts)
        if persistent:
            modes = (os.O_RDWR, os.O_RDONLY, os.O_RDONLY)
        ids = array.array("i")
        with listener.accept()[0] as peer:
            msg, controls, flags, _ = peer.recvmsg(1, socket.CMSG_SPACE(len(modes) * ids.itemsize), socket.MSG_CMSG_CLOEXEC)
            for level, kind, payload in controls:
                if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                    ids.frombytes(payload)
        try:
            if len(ids) != len(modes) or msg != b"R" or flags & socket.MSG_CTRUNC:
                raise ValueError("Incomplete handle transfer.")
            if any((fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) != mode
                   for fd, mode in zip(ids, modes)):
                raise ValueError("Unexpected source handle access mode.")
            try:
                yield ids
            finally:
                if persistent or usb_seq is not None:
                    os.fsync(ids[0])
        finally:
            for fd in ids:
                os.close(fd)

def prepare(folder, win, esp, size, disk_id, esp_fd, env, *, overlay=True):
    with (folder / "gpt.raw").open("xb") as f:
        f.truncate(size)
    lines = ["label: gpt", f"label-id: {disk_id}", "unit: sectors"]
    for num, start, length, guid, kind in sorted((win, esp)):
        lines.append(f"{num} : start={start}, size={length // 512}, type={kind}, uuid={guid}")
    run(["sfdisk", "--quiet", "--no-reread", "--no-tell-kernel", "gpt.raw"],
        input="\n".join(lines) + "\n", text=True, cwd=folder, env=env)
    with (folder / "esp.raw").open("xb") as copy:
        pos = 0
        while pos < esp[2]:
            data = os.pread(esp_fd, min(1024**2, esp[2] - pos), pos)
            if not data:
                raise ValueError("Short EFI read.")
            copy.write(data)
            pos += len(data)
    def fat(cmd, *args, check=True):
        return subprocess.run([cmd, "-i", "esp.raw", *args], check=check, cwd=folder, env=env,
                              stdout=subprocess.DEVNULL, stderr=None if check else subprocess.DEVNULL)
    fat("mdir", "::/EFI/Microsoft/Boot/BCD")
    fat("mdir", "::/EFI/Microsoft/Boot/bootmgfw.efi")
    if fat("mdir", "::/EFI/Boot", check=False).returncode:
        fat("mmd", "::/EFI/Boot")
    # Provision the fallback loader only in the temporary copy of the ESP.
    fat("mcopy", "-o", "::/EFI/Microsoft/Boot/bootmgfw.efi", "::/EFI/Boot/BOOTX64.EFI")
    extents = []
    cursor = 0
    for start, length, source in sorted([(win[1], win[2], "/dev/fdset/21"),
                                         (esp[1], esp[2], "esp.raw")]):
        if start < cursor:
            raise ValueError("Overlapping input partitions.")
        if start > cursor:
            extents.append((start - cursor, "gpt.raw", cursor))
        if source == "/dev/fdset/21":
            windows_extent = len(extents)
        extents.append((length // 512, source, 0))
        cursor = start + length // 512
    if cursor < size // 512:
        extents.append((size // 512 - cursor, "gpt.raw", cursor))
    if not overlay:
        # Each writable VMDK extent needs its own file for QEMU write locking.
        with (folder / "gpt.raw").open("rb") as table:
            for i, (count, source, offset) in enumerate(extents):
                if source != "gpt.raw":
                    continue
                name = f"gap-{i}.raw"
                with (folder / name).open("xb") as gap:
                    gap.truncate(count * 512)
                    if offset == 0:
                        gap.write(table.read(min(count, 34) * 512))
                    if offset + count == size // 512:
                        tail = min(count, 33) * 512
                        table.seek(-tail, os.SEEK_END)
                        gap.seek(-tail, os.SEEK_END)
                        gap.write(table.read(tail))
                extents[i] = (count, name, 0)
    desc = ["# Disk DescriptorFile", "version=1", "CID=00000001", "parentCID=ffffffff",
            'createType="twoGbMaxExtentFlat"']
    for count, src, offset in extents:
        if count <= 0:
            raise ValueError("Unexpected partition order or overlap.")
        desc.append(f'RW {count} FLAT "{src}" {offset}')
    (folder / "layout.vmdk").write_text("\n".join(desc) + "\n")
    if overlay:
        run(["qemu-img", "create", "-q", "-f", "qcow2", "session.qcow2", str(size)], cwd=folder, env=env)
    return windows_extent
