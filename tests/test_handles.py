"""Exercise real SCM_RIGHTS transfers using ordinary temporary files."""
import array
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from dual_run import storage


class HandleModes(unittest.TestCase):
    def test_transferred_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = [Path(tmp) / name for name in ("first", "second")]
            for path in files:
                path.touch()
            for data, mode, valid in ((False, os.O_RDONLY, True), (True, os.O_RDWR, True),
                                      (False, os.O_RDWR, False), (True, os.O_RDONLY, False)):
                parts = [(str(p), "", 0) for p in (files[:1] if data else files)]

                def send(cmd):
                    with socket.socket(socket.AF_UNIX) as peer:
                        peer.connect(cmd[-3])
                        fds = array.array("i", [os.open(p, mode) for p, _, _ in parts])
                        try:
                            peer.sendmsg([b"R"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, fds)])
                        finally:
                            for fd in fds:
                                os.close(fd)

                with self.subTest(data=data, mode=mode), patch.object(storage, "run", send):
                    if valid:
                        with storage.handles(parts, data=data) as received:
                            self.assertEqual(len(received), len(parts))
                    else:
                        with self.assertRaisesRegex(ValueError, "access mode"):
                            with storage.handles(parts, data=data):
                                self.fail("Mismatched handles accepted")
