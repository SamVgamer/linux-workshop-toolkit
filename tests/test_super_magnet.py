import sys
import os
import time
import stat
import io
import json
import struct
import subprocess
import shutil
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
from super_magnet import collect, identity, save, load, create_app, capture_link, mutate, load_auto_add, save_json, decode_drop
import magnet_browser

class MagnetTests(unittest.TestCase):
    def test_collection(self):
        a = "magnet:?xt=urn:btih:" + "a"*40
        b = "magnet:?xt=urn:btih:" + "b"*40
        links, duplicates = collect([], a + "\n" + b + "\n" + a + "&dn=other")
        self.assertEqual(links, [a,b])
        self.assertEqual(duplicates, 1)
        self.assertEqual("\n".join(links), a+"\n"+b)
    def test_invalid(self):
        self.assertEqual(collect([], "hello magnet:?xt=bad"), ([],0))
    def test_base32(self):
        self.assertEqual(identity("magnet:?xt=urn:btih:"+"A"*32), identity("magnet:?xt=urn:btih:"+"0"*40))
    def test_v2_and_hybrid(self):
        v1 = "magnet:?xt=urn:btih:" + "a"*40
        v2 = "magnet:?xt=urn:btmh:1220" + "b"*64
        hybrid = v1 + "&xt=urn:btmh:1220" + "b"*64
        self.assertEqual(collect([], hybrid + "\n" + v1 + "\n" + v2), ([hybrid], 2))
        self.assertEqual(collect([v1], hybrid + "\n" + v2), ([v1, v2], 1))
    def test_reject_fragments_and_control_chars(self):
        magnet = "magnet:?xt=urn:btih:" + "1"*40
        self.assertFalse(identity(magnet + "#bad"))
        self.assertFalse(identity(magnet + "\n"))
        self.assertFalse(identity(None))
    def test_save(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"state"/"links.json"
            save(p, [])
            self.assertEqual(p.read_text(), "[]")
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            a = "magnet:?xt=urn:btih:" + "a"*40
            save(p, [a])
            self.assertEqual(load(p), [a])
            p.write_text("malformed")
            with self.assertRaises(ValueError):
                load(p)
            self.assertEqual(p.read_text(), "malformed")

    def test_native_message_and_concurrent_transactions(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"state/links.json"
            links = ["magnet:?xt=urn:btih:" + f"{n:040x}" for n in range(16)]
            with ProcessPoolExecutor(max_workers=4, mp_context=multiprocessing.get_context("spawn")) as pool:
                results = list(pool.map(capture_link, [path]*len(links), links))
            self.assertEqual(results, ["added"]*len(links))
            self.assertEqual(set(load(path)), set(links))
            self.assertEqual(capture_link(path, links[0]), "duplicate")
            self.assertEqual(capture_link(path, "https://example.test"), "invalid")
            mutate(path, lambda current: ([link for link in current if link != links[0]], None))
            self.assertEqual(set(load(path)), set(links[1:]))
            def send(request):
                body = json.dumps(request).encode()
                output = io.BytesIO()
                magnet_browser.native_message(io.BytesIO(struct.pack("=I", len(body))+body), output,
                                              lambda link: capture_link(path, link))
                data = output.getvalue()
                self.assertEqual(struct.unpack("=I", data[:4])[0], len(data[4:]))
                return json.loads(data[4:])
            self.assertEqual(send({"link":links[0]}), {"status":"added"})
            self.assertEqual(send({"link":links[0]}), {"status":"duplicate"})
            self.assertEqual(send({"link":"bad"}), {"status":"invalid"})
            self.assertEqual(send({"ping":True}), {"status":"ready"})
            self.assertEqual(send({"link":links[0],"command":"invalid"}), {"status":"invalid"})
            output = io.BytesIO()
            magnet_browser.native_message(io.BytesIO(struct.pack("=I", 2**30)), output, lambda _: self.fail("oversized message accepted"))
            self.assertEqual(json.loads(output.getvalue()[4:]), {"status":"error"})

    @unittest.skipUnless(shutil.which("node"), "requires Node for generated script tests")
    def test_browser_scripts(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            repo = Path(__file__).resolve().parents[1]
            folder = magnet_browser.setup("Google Chrome", root=root/"browser", launcher=repo/"tools/SuperMagnet",
                                          manifest_path=root/"manifest.json")
            for filename in ("background.js", "mouse.js", "popup.js"):
                subprocess.run(["node", "--check", str(folder/filename)], check=True)
            subprocess.run(["node", str(repo/"tests/test_magnet_browser.js"), str(folder)], check=True, timeout=10)

    def test_browser_setup_real_native_host_and_disconnect(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            launcher = Path(__file__).resolve().parents[1]/"tools/SuperMagnet"
            root = base/"browser"
            manifest = base/"manifest.json"
            folder = magnet_browser.setup("Google Chrome", root=root, launcher=launcher, manifest_path=manifest)
            data = json.loads(manifest.read_text())
            self.assertEqual(data["allowed_origins"], [magnet_browser.ORIGIN])
            extension = json.loads((folder/"manifest.json").read_text())
            self.assertNotIn("host_permissions", extension)
            self.assertNotIn("content_scripts", extension)
            self.assertEqual(extension["optional_host_permissions"], ["http://*/*", "https://*/*"])
            link = "magnet:?xt=urn:btih:" + "a"*40
            body = json.dumps({"link":link}).encode()
            env = {**os.environ,"XDG_STATE_HOME":str(base/"state")}
            def run(origin):
                return subprocess.run([data["path"],origin], input=struct.pack("=I",len(body))+body,
                                      capture_output=True, env=env, timeout=5)
            result = run(magnet_browser.ORIGIN)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(json.loads(result.stdout[4:]), {"status":"added"})
            self.assertEqual(json.loads(run(magnet_browser.ORIGIN).stdout[4:]), {"status":"duplicate"})
            self.assertNotEqual(run("chrome-extension://untrusted/").returncode, 0)
            self.assertEqual(load(base/"state/linux-workshop-toolkit/super-magnet/links.json"), [link])
            magnet_browser.setup("Google Chrome", root=root, launcher=launcher, manifest_path=manifest)
            magnet_browser.disconnect("Google Chrome", root=root, manifest_path=manifest)
            self.assertFalse(manifest.exists())
            manifest.write_text('{"foreign":true}')
            with self.assertRaises(ValueError):
                magnet_browser.setup("Google Chrome", root=root, launcher=launcher, manifest_path=manifest)
            with self.assertRaises(ValueError):
                magnet_browser.disconnect("Google Chrome", root=root, manifest_path=manifest)
            self.assertEqual(manifest.read_text(), '{"foreign":true}')

    def test_browser_drag_formats(self):
        link = "magnet:?xt=urn:btih:" + "a"*40 + "&dn=Sample"
        other = "magnet:?xt=urn:btih:" + "b"*40
        self.assertEqual(decode_drop(("# browser\r\n" + link + "\r\n" + other + "\r\n").encode(), "text/uri-list"), link+"\n"+other)
        self.assertEqual(decode_drop((link+"\nDisplay name").encode("utf-16-le"), "text/x-moz-url"), link)
        self.assertEqual(decode_drop(link.encode(), "text/plain;charset=utf-8"), link)
        html = '<a href="'+link.replace("&","&amp;")+'">Sample</a><a href="https://example.test">Other</a>'
        self.assertEqual(decode_drop(html.encode(), "text/html"), link)
        self.assertEqual(decode_drop(b"<p>not a link</p>","text/html"), "")

    def test_paste_preference_defaults_and_persists(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"state/preferences.json"
            self.assertFalse(load_auto_add(path))
            save_json(path, {"auto_add_pasted":True})
            self.assertTrue(load_auto_add(path))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            save_json(path, {"auto_add_pasted":False})
            self.assertFalse(load_auto_add(path))

    def test_unsafe_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"links.json"
            target = Path(d)/"other"
            target.write_text("[]")
            p.symlink_to(target)
            with self.assertRaises(ValueError):
                load(p)


@unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION") == "1", "requires a GTK display")
class MagnetGtkTests(unittest.TestCase):
    def test_collect_copy_and_manual_clipboard(self):
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import GLib
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"state/links.json"
            app = create_app(path, non_unique=True)
            self.assertTrue(app.register(None))
            app.activate()
            window = app.get_active_window()
            self.addCleanup(window.close)
            a = "magnet:?xt=urn:btih:" + "a"*40
            b = "magnet:?xt=urn:btih:" + "b"*40
            c = "magnet:?xt=urn:btih:" + "c"*40
            self.assertFalse(app.monitor.get_active())
            app.entry.get_buffer().set_text(a + "\n" + b)
            app.add_entry()
            self.assertEqual(load(path), [a, b])
            app.monitor.set_active(True)
            duplicates = app.duplicates
            app.copy(app.links)
            result = []
            app.clip.read_text_async(None, lambda obj, res, *_: result.append(obj.read_text_finish(res)))
            def spin_until(predicate):
                loop = GLib.MainContext.default()
                end = time.monotonic() + 3
                while not predicate():
                    self.assertLess(time.monotonic(), end)
                    while loop.pending():
                        loop.iteration(False)
                    time.sleep(.01)
            spin_until(lambda: bool(result))
            self.assertEqual(result[0], a + "\n" + b)
            self.assertEqual(app.duplicates, duplicates)
            app.clip.set(c)
            app.read_clipboard(manual=True)
            spin_until(lambda: len(app.links) == 3)
            self.assertEqual(load(path), [a, b, c])
            app.list.select_row(app.list.get_row_at_index(2))
            app.list.select_row(app.list.get_row_at_index(0))
            self.assertEqual(app.selected(), [a, c])
            d_link = "magnet:?xt=urn:btih:" + "d"*40
            self.assertEqual(capture_link(path, d_link), "added")
            spin_until(lambda: len(app.links) == 4)
            self.assertEqual(app.selected(), [a, c])
            # Controlled async clipboard callbacks: two rapid changes must both complete.
            class PendingClipboard:
                def __init__(self): self.callbacks = []
                def is_local(self): return False
                def set(self, value): self.value = value
                def read_text_async(self, cancellable, callback): self.callbacks.append(callback)
                def read_text_finish(self, value): return value
            real_clip = app.clip
            fake = PendingClipboard()
            app.clip = fake
            e = "magnet:?xt=urn:btih:" + "e"*40
            f = "magnet:?xt=urn:btih:" + "f"*40
            app.changed(fake)
            app.changed(fake)
            self.assertEqual(len(fake.callbacks), 2)
            app.copy([a,b])
            fake.callbacks[0](fake, e)
            fake.callbacks[1](fake, f)
            self.assertEqual(load(path), [a,b,c,d_link,e,f])
            before_duplicates = app.duplicates
            app.changed(fake)
            app.copy([a,b])
            fake.callbacks[-1](fake, a + "\n" + b)
            self.assertEqual(app.duplicates, before_duplicates)
            app.changed(fake)
            app.monitor.set_active(False)
            fake.callbacks[-1](fake, "magnet:?xt=urn:btih:" + "1"*40)
            self.assertEqual(len(load(path)), 6)
            app.clip = real_clip
            self.assertFalse(app.auto_add_paste.get_active())
            app.auto_add_paste.set_active(True)
            self.assertTrue(load_auto_add(path.parent/"preferences.json"))
            target = "magnet:?xt=urn:btih:" + "2"*40 + "&dn=full-name"
            app.clip.set(target)
            app.entry.emit("paste-clipboard")
            spin_until(lambda: target in load(path))
            self.assertEqual(app.entry.get_buffer().get_char_count(), 0)
            app.clip.set("not a magnet")
            app.entry.emit("paste-clipboard")
            spin_until(lambda: app.entry.get_buffer().get_char_count() > 0)
            self.assertNotIn("not a magnet", load(path))
            app.auto_add_paste.set_active(False)
            self.assertFalse(load_auto_add(path.parent/"preferences.json"))
            app.entry.get_buffer().set_text("")
            drop_link = "magnet:?xt=urn:btih:" + "3"*40
            self.assertTrue(app.handle_drop(drop_link))
            self.assertNotIn(drop_link, load(path))
            app.add_entry()
            self.assertIn(drop_link, load(path))
            app.auto_add_paste.set_active(True)
            drop_link2 = "magnet:?xt=urn:btih:" + "4"*40
            self.assertTrue(app.handle_drop(drop_link2))
            self.assertIn(drop_link2, load(path))
            self.assertEqual(app.entry.get_buffer().get_char_count(), 0)
            # Exercise GTK's native text insertion fallback independently of
            # our explicit DropTargetAsync and paste-done handlers.
            native = "magnet:?xt=urn:btih:" + "6"*40 + "&dn=Native"
            app.entry.get_buffer().insert_at_cursor(native)
            spin_until(lambda: native in load(path))
            self.assertEqual(app.entry.get_buffer().get_char_count(), 0)
            window.close()

    @unittest.skipUnless(shutil.which("xdotool") and os.environ.get("GDK_BACKEND") == "x11", "requires xdotool X11 drag")
    def test_real_uri_drop_into_editor(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gtk, Gdk, GLib
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"state/links.json"
            app = create_app(path, non_unique=True)
            self.assertTrue(app.register(None))
            app.activate()
            window = app.get_active_window()
            source = Gtk.Window(title="LWT Magnet drag source", default_width=230, default_height=150)
            label = Gtk.Label(label="Drag magnet")
            source.set_child(label)
            link = "magnet:?xt=urn:btih:" + "5"*40 + "&dn=full-uri"
            drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)
            events = []
            drag.connect("drag-begin", lambda *_: events.append("begin"))
            drag.connect("drag-end", lambda *_: events.append("end"))
            drag.set_content(Gdk.ContentProvider.new_for_bytes("text/uri-list", GLib.Bytes.new((link+"\r\n").encode())))
            label.add_controller(drag)
            source.present()
            def spin_until(predicate, timeout=5):
                loop = GLib.MainContext.default()
                end = time.monotonic() + timeout
                while not predicate():
                    self.assertLess(time.monotonic(), end, "Timed out waiting for GTK drop")
                    while loop.pending():
                        loop.iteration(False)
                    time.sleep(.01)
            def xid(title):
                result = subprocess.run(["xdotool","search","--onlyvisible","--name",title],capture_output=True,text=True)
                return result.stdout.strip().splitlines()[-1] if result.returncode == 0 and result.stdout.strip() else None
            try:
                spin_until(lambda: xid("^Super Magnet$") and xid("^LWT Magnet drag source$"))
                target_id, source_id = xid("^Super Magnet$"), xid("^LWT Magnet drag source$")
                subprocess.run(["xdotool","windowmove",target_id,"400","40"],check=True)
                subprocess.run(["xdotool","windowmove",source_id,"20","40"],check=True)
                # Let both geometry moves reach the X server and GTK.
                loop = GLib.MainContext.default()
                deadline = time.monotonic() + .35
                while time.monotonic() < deadline:
                    while loop.pending(): loop.iteration(False)
                    time.sleep(.01)
                app.auto_add_paste.set_active(True)
                ok, bounds = app.entry.compute_bounds(window)
                self.assertTrue(ok)
                x, y = str(int(bounds.get_x()+20)), str(int(bounds.get_y()+20))
                # Two motions begin the drag, then the drop lands directly inside the TextView.
                process = subprocess.Popen(["xdotool","mousemove","--window",source_id,"70","60","mousedown","1","sleep","0.15",
                   "mousemove","--window",source_id,"110","80","sleep","0.25","mousemove","--window",target_id,x,y,
                   "sleep","0.3","mousemove","--window",target_id,str(int(x)+10),str(int(y)+10),"sleep","0.3","mouseup","1"])
                try:
                    spin_until(lambda: link in load(path) and process.poll() is not None)
                except AssertionError as exc:
                    diagnostics = [subprocess.run(["xdotool","getwindowgeometry",id],capture_output=True,text=True).stdout for id in (source_id,target_id)]
                    self.fail(f"{exc}; drag events={events}; target={x},{y}; geometry={diagnostics}; status={app.status.get_text()}; editor chars={app.entry.get_buffer().get_char_count()}")
                self.assertEqual(process.returncode,0)
                self.assertEqual(app.entry.get_buffer().get_char_count(), 0)
            finally:
                source.close()
                window.close()


if __name__ == "__main__":
    unittest.main()

