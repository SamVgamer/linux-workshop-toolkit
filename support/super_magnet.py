"""Standalone magnet collection; no network access or elevated privileges."""
from contextlib import contextmanager
import fcntl
import sys
import json
import os
import re
import tempfile
import stat
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlsplit
import base64
import magnet_browser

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

DROP_MIMES = ("text/uri-list", "text/x-moz-url", "text/plain;charset=utf-8", "text/plain", "text/html")
MAX_DROP_BYTES = 1024 * 1024


def decode_drop(data, mime):
    """Read a browser drag as text, never open dropped files or URLs."""
    if mime == "text/x-moz-url":
        if data.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in data:
            text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-16-le")
        else:
            text = data.decode("utf-8")
        # Firefox pairs each URL with a human-readable title.
        return "\n".join(text.splitlines()[::2]).strip()
    text = data.decode("utf-8-sig")
    if mime == "text/uri-list":
        return "\n".join(line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#"))
    if mime == "text/html":
        class Links(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.links = []
            def handle_starttag(self, tag, attrs):
                if tag == "a":
                    self.links.extend(value for name, value in attrs if name == "href" and value and identity(value))
        parser = Links()
        parser.feed(text)
        return "\n".join(parser.links)
    return text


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


def private_collection_dir(path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Collection directory must be private")


@contextmanager
def collection_lock(path):
    private_collection_dir(path)
    fd = os.open(path.parent/"collection.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("Unsafe collection lock")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def mutate(path, operation):
    with collection_lock(path):
        before = load(path)
        after, result = operation(before)
        if before != after:
            save(path, after)
        return after, result


def capture_link(path, link):
    if not identity(link):
        return "invalid"
    def merge(existing):
        links, duplicates = collect(existing, link)
        return links, "duplicate" if duplicates else "added" if links != existing else "invalid"
    _, result = mutate(path, merge)
    return result


def collection_path():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state") / "linux-workshop-toolkit/super-magnet/links.json"


def save_json(path, value):
    private_collection_dir(path)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def save(path, links):
    save_json(path, links)


def load_auto_add(path):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 4096:
            return False
        value = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(value, dict) and value.get("auto_add_pasted") is True
    except (OSError, ValueError):
        return False


def create_app(path=None, *, non_unique=False):
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gtk, Gdk, Gio, GLib
    if path is None:
        path = collection_path()
    preferences = path.parent / "preferences.json"
    class App(Gtk.Application):
        def __init__(self):
            super().__init__(application_id="io.github.samvgamer.SuperMagnet",
                             flags=Gio.ApplicationFlags.NON_UNIQUE if non_unique else Gio.ApplicationFlags.FLAGS_NONE)
            self.links = []
            self.duplicates = 0
            self.generation = 0
            self.monitor_generation = 0
            self.copy_serial = 0
            self.last_copied = None
            self.clip_handler = None
            self.collection_monitor = None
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
            box.append(Gtk.Label(label="Wayland can restrict clipboard monitoring. Browser shortcuts capture hovered links directly, even while the app is closed.", xalign=0, wrap=True))
            self.clip = win.get_display().get_clipboard()
            self.clip_handler = self.clip.connect("changed", self.changed)
            win.connect("close-request", self.close_window)
            self.monitor.connect("toggled", self.toggle)
            self.entry = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
            entry_scroll = Gtk.ScrolledWindow(min_content_height=85, child=self.entry)
            paste_row = Gtk.Box(spacing=12)
            paste_row.append(Gtk.Label(label="Paste magnet links", xalign=0, hexpand=True))
            self.auto_add_paste = Gtk.CheckButton(label="Automatically add pasted or dropped links")
            self.auto_add_paste.set_active(load_auto_add(preferences))
            self.auto_add_paste.connect("toggled", self.save_paste_preference)
            self.entry.get_buffer().connect("paste-done", self.paste_done)
            self.entry.get_buffer().connect_after("insert-text", self.bulk_insert_done)
            self.bulk_add_pending = False
            paste_row.append(self.auto_add_paste)
            box.append(paste_row)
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
            button("Copy All", self.copy_all, row)
            button("Copy Selected", lambda: self.copy(self.selected()), row)
            button("Remove Selected", self.remove_selected, row)
            button("Clear All", self.clear_all, row)
            row2 = Gtk.Box(spacing=6)
            box.append(row2)
            button("Import text", lambda: self.file_dialog(False), row2)
            button("Export text", lambda: self.file_dialog(True), row2)
            button("Browser shortcuts…", self.browser_dialog, row2)
            box.append(self.status)
            # The TextView has its own built-in drop controller. Handle browser
            # drags on the window's capture phase before it inserts raw text.
            def attach_drop(widget):
                target = Gtk.DropTargetAsync.new(Gdk.ContentFormats.new(list(DROP_MIMES)), Gdk.DragAction.COPY)
                target.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
                target.connect("drop", self.read_drop)
                widget.add_controller(target)
            attach_drop(win)
            attach_drop(self.entry)
            try:
                private_collection_dir(path)
                self.links = load(path)
                self.refresh()
                self.collection_monitor = Gio.File.new_for_path(str(path.parent)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
                self.collection_monitor.connect("changed", self.external_change)
            except (OSError, ValueError) as exc:
                self.status.set_text("Could not load collection: " + str(exc))
                self.load_failed = True
            win.present()
        def close_window(self, *_):
            self.generation += 1
            if self.collection_monitor is not None:
                self.collection_monitor.cancel()
                self.collection_monitor = None
            if self.clip_handler is not None:
                self.clip.disconnect(self.clip_handler)
                self.clip_handler = None
            return False
        def external_change(self, monitor, file, other, event):
            if any(item and item.get_path() == str(path) for item in (file, other)):
                self.reload_external()
        def reload_external(self):
            if self.load_failed:
                return
            try:
                links = load(path)
                if links != self.links:
                    self.links = links
                    self.refresh()
            except (OSError, ValueError) as exc:
                self.status.set_text("Could not reload collection: " + str(exc))
        def browser_dialog(self):
            window = Gtk.Window(title="Super Magnet browser shortcuts", transient_for=self.get_active_window(), modal=True)
            window.set_default_size(500, 350)
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            for side in ("top", "bottom", "start", "end"):
                getattr(panel, "set_margin_"+side)(16)
            window.set_child(panel)
            info = Gtk.Label(label="Optional Chromium-based browser extension. It sends only the hovered magnet when you use your assigned button. No clipboard or browsing history is collected.", wrap=True, xalign=0)
            panel.append(info)
            browsers = list(magnet_browser.BROWSERS)
            select = Gtk.DropDown.new_from_strings(browsers)
            panel.append(select)
            status = Gtk.Label(wrap=True, xalign=0, selectable=True)
            def prepare(*_):
                try:
                    extension = magnet_browser.setup(browsers[select.get_selected()])
                    status.set_text("Prepared extension folder:\n" + str(extension) + "\n\nIn your browser open Extensions, enable Developer mode and choose Load unpacked. Select the folder above. Open the Super Magnet extension popup to choose a mouse button and enable each desired website.")
                    self.clip.set(str(extension))
                except (OSError, ValueError) as exc:
                    status.set_text("Setup failed: " + str(exc))
            def disconnect(*_):
                try:
                    magnet_browser.disconnect(browsers[select.get_selected()])
                    status.set_text("Browser connection removed. Remove the Super Magnet extension from your browser as well.")
                except (OSError, ValueError) as exc:
                    status.set_text("Disconnect failed: " + str(exc))
            for label, fn in (("Prepare extension and copy folder path", prepare), ("Disconnect selected browser", disconnect)):
                button = Gtk.Button(label=label)
                button.connect("clicked", fn)
                panel.append(button)
            panel.append(status)
            window.present()
        def clear_all(self):
            if not self.links:
                return
            dialog = Gtk.MessageDialog(transient_for=self.get_active_window(), modal=True,
                                       text="Clear all collected links?", secondary_text="This removes the saved collection.")
            dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
            dialog.add_button("Clear All", Gtk.ResponseType.ACCEPT)
            def response(d, code):
                if code == Gtk.ResponseType.ACCEPT:
                    self.replace(lambda _: ([], None))
                d.destroy()
            dialog.connect("response", response)
            dialog.present()
        def refresh(self):
            selected = {row.get_child().get_text() for row in self.list.get_selected_rows()}
            while self.list.get_first_child():
                self.list.remove(self.list.get_first_child())
            for link in self.links:
                label = Gtk.Label(label=link, xalign=0, wrap=True, selectable=False)
                self.list.append(label)
                if link in selected:
                    self.list.select_row(label.get_parent())
            self.status.set_text(f"{len(self.links)} links · {self.duplicates} duplicates ignored")
        def selected(self):
            return [self.links[index] for index in sorted(row.get_index() for row in self.list.get_selected_rows())]
        def remove_selected(self):
            chosen = set(self.selected())
            self.replace(lambda existing: ([link for link in existing if link not in chosen], None))
        def replace(self, operation):
            if getattr(self, "load_failed", False):
                self.status.set_text("Collection could not be loaded; original file preserved.")
                return False
            try:
                links, _ = mutate(path, operation)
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
            def merge(existing):
                links, duplicates = collect(existing, text)
                return links, (len(links) - len(existing), duplicates)
            try:
                links, (added, duplicates) = mutate(path, merge)
            except (OSError, ValueError) as exc:
                self.status.set_text("Save failed: " + str(exc))
                return False
            self.duplicates += duplicates
            self.links = links
            self.refresh()
            if added and self.notifications.get_active():
                try:
                    notice = Gio.Notification.new("Super Magnet")
                    notice.set_body(f"Collected {added} new magnet link(s).")
                    self.send_notification("collected", notice)
                except Exception:
                    pass
            elif not added and not duplicates:
                self.status.set_text(f"{len(self.links)} links · No valid magnets found")
            return True
        def save_paste_preference(self, button):
            try:
                save_json(preferences, {"auto_add_pasted": button.get_active()})
            except (OSError, ValueError) as exc:
                self.status.set_text("Could not save preference: " + str(exc))
        def read_drop(self, _target, drop, _x, _y):
            generation = self.generation
            data = bytearray()
            finished = False
            def finish(success):
                nonlocal finished
                if not finished:
                    finished = True
                    drop.finish(Gdk.DragAction.COPY if success else Gdk.DragAction(0))
            def failed(error):
                if generation == self.generation:
                    self.status.set_text("Could not read dropped link: " + str(error))
                finish(False)
            def read_more(stream, mime):
                def done(obj, result, *_):
                    try:
                        chunk = obj.read_bytes_finish(result).get_data()
                        if not chunk:
                            if generation != self.generation:
                                finish(False)
                                return
                            text = decode_drop(bytes(data), mime)
                            finish(self.handle_drop(text))
                            return
                        data.extend(chunk)
                        if len(data) > MAX_DROP_BYTES:
                            raise ValueError("Dropped text exceeds 1 MiB")
                        read_more(stream, mime)
                    except (GLib.Error, ValueError, UnicodeError) as exc:
                        failed(exc)
                stream.read_bytes_async(65536, GLib.PRIORITY_DEFAULT, None, done)
            def ready(obj, result, *_):
                try:
                    stream, mime = obj.read_finish(result)
                    if stream is None:
                        finish(False)
                        return
                    read_more(stream, mime)
                except (GLib.Error, ValueError) as exc:
                    failed(exc)
            drop.read_async(list(DROP_MIMES), GLib.PRIORITY_DEFAULT, None, ready)
            return True
        def handle_drop(self, text):
            if not text:
                self.status.set_text("No magnet links found in the drop.")
                return False
            buf = self.entry.get_buffer()
            # Keep existing staged text; do not join two URI tokens accidentally.
            if buf.get_char_count():
                buf.insert(buf.get_end_iter(), "\n" + text)
            else:
                buf.set_text(text)
            if self.auto_add_paste.get_active():
                self.add_entry()
            else:
                self.status.set_text("Dropped text ready. Choose Add pasted links to collect it.")
            return True
        def bulk_insert_done(self, _buffer, _location, text, _length):
            # GtkTextView's own drag implementation can insert a whole URI
            # without emitting paste-done. A normal single keystroke must not
            # trigger collection of a partially typed magnet.
            if not self.auto_add_paste.get_active() or len(text) < 2 or self.bulk_add_pending:
                return
            self.bulk_add_pending = True
            generation = self.generation
            def collect_after_insert():
                self.bulk_add_pending = False
                if generation == self.generation and self.auto_add_paste.get_active():
                    buf = self.entry.get_buffer()
                    if buf.get_char_count():
                        self.add_entry()
                return False
            GLib.idle_add(collect_after_insert)
        def paste_done(self, *_):
            if self.auto_add_paste.get_active():
                self.add_entry()
        def add_entry(self):
            buf = self.entry.get_buffer()
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            links, _ = collect([], text)
            if not links:
                self.status.set_text("No valid magnet links found. The pasted text was retained.")
                return
            if self.add(text):
                buf.set_text("")
        def copy_all(self):
            self.reload_external()
            self.copy(self.links)
        def copy(self, links):
            if links:
                self.last_copied = "\n".join(links)
                self.copy_serial += 1
                self.clip.set(self.last_copied)
                self.status.set_text(f"Copied {len(links)} link(s), one per line.")
        def toggle(self, *_):
            self.monitor_generation += 1
            if self.monitor.get_active():
                self.changed(self.clip)
        def changed(self, clip):
            if self.monitor.get_active() and not clip.is_local():
                self.read_clipboard()
        def read_clipboard(self, manual=False):
            generation = self.generation
            monitor_generation = self.monitor_generation
            copy_serial = self.copy_serial
            def done(obj, result, *_):
                if generation != self.generation or (not manual and (monitor_generation != self.monitor_generation or not self.monitor.get_active())):
                    return
                try:
                    value = obj.read_text_finish(result)
                    # An older asynchronous read can resolve against our own
                    # later Copy All content. Ignore only that exact own value,
                    # retaining pending reads of different external magnets.
                    if not manual and copy_serial != self.copy_serial and value == self.last_copied:
                        return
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
                            self.reload_external()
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
    if len(sys.argv) > 1 and sys.argv[1] == "--native-messaging":
        if len(sys.argv) < 3 or sys.argv[2] != magnet_browser.ORIGIN:
            return 1
        magnet_browser.native_message(sys.stdin.buffer, sys.stdout.buffer,
                                      lambda link: capture_link(collection_path(), link))
        return 0
    return create_app().run(None)

if __name__ == "__main__":
    raise SystemExit(main())

