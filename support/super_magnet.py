"""Standalone magnet collection; no network access or elevated privileges."""
import json
import os
import re
import tempfile
import stat
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
import base64

def identity(link):
    if not isinstance(link, str) or any(ch.isspace() or ord(ch) < 32 for ch in link):
        return ()
    try:
        parsed = urlsplit(link)
        if parsed.scheme.lower() != "magnet" or parsed.netloc or parsed.path or parsed.fragment:
            return ()
        keys = []
        for key, value in parse_qsl(parsed.query):
            if key.lower() != "xt":
                continue
            value = value.lower()
            if re.fullmatch(r"urn:btih:[0-9a-f]{40}", value):
                keys.append(value)
            elif re.fullmatch(r"urn:btih:[a-z2-7]{32}", value):
                keys.append("urn:btih:" + base64.b32decode(value[9:].upper()).hex())
            elif re.fullmatch(r"urn:btmh:1220[0-9a-f]{64}", value):
                keys.append(value)
        return tuple(keys)
    except (ValueError, TypeError):
        return ()

def collect(existing, text):
    result = list(existing)
    seen = {key for link in result for key in identity(link)}
    duplicates = 0
    for link in re.findall(r'magnet:\?[^\s<>"\']+', text, re.I):
        keys = identity(link)
        if not keys:
            continue
        if seen.intersection(keys):
            duplicates += 1
            continue
        result.append(link)
        seen.update(keys)
    return result, duplicates

def load(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return []
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError("Unsafe collection file")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(identity(link) for link in data):
        raise ValueError("Invalid collection")
    return data


def save(path, links):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Collection directory must be private")
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(links, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def create_app(path=None, *, non_unique=False):
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gtk, Gdk, Gio
    if path is None:
        path = Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state") / "linux-workshop-toolkit/super-magnet/links.json"
    class App(Gtk.Application):
        def __init__(self):
            super().__init__(application_id="io.github.samvgamer.SuperMagnet",
                             flags=Gio.ApplicationFlags.NON_UNIQUE if non_unique else Gio.ApplicationFlags.FLAGS_NONE)
            self.links = []
            self.duplicates = 0
            self.generation = 0
            self.clip_handler = None
            self.load_failed = False
        def do_activate(self):
            if self.get_active_window():
                self.get_active_window().present()
                return
            self.load_failed = False
            win = Gtk.ApplicationWindow(application=self, title="Super Magnet")
            win.set_default_size(760, 540)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            for side in ("top","bottom","start","end"):
                getattr(box, "set_margin_"+side)(16)
            win.set_child(box)
            self.status = Gtk.Label(xalign=0, wrap=True)
            box.append(Gtk.Label(label="Collect magnet links, then copy them as one link per line.", xalign=0, wrap=True))
            self.monitor = Gtk.CheckButton(label="Monitor clipboard while open")
            box.append(self.monitor)
            self.notifications = Gtk.CheckButton(label="Notify when links are collected")
            box.append(self.notifications)
            box.append(Gtk.Label(label="Wayland may restrict clipboard access while this window is unfocused. Use Add clipboard or paste links manually. Closing stops monitoring.", xalign=0, wrap=True))
            self.clip = win.get_display().get_clipboard()
            self.clip_handler = self.clip.connect("changed", self.changed)
            win.connect("close-request", self.close_window)
            self.monitor.connect("toggled", self.toggle)
            self.entry = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
            entry_scroll = Gtk.ScrolledWindow(min_content_height=85, child=self.entry)
            box.append(Gtk.Label(label="Paste magnet links", xalign=0))
            box.append(entry_scroll)
            def button(label, fn, parent):
                b = Gtk.Button(label=label)
                b.connect("clicked", lambda *_: fn())
                parent.append(b)
            input_row = Gtk.Box(spacing=6)
            box.append(input_row)
            button("Add pasted links", self.add_entry, input_row)
            button("Add clipboard", lambda: self.read_clipboard(manual=True), input_row)
            self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE)
            scroll = Gtk.ScrolledWindow(vexpand=True, child=self.list)
            box.append(scroll)
            row = Gtk.Box(spacing=6)
            box.append(row)
            button("Copy All", lambda: self.copy(self.links), row)
            button("Copy Selected", lambda: self.copy(self.selected()), row)
            button("Remove Selected", lambda: self.replace([x for x in self.links if x not in self.selected()]), row)
            button("Clear All", self.clear_all, row)
            row2 = Gtk.Box(spacing=6)
            box.append(row2)
            button("Import text", lambda: self.file_dialog(False), row2)
            button("Export text", lambda: self.file_dialog(True), row2)
            box.append(self.status)
            drop = Gtk.DropTarget.new(str, Gdk.DragAction.COPY)
            drop.connect("drop", lambda _, value, x, y: self.add(value))
            win.add_controller(drop)
            try:
                self.links = load(path)
                self.refresh()
            except (OSError, ValueError) as exc:
                self.status.set_text("Could not load collection: " + str(exc))
                self.load_failed = True
            win.present()
        def close_window(self, *_):
            self.generation += 1
            if self.clip_handler is not None:
                self.clip.disconnect(self.clip_handler)
                self.clip_handler = None
            return False
        def clear_all(self):
            if not self.links:
                return
            dialog = Gtk.MessageDialog(transient_for=self.get_active_window(), modal=True,
                                       text="Clear all collected links?", secondary_text="This removes the saved collection.")
            dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
            dialog.add_button("Clear All", Gtk.ResponseType.ACCEPT)
            def response(d, code):
                if code == Gtk.ResponseType.ACCEPT:
                    self.replace([])
                d.destroy()
            dialog.connect("response", response)
            dialog.present()
        def refresh(self):
            while self.list.get_first_child():
                self.list.remove(self.list.get_first_child())
            for link in self.links:
                label = Gtk.Label(label=link, xalign=0, wrap=True, selectable=False)
                self.list.append(label)
            self.status.set_text(f"{len(self.links)} links · {self.duplicates} duplicates ignored")
        def selected(self):
            return [self.links[index] for index in sorted(row.get_index() for row in self.list.get_selected_rows())]
        def replace(self, links):
            if getattr(self, "load_failed", False):
                self.status.set_text("Collection could not be loaded; original file preserved.")
                return False
            try:
                save(path, links)
            except (OSError, ValueError) as exc:
                self.status.set_text("Save failed: " + str(exc))
                return False
            self.links = links
            self.refresh()
            return True
        def add(self, text):
            if self.load_failed:
                self.status.set_text("Collection could not be loaded; original file preserved.")
                return False
            links, duplicates = collect(self.links, text)
            added = len(links) - len(self.links)
            self.duplicates += duplicates
            if added:
                if not self.replace(links):
                    return False
                if self.notifications.get_active():
                    try:
                        notice = Gio.Notification.new("Super Magnet")
                        notice.set_body(f"Collected {added} new magnet link(s).")
                        self.send_notification("collected", notice)
                    except Exception:
                        pass
            else:
                self.status.set_text(f"{len(self.links)} links · {self.duplicates} duplicates ignored" +
                                     (" · No valid magnets found" if not duplicates else ""))
            return True
        def add_entry(self):
            buf = self.entry.get_buffer()
            if self.add(buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)):
                buf.set_text("")
        def copy(self, links):
            if links:
                self.generation += 1
                self.clip.set("\n".join(links))
                self.status.set_text(f"Copied {len(links)} link(s), one per line.")
        def toggle(self, *_):
            self.generation += 1
            if self.monitor.get_active():
                self.changed(self.clip)
        def changed(self, clip):
            if self.monitor.get_active() and not clip.is_local():
                self.read_clipboard()
        def read_clipboard(self, manual=False):
            self.generation += 1
            generation = self.generation
            def done(obj, result, *_):
                if generation != self.generation or not (manual or self.monitor.get_active()):
                    return
                try:
                    value = obj.read_text_finish(result)
                    if value:
                        self.add(value)
                    elif manual:
                        self.status.set_text("Clipboard contains no text. Paste links into the text box.")
                except Exception:
                    if manual:
                        self.status.set_text("Clipboard unavailable. Paste links into the text box.")
            self.clip.read_text_async(None, done)
        def file_dialog(self, exporting):
            dialog = Gtk.FileChooserNative(title="Export magnet links" if exporting else "Import magnet links", transient_for=self.get_active_window(), action=Gtk.FileChooserAction.SAVE if exporting else Gtk.FileChooserAction.OPEN)
            def response(d, code):
                if code == Gtk.ResponseType.ACCEPT:
                    try:
                        file = d.get_file()
                        if not file.is_native():
                            raise ValueError("Choose a local text file")
                        if exporting:
                            file.replace_contents("\n".join(self.links).encode(), None, False, Gio.FileCreateFlags.PRIVATE, None)
                        else:
                            ok, data, _ = file.load_contents(None)
                            if ok:
                                self.add(data.decode("utf-8"))
                    except Exception as exc:
                        self.status.set_text("File operation failed: " + str(exc))
                d.destroy()
            dialog.connect("response", response)
            dialog.show()
    return App()


def main():
    return create_app().run(None)

if __name__ == "__main__":
    raise SystemExit(main())

