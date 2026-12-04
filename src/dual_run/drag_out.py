"""Session-private Explorer drag offers for the QEMU GTK viewer."""
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler
import os
from pathlib import Path
import re
import secrets
import shutil
import socketserver
import subprocess
import tempfile
import threading
from urllib.parse import unquote

ENDPOINT = "http://10.0.2.4:8765"
LIMIT = 16 * 1024**2


def installer():
    return (r"""@echo off
setlocal
set "agentDir=%LOCALAPPDATA%\DualRunDrag"
if not exist "%agentDir%" mkdir "%agentDir%"
curl.exe --noproxy "*" -fsS http://10.0.2.4:8765/startup.ps1 -o "%agentDir%\startup.tmp"
if errorlevel 1 goto failed
move /y "%agentDir%\startup.tmp" "%agentDir%\startup.ps1" >nul
if errorlevel 1 goto failed
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'Dual-run Explorer drag.lnk')); $s.TargetPath=(Get-Command powershell.exe).Source; $s.Arguments='-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File '+[char]34+(Join-Path $env:agentDir 'startup.ps1')+[char]34; $s.Save()"
if errorlevel 1 goto failed
powershell.exe -NoProfile -STA -ExecutionPolicy RemoteSigned -File "%agentDir%\startup.ps1"
if not errorlevel 1 exit /b 0
:failed
echo Agent setup failed. See the message above and the DualRunDrag startup.log in LocalAppData.
pause
exit /b 1
""").replace("\n", "\r\n").encode("ascii")


class Requests(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def reply(self, status, data=b"", attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        if data:
            self.wfile.write(data)

    def gesture(self):
        try:
            return (self.server.folder / "press").read_text().strip()
        except FileNotFoundError:
            return ""

    def do_GET(self):
        if self.headers.get("Host") != "10.0.2.4:8765":
            return self.reply(403)
        if self.path == "/":
            return self.reply(200, installer(), "dual-run-drag.cmd")
        if self.path == "/startup.ps1":
            return self.reply(200, Path(__file__).with_name("drag_startup.ps1").read_bytes())
        if self.path == "/ready" and self.headers.get("X-Dual-Run") == self.server.key:
            print("Windows Explorer drag agent ready.", flush=True)
            return self.reply(200)
        if self.path == "/agent.ps1":
            return self.reply(200, self.server.agent)
        if self.path == "/gesture" and self.headers.get("X-Dual-Run") == self.server.key:
            gesture = self.gesture()
            return self.reply(200 if gesture else 409, gesture.encode())
        self.reply(404)

    def do_PUT(self):
        if (self.headers.get("Host") != "10.0.2.4:8765" or
                self.headers.get("X-Dual-Run") != self.server.key):
            return self.reply(403)
        match = re.fullmatch(r"/offer/([0-9a-f-]{36})/([^/?]+)", self.path)
        if not match or match[1] != self.gesture():
            return self.reply(409)
        try:
            name = unquote(match[2], errors="strict")
            size = int(self.headers.get("Content-Length", "-1"))
            if (name in ("", ".", "..") or "/" in name or "\\" in name or
                    any(ord(c) < 32 for c in name) or len(name.encode()) > 255 or not 0 <= size <= LIMIT):
                return self.reply(400)
            folder = self.server.folder
            if shutil.disk_usage(folder).free < size + 32 * 1024**2:
                return self.reply(507)
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                file = Path(tmp) / name
                with file.open("xb") as out:
                    while size:
                        chunk = self.rfile.read(min(size, 65536))
                        if not chunk:
                            return self.reply(400)
                        out.write(chunk)
                        size -= len(chunk)
                if self.gesture() != match[1]:
                    return self.reply(409)
                # The directory rename publishes a single complete file for this press.
                Path(tmp).rename(folder / match[1])
            print(f"Explorer offered {name!r} to the viewer.", flush=True)
            self.reply(201)
        except (ValueError, OSError):
            self.reply(400)


@contextlib.contextmanager
def native_drag(env):
    cc = shutil.which("cc")
    if not cc or not shutil.which("pkg-config") or not shutil.which("socat"):
        raise ValueError("--drag-out requires cc, pkg-config, GTK 3 headers and socat.")
    with tempfile.TemporaryDirectory(prefix="dual-drag-", dir="/tmp") as tmp:
        folder = Path(tmp)
        module = folder / "dualdrag.so"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "gtk+-3.0"], text=True).split()
        subprocess.run([cc, "-shared", "-fPIC", "-O2", "-o", str(module),
                        str(Path(__file__).with_name("viewer_drag.c")), *flags], check=True)
        with socketserver.UnixStreamServer(str(folder / "stream"), Requests) as server:
            server.folder = folder
            server.key = secrets.token_hex(32)
            server.agent = Path(__file__).with_name("explorer_drag.ps1").read_bytes().replace(
                b"@KEY@", server.key.encode())
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                guest_env = dict(env, DUAL_RUN_DRAG_DIR=tmp,
                                 GTK_MODULES=":".join(filter(None, [env.get("GTK_MODULES"), str(module)])))
                nic = ("user,model=e1000e,restrict=on,ipv6=off,guestfwd=tcp:10.0.2.4:8765-"
                       f"cmd:{shutil.which('socat')} - UNIX-CONNECT:{folder}/stream")
                print("Waiting for the Windows drag agent. First sign-in setup: http://10.0.2.4:8765/", flush=True)
                yield guest_env, nic, "type=11,value=dual-run:drag-out:" + hashlib.sha256(server.agent).hexdigest()
            finally:
                server.shutdown()
                thread.join()
