"""GTK drop target for a running dual-run session."""
from pathlib import Path
import subprocess
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from transfer import stage_file


def main():
    outbox, inbox = map(Path, sys.argv[1:])
    app = Gtk.Application()

    def activate(application):
        window = Gtk.ApplicationWindow(application=application, title="Dual-run file drop")
        window.set_default_size(440, 220)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(16)
        target = Gtk.Button(label="Drop files here to send to Windows")
        target.set_vexpand(True)
        status = Gtk.Label(label="In Windows, open DUALDROP and run Open.cmd.")
        status.set_wrap(True)
        received = Gtk.Button(label="Open received files")
        received.connect("clicked", lambda _: subprocess.Popen(["xdg-open", str(inbox)]))
        busy = False

        def finish(message):
            nonlocal busy
            busy = False
            status.set_text(message)
            return False

        def drop(controller, value, x, y):
            nonlocal busy
            if busy:
                return False
            paths = [Path(path) for file in value.get_files() if (path := file.get_path())]
            if not paths:
                return False
            busy = True
            status.set_text("Copying files…")

            def send():
                errors = []
                for path in paths:
                    try:
                        stage_file(path, outbox)
                    except (OSError, ValueError) as exc:
                        errors.append(f"{path.name}: {exc}")
                GLib.idle_add(finish, "\n".join(errors) if errors else
                              f"{len(paths)} file(s) ready. Click Receive files in Windows.")

            threading.Thread(target=send, daemon=True).start()
            return True

        controller = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY)
        controller.connect("drop", drop)
        target.add_controller(controller)
        for widget in (target, status, received):
            box.append(widget)
        window.set_child(box)
        window.present()

    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
