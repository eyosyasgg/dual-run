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
            ro, rw = os.O_RDONLY, os.O_RDWR
            for kind, modes, valid in (("boot", (ro, ro), True), ("data", (rw, ro), True),
                                       ("boot", (rw, ro), False), ("data", (ro, rw), False),
                                       ("data", (rw, rw), False), ("persistent", (rw, ro, ro), True),
                                       ("persistent", (rw, rw, ro), False)):
                data = kind == "data"
                parts = [(str(p), "", 0) for p in (files[:1] if data else files)]

                def send(cmd):
                    with socket.socket(socket.AF_UNIX) as peer:
                        peer.connect(cmd[-3])
                        fds = array.array("i", [os.open(parts[0 if data or i == 2 else i][0], mode) for i, mode in enumerate(modes)])
                        try:
                            peer.sendmsg([b"R"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, fds)])
                        finally:
                            for fd in fds:
                                os.close(fd)

                with self.subTest(kind=kind, modes=modes), patch.object(storage, "run", send):
                    if valid:
                        with storage.handles(parts, data=data, persistent=kind == "persistent") as received:
                            self.assertEqual(len(received), len(modes))
                    else:
                        with self.assertRaisesRegex(ValueError, "access mode"):
                            with storage.handles(parts, data=data, persistent=kind == "persistent"):
                                self.fail("Mismatched handles accepted")
