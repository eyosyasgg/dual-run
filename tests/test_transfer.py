"""Exercise transfer authentication, publication and filename handling."""
import http.client
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from dual_run.transfer import TransferServer, stage_file


class FileDrop(unittest.TestCase):
    def test_transfer_between_panels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox = root / "in", root / "out"
            inbox.mkdir()
            outbox.mkdir()
            original = root / "résumé #1.txt"
            original.write_bytes(b"from Omarchy")
            stage_file(original, outbox)

            with TransferServer(outbox, inbox, "secret") as server:
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    def request(method, path, body=None, auth=True, headers=None):
                        headers = dict(headers or {})
                        if auth:
                            headers["X-Dual-Run-Token"] = "secret"
                        conn = http.client.HTTPConnection(*server.server_address, timeout=3)
                        try:
                            conn.request(method, path, body, headers)
                            if headers.get("Content-Length") == "50":
                                conn.sock.shutdown(1)
                            result = conn.getresponse()
                            return result.status, result.read()
                        finally:
                            conn.close()

                    self.assertEqual(request("GET", "/files", auth=False)[0], 403)
                    status, listing = request("GET", "/files")
                    self.assertEqual(status, 200)
                    entry, = json.loads(listing)
                    self.assertEqual(entry["name"], original.name)
                    self.assertEqual(request("GET", "/files/" + entry["id"]), (200, b"from Omarchy"))
                    self.assertEqual(request("PUT", "/files/%2e%2e%2fescape", b"bad")[0], 400)
                    self.assertEqual(request("PUT", "/files/interrupted", b"short",
                                             headers={"Content-Length": "50"})[0], 400)
                    self.assertEqual(list(inbox.iterdir()), [])
                    self.assertEqual(request("PUT", "/files/from%20Windows.txt", b"first")[0], 200)
                    self.assertEqual(request("PUT", "/files/from%20Windows.txt", b"second")[0], 200)
                    self.assertEqual((inbox / "from Windows.txt").read_bytes(), b"first")
                    self.assertEqual((inbox / "1-from Windows.txt").read_bytes(), b"second")
                finally:
                    server.shutdown()
                    thread.join()
