"""Copy files between drop panels using a session-private QEMU forward."""
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
from urllib.parse import unquote

ADDRESS = "10.0.2.4"
PORT = 8765
MAX_FILE = 2 * 1024**3
RESERVE = 512 * 1024**2


def filename(name):
    reserved = r"(?i)(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\.|$)"
    if (not name or len(name.encode("utf-8")) > 220 or name.rstrip(" .") != name
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or re.match(reserved, name)):
        raise ValueError("Unsupported file name.")
    return name


def copy_exact(source, destination, length):
    if not 0 <= length <= MAX_FILE:
        raise ValueError("Files must be at most 2 GiB.")
    if shutil.disk_usage(destination.parent).free < length + RESERVE:
        raise ValueError("Insufficient free space.")
    with destination.open("xb") as output:
        while length:
            block = source.read(min(length, 1024**2))
            if not block:
                raise ValueError("File transfer ended early.")
            output.write(block)
            length -= len(block)


def stage_file(source, outbox):
    name = filename(source.name)
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Drop regular files individually.")
        with tempfile.TemporaryDirectory(prefix=".sending-", dir=outbox) as tmp:
            folder = Path(tmp)
            copy_exact(handle, folder / name, info.st_size)
            folder.rename(outbox / secrets.token_hex(16))


def receive_file(source, inbox, name, length):
    with tempfile.TemporaryDirectory(prefix=".receiving-", dir=inbox) as tmp:
        temp = Path(tmp) / "file"
        copy_exact(source, temp, length)
        destination = inbox / name
        for attempt in range(100):
            try:
                os.link(temp, destination)
                return
            except FileExistsError:
                destination = inbox / f"{attempt + 1}-{name}"
        raise ValueError("Too many files with that name.")


class TransferServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, outbox, inbox, token):
        self.outbox = outbox
        self.inbox = inbox
        self.token = token
        self.upload_lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), TransferRequest)

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(30)
        return conn, address


class TransferRequest(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def authorized(self):
        token = self.headers.get("X-Dual-Run-Token", "")
        if hmac.compare_digest(token.encode("utf-8"), self.server.token.encode("ascii")):
            return True
        self.send_error(403)
        return False

    def send_bytes(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == "/files":
            files = []
            for directory in self.server.outbox.iterdir():
                if re.fullmatch(r"[0-9a-f]{32}", directory.name):
                    item, = directory.iterdir()
                    files.append({"id": directory.name, "name": item.name})
            self.send_bytes(json.dumps(files).encode(), "application/json")
            return
        match = re.fullmatch(r"/files/([0-9a-f]{32})", self.path)
        if not match:
            self.send_error(404)
            return
        directory = self.server.outbox / match[1]
        if not directory.is_dir():
            self.send_error(404)
            return
        item, = directory.iterdir()
        with item.open("rb") as source:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(source.fileno()).st_size))
            self.end_headers()
            try:
                shutil.copyfileobj(source, self.wfile, length=1024**2)
            except OSError:
                pass  # The receiving side may cancel or close.

    def do_PUT(self):
        if not self.authorized():
            return
        if not self.path.startswith("/files/"):
            self.send_error(404)
            return
        if not self.server.upload_lock.acquire(blocking=False):
            self.send_error(409, "Another upload is active.")
            return
        try:
            name = filename(unquote(self.path[len("/files/"):], errors="strict"))
            length = int(self.headers.get("Content-Length", "-1"))
            receive_file(self.rfile, self.server.inbox, name, length)
        except (ValueError, OSError):
            self.send_error(400, "File rejected or transfer interrupted.")
        else:
            self.send_bytes(b"Saved", "text/plain")
        finally:
            self.server.upload_lock.release()


@contextlib.contextmanager
def drop_session(folder, env, output_root, socat):
    token = secrets.token_hex(32)
    session = token[:12]
    output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    inbox = output_root / session
    inbox.mkdir(mode=0o700)
    outbox = folder / "outgoing"
    outbox.mkdir()
    disk = folder / "drop.img"
    with disk.open("xb") as image:
        image.truncate(4 * 1024**2)
    subprocess.run(["mformat", "-i", str(disk), "-v", "DUALDROP", "::"], env=env, check=True)
    script = Path(__file__).with_name("drop-panel.ps1").read_text()
    script = script.replace("@TOKEN@", token).replace("@SESSION@", session).replace("@URL@", f"http://{ADDRESS}:{PORT}")
    for name, content in (
        ("DropPanel.ps1", script),
        ("Open.cmd", '@echo off\npowershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0DropPanel.ps1"\nif errorlevel 1 pause\n'),
    ):
        subprocess.run(["mcopy", "-i", str(disk), "-", f"::/{name}"], env=env,
                       input=content.replace("\n", "\r\n").encode("ascii"), check=True)
    with TransferServer(outbox, inbox, token) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            with subprocess.Popen(["/usr/bin/python3", str(Path(__file__).with_name("drop_panel.py")),
                                   str(outbox), str(inbox)], start_new_session=True) as panel:
                try:
                    port = server.server_address[1]
                    print(f"In Windows, open DUALDROP and double-click Open.cmd. Linux receives files in {inbox}.", flush=True)
                    yield (f"user,model=e1000e,restrict=on,ipv6=off,guestfwd=tcp:{ADDRESS}:{PORT}"
                           f"-cmd:{socat} - TCP4:127.0.0.1:{port}")
                finally:
                    panel.terminate()
        finally:
            server.shutdown()
            worker.join()
