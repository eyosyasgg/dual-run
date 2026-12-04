"""Model UDisks and QMP around the real descriptor cleanup and remount decisions."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dual_run.handoff import handoff
from dual_run.session import background_session


class HandoffCleanup(unittest.TestCase):
    def test_mount_restoration(self):
        monitor = """
import json, sys
print(json.dumps({"QMP": {}}), flush=True)
for line in sys.stdin:
    cmd = json.loads(line)["execute"]
    print(json.dumps({"return": {}}), flush=True)
    if cmd == "cont":
        print(json.dumps({"event": "SHUTDOWN", "data": {
            "guest": True, "reason": sys.argv[1]}}), flush=True)
        break
"""
        for reason, restore in (("startup-error", True), ("guest-shutdown", True),
                                ("host-error", False)):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                part = Path(tmp) / "volume"
                part.touch()
                info = {"partuuid": "00000000-0000-4000-8000-000000000001",
                        "path": str(part), "maj:min": "0:0", "size": 0}
                found = subprocess.CompletedProcess([], 0, stdout=json.dumps(
                    {"filesystems": [{"target": tmp, "options": "ro"}]}))

                @contextlib.contextmanager
                def handles(*args, **kwargs):
                    with part.open("r+b") as rw, part.open("rb") as ro:
                        yield rw.fileno(), ro.fileno()

                cmd = [sys.executable, "-c", "raise SystemExit(1)" if reason == "startup-error"
                       else monitor, reason]
                with patch.object(Path, "resolve", return_value=part), \
                     patch("dual_run.handoff.subprocess.run", return_value=found), \
                     patch("dual_run.handoff.handles", handles), \
                     patch("dual_run.handoff.run") as udisks:
                    error = self.assertRaisesRegex(ValueError, "control channel") if reason == "startup-error" else contextlib.nullcontext()
                    with error, handoff(info) as (fds, clean):
                        background_session(cmd, tmp, os.environ, fds, clean)
                    operations = [call.args[0][1] for call in udisks.call_args_list]
                    self.assertEqual(operations, ["unmount", "mount"] if restore else ["unmount"])
                    if restore:
                        self.assertEqual(udisks.call_args.args[0][-2:], ["--options", "ro"])
