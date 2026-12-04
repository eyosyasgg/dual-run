import hashlib
import http.client
from pathlib import Path
import socket
import socketserver
import tempfile
import threading
import unittest
import uuid

from dual_run.drag_out import Requests, legacy_marker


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
        self.assertEqual(self.request("GET", "/session")[2], b"session")
        self.assertEqual(self.request("GET", "/ready", key="stale")[0], 404)
        self.assertEqual(self.request("GET", "/ready")[0], 200)

    def test_legacy_bootstrap_digest(self):
        status, _, script = self.request("GET", "/agent.ps1")
        self.assertEqual(status, 200)
        self.assertEqual(legacy_marker(), "type=11,value=dual-run:drag-out:" +
                         hashlib.sha256(script).hexdigest())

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
