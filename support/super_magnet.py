"""Standalone magnet collection; no network access or elevated privileges."""
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
import base64

def identity(link):
    try:
        parsed = urlsplit(link)
        if parsed.scheme.lower() != "magnet" or parsed.netloc or parsed.path:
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
            seen.update(keys)
            continue
        result.append(link)
        seen.update(keys)
    return result, duplicates

def save(path, links):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(links, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def main():
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gdk, Gio
    path = Path(os.environ.get("XDG_STATE_HOME", str(Path.home()/".local/state"))) / "linux-workshop-toolkit/super-magnet/links.json"
    class App(Gtk.Application):
        def __init__(self):
            super().__init__(application_id="io.github.samvgamer.SuperMagnet")
            self.links = []
            self.duplicates = 0
            self.generation = 0
        def do_activate(self):
            if self.get_active_window():
                self.get_active_window().present()
                return
            win = Gtk.ApplicationWindow(application=self, title="Super Magnet")
            win.set_default_size(760, 540)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            for side in ("top","bottom","start","end"):
                getattr(box, "set_margin_"+side)(16)
            win.set_child(box)
            self.status = Gtk.Label(xalign=0, wrap=True)
            self.monitor = Gtk.CheckButton(label="Monitor clipboard while open")
            box.append(self.monitor)
            self.clip = win.get_display().get_clipboard()
            self.clip.connect("changed", self.changed)
            self.monitor.connect("toggled", self.toggle)
            self.entry = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
            entry_scroll = Gtk.ScrolledWindow(min_content_height=80, child=self.entry)
            box.append(entry_scroll)
            def button(label, fn, parent):
                b = Gtk.Button(label=label)
                b.connect("clicked", lambda *_: fn())
                parent.append(b)
            button("Add pasted links", self.add_entry, box)
            self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE)
            scroll = Gtk.ScrolledWindow(vexpand=True, child=self.list)
            box.append(scroll)
            row = Gtk.Box(spacing=6)
            box.append(row)
            button("Copy All", lambda: self.copy(self.links), row)
            button("Copy Selected", lambda: self.copy(self.selected()), row)
            button("Remove Selected", lambda: self.replace([x for x in self.links if x not in self.selected()]), row)
            button("Clear All", lambda: self.replace([]), row)
            row2 = Gtk.Box(spacing=6)
            box.append(row2)
            button("Import text", lambda: self.file_dialog(False), row2)
            button("Export text", lambda: self.file_dialog(True), row2)
            box.append(self.status)
            drop = Gtk.DropTarget.new(str, Gdk.DragAction.COPY)
            drop.connect("drop", lambda _, value, x, y: self.add(value) or True)
            win.add_controller(drop)
            try:
                if path.exists():
                    data = json.loads(path.read_text())
                    if not isinstance(data, list) or not all(isinstance(x,str) and identity(x) for x in data):
                        raise ValueError("Invalid collection")
                    self.links = data
                self.refresh()
            except (OSError, ValueError) as exc:
                self.status.set_text("Could not load collection: " + str(exc))
                self.load_failed = True
            win.present()
        def refresh(self):
            while self.list.get_first_child():
                self.list.remove(self.list.get_first_child())
            for link in self.links:
                label = Gtk.Label(label=link, xalign=0, wrap=True, selectable=False)
                self.list.append(label)
            self.status.set_text(f"{len(self.links)} links · {self.duplicates} duplicates ignored")
        def selected(self):
            return [self.links[row.get_index()] for row in self.list.get_selected_rows()]
        def replace(self, links):
            if getattr(self, "load_failed", False):
                self.status.set_text("Collection could not be loaded; original file preserved.")
                return
            try:
                save(path, links)
            except OSError as exc:
                self.status.set_text("Save failed: " + str(exc))
                return
            self.links = links
            self.refresh()
        def add(self, text):
            links, duplicates = collect(self.links, text)
            self.duplicates += duplicates
            if links != self.links:
                self.replace(links)
            else:
                self.status.set_text(f"{len(self.links)} links · {self.duplicates} duplicates ignored")
        def add_entry(self):
            buf = self.entry.get_buffer()
            self.add(buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True))
        def copy(self, links):
            if links:
                self.clip.set("\n".join(links))
        def toggle(self, *_):
            self.generation += 1
            if self.monitor.get_active():
                self.changed(self.clip)
        def changed(self, clip):
            if not self.monitor.get_active():
                return
            self.generation += 1
            generation = self.generation
            def done(obj, result):
                try:
                    value = obj.read_text_finish(result)
                    if value and generation == self.generation and self.monitor.get_active():
                        self.add(value)
                except Exception:
                    pass
            clip.read_text_async(None, done)
        def file_dialog(self, exporting):
            dialog = Gtk.FileChooserNative(title="Export magnet links" if exporting else "Import magnet links", transient_for=self.get_active_window(), action=Gtk.FileChooserAction.SAVE if exporting else Gtk.FileChooserAction.OPEN)
            def response(d, code):
                if code == Gtk.ResponseType.ACCEPT:
                    try:
                        file = d.get_file()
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
    return App().run(None)

if __name__ == "__main__":
    raise SystemExit(main())
