"""Share one selected NTFS volume through a session-private SMB server."""
import contextlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import time

HOST = "10.0.2.4"


def mounted_volume(part):
    cmd = ["findmnt", "-J", "-S", part["path"], "-o", "TARGET,MAJ:MIN,FSTYPE,OPTIONS"]
    info = subprocess.run(cmd, capture_output=True)
    if info.returncode == 1:
        subprocess.run(["udisksctl", "mount", "--no-user-interaction", "-b", part["path"]],
                       check=True)
        info = subprocess.run(cmd, capture_output=True)
    info.check_returncode()
    entries = json.loads(info.stdout)["filesystems"]
    if len(entries) != 1:
        raise ValueError("Select a volume mounted at exactly one host location.")
    entry = entries[0]
    if entry["maj:min"] != part["maj:min"] or entry["fstype"] not in ("ntfs", "ntfs3"):
        raise ValueError("The selected volume requires a native NTFS mount.")
    if "rw" not in entry["options"].split(","):
        raise ValueError("File sharing needs a writable host mount for GameInstalls.")
    return Path(entry["target"])


@contextlib.contextmanager
def server(folder, source, games, package):
    state = folder / "smb"
    state.mkdir(mode=0o700)
    extra = []
    if package:
        package = package.resolve()
        modules = state / "modules"
        modules.mkdir()
        for directory, prefix in ((Path("/usr/lib/samba"), "/clientlibs"),
                                  (package / "lib/samba", "/serverlibs")):
            for item in directory.iterdir():
                if not (modules / item.name).is_symlink():
                    (modules / item.name).symlink_to(prefix + "/" + item.name)
        extra = ["--ro-bind", str(package / "bin"), "/sambabin",
                 "--ro-bind", "/usr/lib/samba", "/clientlibs",
                 "--ro-bind", str(package / "lib/samba"), "/serverlibs",
                 "--ro-bind", str(modules), "/usr/lib/samba"]
        pdbedit, smbd = "/sambabin/pdbedit", "/sambabin/smbd"
    else:
        pdbedit, smbd = shutil.which("pdbedit"), shutil.which("smbd")
        if not pdbedit or not smbd:
            raise ValueError("Install Samba server tools or supply --samba-runtime.")
        pdbedit, smbd = str(Path(pdbedit).resolve()), str(Path(smbd).resolve())
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    config = ["[global]", "netbios name = DUALRUN", "interfaces = 127.0.0.1",
              "bind interfaces only = yes", "smb ports = " + port, "server signing = mandatory",
              "guest account = root", "map to guest = Never", "disable spoolss = yes",
              "load printers = no", "passdb backend = tdbsam:/state/private/passdb.tdb"]
    for key, name in (("private dir","private"), ("state directory","state"), ("cache directory","cache"),
                      ("lock directory","lock"), ("pid directory","pid"), ("ncalrpc dir","rpc")):
        (state / name).mkdir()
        config.append(f"{key} = /state/{name}")
    config += ["[Files]", "path = /inputs", "valid users = root", "read only = yes",
               "[Games]", "path = /games", "valid users = root", "read only = no"]
    (state / "smb.conf").write_text("\n".join(config) + "\n")
    wrapper = ["unshare", "--user", "--map-auto", "--map-root-user", "--setgroups", "allow",
               "bwrap", "--cap-add", "CAP_SETGID", "--cap-add", "CAP_SETUID", "--cap-add", "CAP_SYS_CHROOT", "--unshare-pid", "--unshare-ipc",
               "--die-with-parent", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc",
               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
               "--symlink", "usr/bin", "/bin", "--dev", "/dev", "--proc", "/proc",
               "--tmpfs", "/tmp", "--tmpfs", "/var", "--tmpfs", "/run",
               *extra, "--bind", str(state), "/state", "--ro-bind-fd", str(source), "/inputs",
               "--bind-fd", str(games), "/games", "--chdir", "/"]
    password = secrets.token_hex(20)
    subprocess.run([*wrapper, pdbedit, "-s", "/state/smb.conf", "-a", "-u", "root", "-t"],
                   pass_fds=(source, games), input=(password + "\n") * 2, text=True, stdout=subprocess.DEVNULL, check=True)
    auth = state / "auth"
    auth.write_text(f"username=root\npassword={password}\n")
    with subprocess.Popen([*wrapper, smbd, "--foreground", "--no-process-group",
                           "--debug-stdout", "-s", "/state/smb.conf"], start_new_session=True, pass_fds=(source, games)) as proc:
        try:
            for _ in range(50):
                if proc.poll() is not None:
                    raise ValueError("Private Samba server stopped during startup.")
                try:
                    with socket.create_connection(("127.0.0.1", int(port)), timeout=.3):
                        break
                except OSError:
                    time.sleep(.1)
            for share in ("Games", "Files"):
                subprocess.run(["smbclient", "//127.0.0.1/" + share, "-s", "/dev/null", "-p", port,
                                "--client-protection=sign", "-A", str(auth), "-c", "ls"],
                               check=True, timeout=15, stdout=subprocess.DEVNULL)
            yield port, password
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def connect_disk(folder, env, password):
    disk = folder / "connect.img"
    with disk.open("xb") as f:
        f.truncate(4 * 1024**2)
    subprocess.run(["mformat", "-i", str(disk), "-v", "CONNECT", "::"], env=env, check=True)
    unc = rf"\\{HOST}"
    batch = ("@echo off\r\n"
             f"net use * {unc}\\Files {password} /user:root /persistent:no || goto failed\r\n"
             f"net use * {unc}\\Games /persistent:no || goto failed\r\n"
             "echo Choose the Games drive as your installation destination.\r\n"
             "pause\r\nexit /b 0\r\n:failed\r\necho Drive mapping failed.\r\npause\r\nexit /b 1\r\n")
    subprocess.run(["mcopy", "-i", str(disk), "-", "::/Connect.cmd"],
                   env=env, input=batch.encode("ascii"), check=True)


@contextlib.contextmanager
def guest_share(folder, env, part, package):
    mount = mounted_volume(part)
    devno = part["maj:min"]
    with contextlib.ExitStack() as cleanup:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(mount, flags)
        cleanup.callback(os.close, fd)
        dev = os.fstat(fd).st_dev
        if f"{os.major(dev)}:{os.minor(dev)}" != devno:
            raise ValueError("Files mount changed.")
        try:
            os.mkdir("GameInstalls", dir_fd=fd)
        except FileExistsError:
            pass
        games = os.open("GameInstalls", flags, dir_fd=fd)
        cleanup.callback(os.close, games)
        if os.fstat(games).st_dev != dev:
            raise ValueError("GameInstalls is on another filesystem.")
        # Keep the mount busy until sharing has stopped and writes have flushed.
        cleanup.callback(subprocess.run, ["sync", "-f", str(mount)], check=True)
        port, password = cleanup.enter_context(server(folder, fd, games, package))
        connect_disk(folder, env, password)
        yield (f"user,model=e1000e,restrict=on,guestfwd=tcp:{HOST}:445-"
               f"cmd:/usr/bin/socat - TCP4:127.0.0.1:{port}")
