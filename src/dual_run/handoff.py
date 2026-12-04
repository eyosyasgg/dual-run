"""Give Windows exclusive access to one data partition inside a private GPT."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import uuid

from .storage import handles, run


def disk_layout(folder, part, env):
    # Only the middle extent maps to real media. Guest GPT edits land in scratch.
    pad = 1024**2
    length = part["size"]
    if length % 512:
        raise ValueError("Data volume size is not sector aligned.")
    guid = uuid.UUID(part["partuuid"])
    disk_guid = uuid.uuid5(uuid.NAMESPACE_OID, "dual-run-data-" + str(guid))
    size = length + 2 * pad
    image = folder / "data-layout.raw"
    with image.open("xb") as f:
        f.truncate(size)
    script = (f"label: gpt\nlabel-id: {disk_guid}\nunit: sectors\n"
              f"1 : start=2048, size={length // 512}, type={part['parttype']}, uuid={guid}\n")
    run(["sfdisk", "--quiet", "--no-reread", "--no-tell-kernel", str(image)],
        input=script, text=True, env=env)
    with image.open("rb") as f:
        (folder / "data-head.raw").write_bytes(f.read(pad))
        f.seek(-pad, os.SEEK_END)
        (folder / "data-tail.raw").write_bytes(f.read(pad))
    image.unlink()
    (folder / "data.vmdk").write_text(
        '# Disk DescriptorFile\nversion=1\nCID=00000001\nparentCID=ffffffff\n'
        'createType="twoGbMaxExtentFlat"\nRW 2048 FLAT "data-head.raw" 0\n'
        f'RW {length // 512} FLAT "/dev/fdset/22" 0\nRW 2048 FLAT "data-tail.raw" 0\n')


@contextlib.contextmanager
def handoff(part):
    path = Path("/dev/disk/by-partuuid") / str(uuid.UUID(part["partuuid"]))
    actual = path.resolve(strict=True)
    dev = actual.stat().st_rdev
    if str(actual) != part["path"] or f"{os.major(dev)}:{os.minor(dev)}" != part["maj:min"]:
        raise ValueError("Data partition identity changed.")
    info = subprocess.run(["findmnt", "--json", "--source", str(actual), "-o", "TARGET,OPTIONS"],
                          capture_output=True)
    mounted = []
    if info.returncode == 0:
        mounted = json.loads(info.stdout)["filesystems"]
    elif info.returncode != 1:
        info.check_returncode()
    if len(mounted) > 1 or part.get("children"):
        raise ValueError("Data volume has additional mounts or dependent devices.")
    udisks = ["udisksctl"]
    if mounted:
        # A normal unmount flushes the filesystem and refuses busy volumes.
        run([*udisks, "unmount", "-b", str(path)])
    clean = [True]
    try:
        with handles([(str(actual), part["maj:min"], part["size"])], data=True) as fds:
            try:
                yield tuple(fds), clean
            finally:
                try:
                    os.fsync(fds[0])
                except OSError:
                    clean[0] = False
                    raise
    finally:
        if mounted and clean[0]:
            opts = ["--options", "ro"] if "ro" in mounted[0]["options"].split(",") else []
            run([*udisks, "mount", "-b", str(path), *opts])
        elif mounted:
            print("Guest shutdown was unconfirmed. Leaving the data volume unmounted.", flush=True)
