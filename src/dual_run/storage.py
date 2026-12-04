"""Open verified read-only handles and construct the private guest disk."""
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

# Only this short program can run with sudo. It opens two partitions O_RDONLY
# and O_EXCL, checks the underlying device and size, then transfers read handles.
OPENER = """
import array, fcntl, json, os, socket, stat, struct, subprocess, sys
fds = []
for path, expected, size in json.loads(sys.argv[2]):
    fd = os.open(path, os.O_RDONLY | os.O_EXCL | os.O_NOFOLLOW)
    st = os.fstat(fd)
    actual = f'{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}'
    if not stat.S_ISBLK(st.st_mode) or actual != expected:
        raise SystemExit('The block device identity changed.')
    if struct.unpack('=Q', fcntl.ioctl(fd, 0x80081272, bytes(8)))[0] != size:
        raise SystemExit('The block device size changed.')
    fds.append(fd)
if os.pread(fds[0], 8, 3) != b'NTFS    ':
    raise SystemExit('The Windows candidate is not plain NTFS.')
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
def handles(parts):
    with tempfile.TemporaryDirectory(prefix="win-ro-", dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as listener:
        address = str(Path(tmp) / "handles")
        listener.bind(address)
        listener.listen(1)
        cmd = ["/usr/bin/python3", "-I", "-c", OPENER, address, json.dumps(parts)]
        if any(not os.access(path, os.R_OK) for path, _, _ in parts):
            print("Sudo opens only the two read-only source handles and inspects Windows.", flush=True)
            cmd = ["/usr/bin/sudo", "--", *cmd]
        run(cmd)
        listener.settimeout(5)
        ids = array.array("i")
        with listener.accept()[0] as peer:
            msg, controls, flags, _ = peer.recvmsg(1, socket.CMSG_SPACE(2 * ids.itemsize), socket.MSG_CMSG_CLOEXEC)
            for level, kind, data in controls:
                if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                    ids.frombytes(data)
        try:
            if len(ids) != 2 or msg != b"R" or flags & socket.MSG_CTRUNC:
                raise ValueError("Incomplete handle transfer.")
            if any(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY for fd in ids):
                raise ValueError("A source handle is not read-only.")
            yield ids
        finally:
            for fd in ids:
                os.close(fd)

def prepare(folder, win, esp, size, disk_id, esp_fd, env):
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
    desc = ["# Disk DescriptorFile", "version=1", "CID=00000001", "parentCID=ffffffff",
            'createType="twoGbMaxExtentFlat"']
    for count, src, offset in extents:
        if count <= 0:
            raise ValueError("Unexpected partition order or overlap.")
        desc.append(f'RW {count} FLAT "{src}" {offset}')
    (folder / "layout.vmdk").write_text("\n".join(desc) + "\n")
    run(["qemu-img", "create", "-q", "-f", "qcow2", "session.qcow2", str(size)], cwd=folder, env=env)
    return windows_extent
