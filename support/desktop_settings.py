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


def settings_button(Gtk, window, name, extra=None, edit_profile=None):
    button = Gtk.Button(icon_name="emblem-system-symbolic", tooltip_text="Settings")

    def open_settings(_button):
        current = preferences(name)
        release = getattr(window, "lwt_release", "")
        title = NAMES[name] + " Settings" + (" — " + release if release else "")
        dialog = Gtk.Dialog(title=title, transient_for=window, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.ACCEPT)
        contents = dialog.get_content_area()
        contents.set_spacing(6)
        for side in ("top", "bottom", "start", "end"):
            getattr(contents, "set_margin_" + side)(12)
        labels = {"notifications": "Desktop notifications", **EVENTS}
        if name != WORKSHOP:
            labels["nautilus"] = "Show menus in Nautilus"
        if name == COPY and edit_profile is None:
            labels["quick_start"] = "Quick start for “Paste here” copies with Keep All"
        controls = {}
        for key, label in labels.items():
            controls[key] = Gtk.CheckButton(label=label, active=current[key])
            contents.append(controls[key])
        if edit_profile is not None:
            profile = Gtk.Button(label="Context Menu Profile…", halign=Gtk.Align.START)
            profile.connect("clicked", lambda _: edit_profile(dialog))
            contents.append(profile)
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


def context_profile_fields(destination_title="Default destination (optional)"):
    return {
        "enabled": ("Run Files actions with this profile", True),
        "destination": (destination_title, ""),
    }


def validated_context_profile(fields, values):
    result = {}
    for key, (label, default, *choices) in fields.items():
        value = values.get(key, default)
        if (type(value) is not type(default) or
                isinstance(value, str) and ("\0" in value or len(value) > 4096)):
            raise ValueError("Invalid context profile value for " + label)
        if choices:
            allowed = choices[0]
            if value not in allowed:
                raise ValueError("Context profile selection unavailable for " + label)
        result[key] = value
    return result


def edit_context_profile(Gtk, parent, name, fields, initial, validate, presets=None):
    from desktop_context import profile_path
    path = profile_path(name)
    stored = read_json(path)
    values = {key: initial[key] for key in fields if key in initial}
    if isinstance(stored, dict):
        values.update(stored)
    dialog = Gtk.Dialog(title=NAMES[name] + " Context Menu Profile", transient_for=parent, modal=True)
    dialog.set_default_size(540, 510)
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("Save profile", Gtk.ResponseType.ACCEPT)
    scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    for side in ("top", "bottom", "start", "end"):
        getattr(area, "set_margin_" + side)(12)
    scroller.set_child(area)
    dialog.get_content_area().append(scroller)
    widgets = {}
    folder_picker = None
    if presets:
        names = list(presets)
        picker = Gtk.DropDown.new_from_strings(["Load a compression preset…", *names])
        area.append(picker)

        def apply_preset(widget, _param):
            selected = widget.get_selected()
            if selected:
                for key, value in presets[names[selected-1]].items():
                    widgets[key][2](value)
                widget.set_selected(0)

        picker.connect("notify::selected", apply_preset)
    for key, (label, default, *choices) in fields.items():
        value = values.get(key, default)
        if type(value) is not type(default):
            value = default
        if type(default) is bool:
            widget = Gtk.CheckButton(label=label)
            get, set_value = widget.get_active, widget.set_active
        else:
            area.append(Gtk.Label(label=label, xalign=0, wrap=True))
            if choices and isinstance(choices[0], range):
                allowed = choices[0]
                widget = Gtk.SpinButton.new_with_range(allowed.start, allowed.stop-1, 1)
                get, set_value = widget.get_value_as_int, widget.set_value
            elif choices:
                keys = list(choices[0])
                widget = Gtk.DropDown.new_from_strings(list(choices[0].values()))
                get = lambda w=widget, keys=keys: keys[w.get_selected()]
                set_value = lambda v, w=widget, keys=keys: w.set_selected(keys.index(v) if v in keys else 0)
            else:
                widget = Gtk.Entry(hexpand=True)
                get, set_value = widget.get_text, widget.set_text
        set_value(value)
        widgets[key] = (widget, get, set_value)
        if key == "destination":
            row = Gtk.Box(spacing=6)
            row.append(widget)
            choose = Gtk.Button(label="Browse…")

            def browse(_button):
                nonlocal folder_picker
                if folder_picker is not None:
                    return
                folder_picker = Gtk.FileChooserNative.new("Select default destination", dialog,
                                                          Gtk.FileChooserAction.SELECT_FOLDER, "Select", "Cancel")
                def chosen(obj, result):
                    nonlocal folder_picker
                    folder_picker = None
                    folder = obj.get_file()
                    if result == Gtk.ResponseType.ACCEPT and folder is not None and folder.get_path():
                        widgets["destination"][2](folder.get_path())
                    obj.destroy()
                folder_picker.connect("response", chosen)
                folder_picker.show()

            choose.connect("clicked", browse)
            row.append(choose)
            area.append(row)
        else:
            area.append(widget)
    hint = Gtk.Label(label="A destination chosen in Files takes precedence. An empty default lets you pick a folder when needed.",
                     xalign=0, wrap=True, css_classes=["dim-label"])
    area.append(hint)
    issue = Gtk.Label(xalign=0, wrap=True, css_classes=["error"])
    dialog.get_content_area().append(issue)

    def response(widget, code):
        if code == Gtk.ResponseType.ACCEPT:
            try:
                profile = validate({key: item[1]() for key, item in widgets.items()})
                if profile["destination"]:
                    from desktop_context import snapshot
                    profile["destination"] = snapshot(profile["destination"], True)[0]
                write_json(path, profile)
            except (OSError, ValueError) as error:
                issue.set_text(str(error))
                return
        if folder_picker is not None:
            folder_picker.destroy()
        widget.destroy()

    dialog.connect("response", response)
    dialog.present()


def release_action(release):
    return "toolkit-release-" + release.replace(".", "-")


def can_reuse_application(Gio, GLib, app_id, marker):
    """A resident app may still be serving code from before an update."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return True
    try:
        owned = bus.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "NameHasOwner", GLib.Variant("(s)", (app_id,)), GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NONE, 500, None).unpack()[0]
        if not owned:
            return True
        path = "/" + app_id.replace(".", "/")
        bus.call_sync(app_id, path, "org.gtk.Actions", "Describe",
                      GLib.Variant("(s)", (marker,)), None,
                      Gio.DBusCallFlags.NO_AUTO_START, 500, None)
        return True
    except GLib.Error:
        return False


def run_standalone(app_id, name, create_window, root):
    """Route file manager requests through the registered application."""
    import argparse
    import sys

    release = (root/"VERSION").read_text().strip()
    parser = argparse.ArgumentParser(description=NAMES[name])
    parser.add_argument("--version", action="version", version=release)
    parser.add_argument("--context", type=Path, help=argparse.SUPPRESS)
    invocation = parser.parse_args()
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango

        if os.geteuid() == 0:
            raise RuntimeError("Run " + NAMES[name] + " as your normal user.")
        if not Gtk.init_check():
            raise RuntimeError("GTK display unavailable.")
        marker = release_action(release)
        flags = Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        if invocation.context is not None or not can_reuse_application(Gio, GLib, app_id, marker):
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        app = Gtk.Application(application_id=app_id, flags=flags)
        app.add_action(Gio.SimpleAction.new(marker, None))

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
                payload = desktop_context.load(name, args.context, release) if args.context else None
                window, _controls = create_window(application, Gtk, GLib, Gio, Gdk, Pango,
                                                  root=root, request=payload)
                window.lwt_compact_job = desktop_context.compact_window(payload)
                window.lwt_release = release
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
