import http.client
from pathlib import Path
import socket
import socketserver
import tempfile
import threading
import unittest
import uuid

from dual_run.drag_out import Requests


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
        server.agent = b"agent"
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

    def test_launcher_download(self):
        status, headers, cmd = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("dual-run-drag.cmd", headers["Content-Disposition"])
        self.assertIn(b"http://10.0.2.4:8765/startup.ps1", cmd)
        self.assertIn(b"GetFolderPath('Startup')", cmd)
        self.assertIn(b"OEMStringArray", self.request("GET", "/startup.ps1")[2])
        self.assertEqual(self.request("GET", "/ready", key="stale")[0], 404)
        self.assertEqual(self.request("GET", "/ready")[0], 200)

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
