import sys
import os
import time
import stat
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
from super_magnet import collect, identity, save, load, create_app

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
            window.close()


if __name__ == "__main__":
    unittest.main()

