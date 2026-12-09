import http.client
import os
import shutil
import subprocess
from pathlib import Path
import socket
import socketserver
import tempfile
import threading
import unittest
import uuid

from dual_run.drag_out import Requests, tools_image


class DragOfferTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.endpoint = str(self.folder / "stream")
        server = socketserver.UnixStreamServer(self.endpoint, Requests)
        self.addCleanup(server.server_close)
        server.folder = self.folder
        server.key = "session"
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def request(self, method, path, data=None, key="session"):
        conn = http.client.HTTPConnection("10.0.2.4", 8765)
        self.addCleanup(conn.close)
        conn.sock = socket.socket(socket.AF_UNIX)
        conn.sock.connect(self.endpoint)
        conn.request(method, path, body=data, headers={"X-Dual-Run": key})
        reply = conn.getresponse()
        return reply.status, reply.headers, reply.read()

    def test_session_handshake(self):
        self.assertEqual(self.request("GET", "/session")[0], 404)
        self.assertEqual(self.request("GET", "/ready", key="stale")[0], 404)
        self.assertEqual(self.request("GET", "/ready")[0], 200)

    def test_gesture_cancellation(self):
        gesture = str(uuid.uuid4())
        self.assertEqual(self.request("GET", "/gesture")[0], 409)
        press = self.folder / "press"
        press.write_text(gesture)
        self.assertEqual(self.request("GET", "/gesture", key="stale")[0], 404)
        self.assertEqual(self.request("GET", "/gesture")[2], gesture.encode())
        press.unlink()
        self.assertEqual(self.request("PUT", f"/offer/{gesture}/late", b"data")[0], 409)

    def test_offer_must_match_active_press(self):
        gesture = str(uuid.uuid4())
        url = f"/offer/{gesture}/hello%20world.txt"
        self.assertEqual(self.request("PUT", url, b"old")[0], 409)
        (self.folder / "press").write_text(gesture)
        self.assertEqual(self.request("PUT", url, b"wrong", key="other")[0], 403)
        self.assertEqual(self.request("PUT", f"/offer/{gesture}/..%2Foutside", b"x")[0], 400)
        self.assertEqual(self.request("PUT", url, b"original")[0], 201)
        self.assertEqual(self.request("PUT", url, b"duplicate")[0], 400)
        self.assertEqual((self.folder / gesture / "hello world.txt").read_bytes(), b"original")


@unittest.skipUnless(shutil.which("mformat") and shutil.which("mtype"), "requires mtools")
class ToolsDriveTest(unittest.TestCase):
    def test_windows_app_on_session_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            drive = tools_image(folder, "session-key", os.environ)
            self.assertIn("readonly=on", drive)
            cmd = ["mtype", "-i", str(folder / "tools.img")]
            self.assertEqual(subprocess.check_output(cmd + ["::/key.txt"]), b"session-key")
            exe = subprocess.check_output(cmd + ["::/Transfer.exe"])
            self.assertEqual(exe[:2], b"MZ")
            self.assertEqual(exe, Path(__file__).resolve().parents[1].joinpath(
                "src/dual_run/Transfer.exe").read_bytes())
