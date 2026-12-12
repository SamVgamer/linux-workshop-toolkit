"""Per-application desktop preferences and best-effort GNOME notifications."""
import json
import os
from pathlib import Path
import stat
import tempfile

WORKSHOP = "workshop"
COPY = "super-copy"
SORT = "super-sort"
COMPRESS = "super-compress"
NAMES = {WORKSHOP: "Linux Workshop Toolkit", COPY: "Super Copy",
         SORT: "Super Sort", COMPRESS: "Super Compress"}
EVENTS = {"completion": "Completion", "warning": "Warnings", "failure": "Failures",
          "attention": "Attention required", "cancellation": "Cancellation"}


def config_path(name):
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
    if not base.is_absolute():
        raise ValueError("XDG_CONFIG_HOME must be absolute.")
    return base/"linux-workshop-toolkit"/(name + ".json")


def read_json(path, limit=65536):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                data = stream.read(limit + 1)
                if len(data) <= limit:
                    return json.loads(data)
    except (OSError, ValueError):
        pass
    return None


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Settings path must be a regular file.")
    fd, name = tempfile.mkstemp(prefix=".lwt-settings-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True, indent=2)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def preferences(name):
    data = read_json(config_path(name + "-desktop"))
    defaults = {"notifications": True, "nautilus": True, "quick_start": False,
                **{event: event != "cancellation" for event in EVENTS}}
    if isinstance(data, dict):
        defaults.update({key: data[key] for key in defaults if type(data.get(key)) is bool})
    return defaults


def classify(status):
    status = status.lower()
    if "cancel" in status:
        return "cancellation"
    if any(word in status for word in ("fail", "error", "incomplete", "cutoff", "bad", "stopped")):
        return "failure"
    if any(word in status for word in ("warning", "caution", "unknown")):
        return "warning"
    if status in ("completed", "complete", "pass", "good", "information refreshed"):
        return "completion"
    return None


def notify(app, Gio, name, event, message, key="result"):
    if event not in EVENTS:
        return
    try:
        prefs = preferences(name)
        if prefs["notifications"] and prefs[event] and app.get_is_registered():
            notification = Gio.Notification.new(NAMES[name])
            notification.set_body(message)
            app.send_notification(key, notification)
    except Exception:
        # Notifications are optional, including with an unavailable session bus.
        pass


def settings_button(Gtk, window, name, extra=None):
    button = Gtk.Button(icon_name="emblem-system-symbolic", tooltip_text="Settings")

    def open_settings(_button):
        current = preferences(name)
        dialog = Gtk.Dialog(title=NAMES[name] + " Settings", transient_for=window, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.ACCEPT)
        contents = dialog.get_content_area()
        contents.set_spacing(6)
        for side in ("top", "bottom", "start", "end"):
            getattr(contents, "set_margin_" + side)(12)
        labels = {"notifications": "Desktop notifications", **EVENTS}
        if name != WORKSHOP:
            labels["nautilus"] = "Show menus in Nautilus"
        if name == COPY:
            labels["quick_start"] = "Quick start for “Paste here” copies with Keep All"
        controls = {}
        for key, label in labels.items():
            controls[key] = Gtk.CheckButton(label=label, active=current[key])
            contents.append(controls[key])
        if extra is not None:
            contents.append(Gtk.Separator())
            contents.append(Gtk.Label(label="Save the current setup as defaults.", xalign=0))
        error_label = Gtk.Label(xalign=0, wrap=True)
        contents.append(error_label)

        def response(widget, answer):
            if answer == Gtk.ResponseType.ACCEPT:
                try:
                    if extra is not None:
                        extra()
                    current.update({key: control.get_active() for key, control in controls.items()})
                    write_json(config_path(name + "-desktop"), current)
                except (OSError, ValueError) as error:
                    error_label.set_text(str(error))
                    return
            widget.destroy()

        dialog.connect("response", response)
        dialog.present()

    button.connect("clicked", open_settings)
    return button


def run_standalone(app_id, name, create_window, root):
    """Route file manager requests through the registered application."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=NAMES[name])
    parser.add_argument("--version", action="version", version=(root/"VERSION").read_text().strip())
    parser.add_argument("--context", type=Path, help=argparse.SUPPRESS)
    parser.parse_args()
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango

        if os.geteuid() == 0:
            raise RuntimeError("Run " + NAMES[name] + " as your normal user.")
        if not Gtk.init_check():
            raise RuntimeError("GTK display unavailable.")
        app = Gtk.Application(application_id=app_id, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)

        def command_line(application, command):
            import desktop_context
            try:
                args = parser.parse_args(command.get_arguments()[1:])
            except SystemExit as error:
                return error.code
            existing = application.get_active_window()
            if not args.context:
                for window in application.get_windows():
                    if not getattr(window, "lwt_compact_job", False) and not isinstance(window, Gtk.Dialog):
                        window.present()
                        return 0
            try:
                payload = desktop_context.load(name, args.context) if args.context else None
                window, _controls = create_window(application, Gtk, GLib, Gio, Gdk, Pango,
                                                  root=root, request=payload)
                window.lwt_compact_job = desktop_context.compact_window(payload)
                window.present()
            except (ValueError, OSError, RuntimeError, GLib.Error) as error:
                if not args.context:
                    print(NAMES[name] + ": " + str(error), file=sys.stderr)
                    return 1
                dialog = Gtk.MessageDialog(application=application, transient_for=existing,
                                           modal=True, buttons=Gtk.ButtonsType.CLOSE,
                                           text="Could not open the Nautilus selection")
                dialog.set_property("secondary-text", str(error))
                dialog.connect("response", lambda widget, _response: widget.destroy())
                dialog.present()
                return 1
            return 0

        app.connect("command-line", command_line)
        return app.run(sys.argv)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        print(NAMES[name] + ": " + str(error), file=sys.stderr)
        return 1
