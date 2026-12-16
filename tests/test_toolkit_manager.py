"""Exercise modular installations and release handling with disposable profiles."""

from contextlib import contextmanager
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "support"))
from manager_core import Manager, OLD_MARKER, package_files
from manager_catalog import APPLICATIONS, DEFAULT_APPS


class ManagerTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.home = Path(storage.name) / "home with spaces"
        self.home.mkdir()
        env = patch.dict(os.environ, {"HOME": str(self.home), "XDG_DATA_HOME": str(self.home / "data"),
                                      "XDG_CONFIG_HOME": str(self.home / "config"),
                                      "XDG_STATE_HOME": str(self.home / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.provision = Mock()
        self.prepare = Mock()
        self.manager = Manager(provision=self.provision, prepare=self.prepare)
        self.source = Path(storage.name) / "source"
        self.fixture(ROOT, self.source)

    @staticmethod
    def fixture(source, destination):
        destination.mkdir()
        for name in ("support", "tools", "manager-bin", "assets", "config"):
            shutil.copytree(source / name, destination / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("VERSION", "toolkit-release.json"):
            shutil.copyfile(source / name, destination / name)

    def releases(self, versions):
        """Provide separate checkout fixtures for each channel."""
        sources = {}
        for index, (channel, version) in enumerate(versions.items(), 1):
            path = self.source.parent / channel
            self.fixture(self.source, path)
            (path / "VERSION").write_text(version + "\n")
            sources[channel] = path, f"{index:040x}"

        @contextmanager
        def fetch(channel, *, timeout):
            if channel not in sources:
                raise ValueError("No published release.")
            yield sources[channel]
        self.manager.fetch = Mock(side_effect=fetch)

    def test_selective_install_and_remove_keep_user_data(self):
        self.manager.bootstrap(self.source, ["super-copy"])
        state = self.manager.state()
        self.assertEqual(set(state["apps"]), {"manager", "super-copy"})
        self.assertNotIn("gddrescue", self.provision.call_args.args[0])
        self.assertNotIn("libarchive13t64", self.provision.call_args.args[0])
        self.assertTrue((self.manager.bin / "SuperCopy").is_file())
        self.assertFalse((self.manager.bin / "SuperSort").exists())
        desktop = self.manager.data / "applications/io.github.samvgamer.SuperCopy.desktop"
        self.assertIn(f'TryExec={self.manager.current}/tools/SuperCopy', desktop.read_text())
        workspace = self.home / "Recovery/Recovery jobs/output"
        workspace.parent.mkdir(parents=True)
        workspace.write_text("retain recovery output")
        self.manager.remove("super-copy")
        self.assertFalse((self.manager.bin / "SuperCopy").is_symlink())
        self.assertFalse(desktop.exists())
        self.assertEqual(workspace.read_text(), "retain recovery output")

    def test_magnet_install_repair_and_manager_downgrade_guard(self):
        self.manager.bootstrap(self.source, ["super-magnet"])
        self.assertEqual(set(self.manager.state()["apps"]), {"manager", "super-magnet"})
        self.assertEqual(set(APPLICATIONS["super-magnet"].packages), {"python3-gi", "gir1.2-gtk-4.0"})
        self.assertTrue((self.manager.bin / "SuperMagnet").is_file())
        self.assertTrue((self.manager.current / "apps/super-magnet/support/magnet_browser.py").is_file())
        desktop = self.manager.data / "applications/io.github.samvgamer.SuperMagnet.desktop"
        self.assertTrue(desktop.is_file())
        saved = self.home / "state/linux-workshop-toolkit/super-magnet/links.json"
        saved.parent.mkdir(parents=True)
        saved.write_text("[]")
        self.releases({"stable": "1.4.0", "development": "1.5.4-alpha"})
        active = self.manager.current.readlink()
        with self.assertRaisesRegex(ValueError, "Remove Super Magnet"):
            self.manager.change({"manager": "stable"})
        self.assertEqual(self.manager.current.readlink(), active)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.manager.change({"super-magnet": "stable"})
        self.manager.change({"super-magnet": "development"})
        self.manager.restore(["super-magnet"], rollback=True)
        self.manager.restore(["super-magnet"])
        self.manager.remove("super-magnet")
        self.assertFalse(desktop.exists())
        self.assertFalse((self.manager.bin / "SuperMagnet").is_symlink())
        self.assertEqual(saved.read_text(), "[]")
        self.assertNotIn("super-magnet", self.manager.state()["history"])
        self.manager.change({"manager": "stable"})

    def test_workshop_desktop_launcher_starts_graphical_mode_without_a_terminal(self):
        self.manager.bootstrap(self.source, ["workshop"])
        desktop = self.manager.data / "applications/io.github.samvgamer.WorkshopToolkit.desktop"
        command = next(line[5:] for line in desktop.read_text().splitlines() if line.startswith("Exec="))
        argv = shlex.split(command)
        self.assertEqual(argv, ["/usr/bin/bash", str(self.manager.current / "tools/Tools"), "--gui"])
        script = self.manager.current / "apps/workshop/support/launcher.py"
        script.write_text("from pathlib import Path\nprint((Path(__file__).resolve().parents[1] / 'VERSION').read_text().strip())\n")
        result = subprocess.check_output(argv, stdin=subprocess.DEVNULL, text=True)
        self.assertEqual(result.strip(), "1.5.3-alpha")
        with patch("manager_core.subprocess.Popen") as launch:
            self.manager.launch("workshop")
            launch.assert_called_once_with(argv, stdin=subprocess.DEVNULL, stderr=None, start_new_session=True)

    def test_refresh_only_republishes_owned_desktop_entries(self):
        self.manager.bootstrap(self.source, ["workshop"])
        base = self.manager.data / "applications"
        desktop = base / "io.github.samvgamer.WorkshopToolkit.desktop"
        unowned = base / "io.github.samvgamer.SuperCopy.desktop"
        unowned.write_text("[Desktop Entry]\nName=Unrelated\n")
        before = desktop.stat()
        current = self.manager.current.readlink()
        self.manager.reconcile()
        self.assertEqual(desktop.stat().st_ino, before.st_ino)
        self.manager.reconcile(refresh_desktop=True)
        self.assertNotEqual(desktop.stat().st_ino, before.st_ino)
        self.assertEqual(unowned.read_text(), "[Desktop Entry]\nName=Unrelated\n")
        self.assertEqual(self.manager.current.readlink(), current)

    def test_startup_checks_are_read_only_and_wait_24_hours_between_attempts(self):
        self.manager.bootstrap(self.source, ["super-copy"])
        active = self.manager.current.readlink()
        self.releases({"development": "1.5.4-alpha"})
        attempt = self.manager.root / "manager-startup-check"
        with patch.dict(os.environ, {"LWT_NO_UPDATE_CHECK": "0"}):
            self.assertIn("super-copy", self.manager.startup_update_check())
            self.manager.fetch.assert_called_once_with("development", timeout=15)
            self.assertIsNone(self.manager.startup_update_check())
            self.assertEqual(self.manager.fetch.call_count, 1)

            with patch("manager_core.time.time", return_value=attempt.stat().st_mtime + 86399):
                self.assertIsNone(self.manager.startup_update_check())
            self.assertIn("super-copy", self.manager.change(None, apply=False))
            self.assertEqual(self.manager.fetch.call_count, 2)

            with patch("manager_core.time.time", return_value=attempt.stat().st_mtime + 86400):
                self.assertIn("super-copy", self.manager.startup_update_check())
            self.assertEqual(self.manager.fetch.call_count, 3)
        self.assertEqual(self.manager.current.readlink(), active)

    def test_failed_startup_check_also_honors_the_cooldown(self):
        self.manager.bootstrap(self.source, [])
        self.releases({})
        with patch.dict(os.environ, {"LWT_NO_UPDATE_CHECK": "0"}):
            with self.assertRaisesRegex(ValueError, "No published release"):
                self.manager.startup_update_check()
            self.assertIsNone(self.manager.startup_update_check())
        self.manager.fetch.assert_called_once_with("development", timeout=15)

    def test_updates_rollback_and_offline_repair(self):
        self.manager.bootstrap(self.source, ["super-copy", "super-sort"])
        start = self.manager.state()
        self.releases({"stable": "1.3.0", "development": "1.5.4-alpha"})
        self.manager.change({"super-copy": "stable"})
        changed = self.manager.state()
        self.assertEqual(changed["apps"]["super-copy"]["channel"], "stable")
        self.assertEqual(changed["apps"]["super-copy"]["version"], "1.3.0")
        self.assertEqual(changed["apps"]["super-sort"], start["apps"]["super-sort"])
        self.manager.change(None)
        self.assertEqual(self.manager.state()["apps"]["super-sort"]["version"], "1.5.4-alpha")
        self.manager.restore(["super-copy"], rollback=True)
        self.assertEqual(self.manager.state()["apps"]["super-copy"]["channel"], "development")
        self.assertEqual(self.manager.state()["apps"]["super-copy"]["version"], "1.5.3-alpha")
        app = self.manager.current / "apps/super-copy"
        (app / "tools/SuperCopy").unlink()
        self.manager.fetch.reset_mock()
        self.manager.restore(["super-copy"])
        self.manager.fetch.assert_not_called()
        self.assertTrue((app / "tools/SuperCopy").exists())
        self.assertEqual((app / "VERSION").read_text().strip(), "1.5.3-alpha")

    def test_failed_or_declined_update_keeps_active_generation(self):
        self.manager.bootstrap(self.source, ["super-copy"])
        self.releases({"development": "1.5.4-alpha"})
        active = self.manager.current.readlink()
        self.manager.change({"super-copy": None}, confirm=lambda _: False)
        self.assertEqual(self.manager.current.readlink(), active)
        self.prepare.side_effect = OSError("simulated interrupted staging")
        with self.assertRaisesRegex(OSError, "interrupted"):
            self.manager.change(None)
        self.assertEqual(self.manager.current.readlink(), active)
        self.assertEqual(self.manager.state()["apps"]["super-copy"]["version"], "1.5.3-alpha")
        self.prepare.side_effect = None
        self.manager.change(None)
        self.assertEqual(self.manager.state()["apps"]["super-copy"]["version"], "1.5.4-alpha")

    def test_reconcile_restores_registration_after_activation(self):
        with patch.object(self.manager, "integrate", side_effect=OSError("interrupted after activation")):
            with self.assertRaisesRegex(OSError, "after activation"):
                self.manager.bootstrap(self.source, ["super-sort"])
        self.assertIn("super-sort", self.manager.state()["apps"])
        self.assertFalse((self.manager.bin / "SuperSort").is_symlink())
        self.manager.reconcile()
        self.assertTrue((self.manager.bin / "SuperSort").is_file())
        self.assertTrue((self.manager.data / "nautilus-python/extensions/lwt_nautilus.py").is_file())

    def test_unpublished_channels_cannot_change_other_apps(self):
        self.manager.bootstrap(self.source, ["super-sort"])
        self.releases({})
        before = self.manager.state()
        for key, channel in (("super-sort", "beta"), ("super-sort", "storage-beta"),
                             ("super-storage", "storage-development"), ("super-storage", "storage-beta")):
            with self.assertRaises(ValueError):
                self.manager.change({key: channel})
        self.assertEqual(self.manager.state(), before)
        self.assertEqual([call.args for call in self.manager.fetch.call_args_list], [("beta",)])

    def test_migration_repoints_owned_links_and_preserves_previous_version(self):
        legacy = self.manager.legacy
        legacy.mkdir(parents=True)
        (legacy / ".lwt-install").write_text(OLD_MARKER)
        actual = os.environ.get("LWT_LEGACY_CHECKOUT")
        if actual:
            shutil.copytree(actual, legacy / "source")
        else:
            self.fixture(self.source, legacy / "source")
            (legacy / "source/VERSION").write_text("1.3.0\n")
        legacy_version = (legacy / "source/VERSION").read_text()
        (legacy / "VERSION").write_text(legacy_version)
        shutil.copytree(legacy / "source/tools", legacy / "tools")
        if actual:
            subprocess.run([sys.executable, str(legacy / "source/support/desktop_entry.py"),
                            "install", str(legacy)], capture_output=True, check=True)
        self.manager.bin.mkdir(parents=True)
        (self.manager.bin / "SuperCopy").symlink_to(legacy / "tools/SuperCopy")
        (self.manager.bin / "SuperCompress").write_text("unrelated")
        provider = self.manager.data / "nautilus-python/extensions/lwt_nautilus.py"
        provider.parent.mkdir(parents=True)
        provider.write_text("# X-LWT-Managed: " + ascii(str(legacy)) + "\n# legacy\n")
        settings = self.home / "config/linux-workshop-toolkit"
        settings.mkdir(parents=True)
        profile = settings / "super-copy.json"
        profile.write_text('{"retained":true}')
        with patch.object(self.manager, "legacy_running", return_value=True):
            self.manager.bootstrap(self.source)
        state = self.manager.state()
        self.assertEqual(set(state["apps"]), {"manager", *DEFAULT_APPS})
        self.assertEqual((self.manager.bin / "SuperCopy").readlink(),
                         self.manager.current / "tools/SuperCopy")
        self.assertIn("Linux-ToolKit", provider.read_text().splitlines()[0])
        self.assertEqual((self.manager.bin / "SuperCompress").read_text(), "unrelated")
        self.assertEqual(profile.read_text(), '{"retained":true}')
        self.assertEqual((legacy / "VERSION").read_text(), legacy_version)
        self.assertTrue(any("Close the old Workshop" in warning for warning in self.manager.warnings))
        with patch.object(self.manager, "legacy_running", return_value=True):
            with self.assertRaisesRegex(ValueError, "Close the older"):
                self.manager.launch("workshop")
        (legacy / "personal-file").write_text("preserved")
        (legacy / "tools/SuperSort").write_text("local customization")
        with patch.object(self.manager, "legacy_running", return_value=False):
            self.manager.reconcile()
        self.assertFalse(legacy.exists())
        self.assertEqual((self.manager.retired / "personal-file").read_text(), "preserved")
        self.assertFalse((self.manager.retired / "tools/SuperCopy").exists())
        self.assertEqual((self.manager.retired / "tools/SuperSort").read_text(), "local customization")
        self.manager.restore(["workshop"], rollback=True)
        result = subprocess.check_output([str(self.manager.bin / "Tools"), "--version"], text=True)
        self.assertEqual(result.strip(), legacy_version.strip())
        self.assertEqual(self.manager.state()["apps"]["super-sort"]["version"], "1.5.3-alpha")

    def test_unsafe_payload_and_unmanaged_root_are_refused(self):
        self.manager.root.mkdir(parents=True)
        extra = self.manager.root / "unrelated"
        extra.write_text("preserve")
        with self.assertRaisesRegex(ValueError, "not managed"):
            self.manager.bootstrap(self.source, [])
        self.assertEqual(extra.read_text(), "preserve")
        extra.unlink()
        (self.source / "tools/SuperCopy").unlink()
        (self.source / "tools/SuperCopy").symlink_to(ROOT / "tools/SuperCopy")
        with self.assertRaisesRegex(ValueError, "Unsafe application file"):
            self.manager.bootstrap(self.source, ["super-copy"])
        self.assertFalse(self.manager.current.exists())

    def test_modified_cache_cannot_be_used_for_repair(self):
        self.manager.bootstrap(self.source, ["super-copy"])
        record = self.manager.state()["apps"]["super-copy"]
        cache = self.manager.revision("super-copy", record) / "package"
        (cache / "tools/SuperCopy").write_text("changed")
        before = self.manager.current.readlink()
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.manager.restore(["super-copy"])
        self.assertEqual(self.manager.current.readlink(), before)

    @unittest.skipUnless(os.environ.get("LWT_STORAGE_CHECKOUT"), "requires the published Storage checkout")
    def test_general_manager_installs_published_storage_independently(self):
        import manager_cli

        self.manager.bootstrap(self.source, ["super-copy"])
        original = self.manager.state()
        active = self.manager.current.readlink()
        published = Path(os.environ["LWT_STORAGE_CHECKOUT"])
        storage = self.manager.storage_scope()

        @contextmanager
        def fetch(channel, *, timeout):
            self.assertEqual(channel, "storage-development")
            yield published, "a" * 40

        storage.fetch = fetch
        with patch.object(manager_cli, "Manager", return_value=self.manager), \
             patch.object(self.manager, "storage_scope", return_value=storage), \
             patch("builtins.input", return_value=""):
            self.assertEqual(manager_cli.run(["install", "super-storage"]), 0)
            self.assertEqual(storage.state()["apps"], {})
        with patch.object(manager_cli, "Manager", return_value=self.manager), \
             patch.object(self.manager, "storage_scope", return_value=storage), \
             patch("builtins.input", return_value="UPDATE"):
            self.assertEqual(manager_cli.run(["install", "super-storage"]), 0)

        self.assertEqual(self.manager.state(), original)
        self.assertEqual(self.manager.current.readlink(), active)
        installed = storage.state()["apps"]
        self.assertEqual(set(installed), {"storage-manager", "super-storage"})
        self.assertEqual(installed["super-storage"]["channel"], "storage-development")
        self.assertEqual(installed["super-storage"]["version"], "0.1.0-alpha")
        result = subprocess.check_output([str(storage.bin / "ToolkitStorageManager"), "list"], text=True)
        self.assertIn("0.1.0-alpha", result)

    def test_every_application_includes_its_runtime_imports_and_launchers(self):
        for key, app in APPLICATIONS.items():
            if not app.available or app.stream != "general":
                continue
            with self.subTest(key=key):
                files = package_files(key, self.source, ROOT)
                self.assertIn(f"tools/{app.entry}", files)
                for _, (base, path) in files.items():
                    self.assertTrue((base / path).is_file(), path)


class DesktopMenuRefreshTests(unittest.TestCase):
    def test_gio_notices_the_completed_shortcut(self):
        import select
        if subprocess.run(["/usr/bin/python3", "-c", "from gi.repository import Gio"],
                          capture_output=True).returncode:
            self.skipTest("requires the system GIO Python bindings")
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "HOME": directory, "XDG_DATA_HOME": directory + "/data",
            "XDG_CONFIG_HOME": directory + "/config", "XDG_STATE_HOME": directory + "/state",
        }):
            manager = Manager(provision=Mock(), prepare=Mock())
            manager.bootstrap(ROOT, ["workshop"])
            desktop = manager.data / "applications/io.github.samvgamer.WorkshopToolkit.desktop"
            desktop.write_text(desktop.read_text().replace(" --gui\n", "\n"))
            monitor = """
from gi.repository import Gio, GLib

def command():
    entry = Gio.DesktopAppInfo.new("io.github.samvgamer.WorkshopToolkit.desktop")
    return entry.get_commandline()

loop = GLib.MainLoop()
watch = Gio.AppInfoMonitor.get()

def changed(_watch):
    print(command(), flush=True)
    loop.quit()

assert not command().endswith(" --gui")
watch.connect("changed", changed)
GLib.timeout_add_seconds(8, lambda: (loop.quit(), False)[1])
print("ready", flush=True)
loop.run()
"""
            with subprocess.Popen(["/usr/bin/python3", "-c", monitor],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                try:
                    self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                    self.assertEqual(process.stdout.readline().strip(), "ready")
                    manager.reconcile(refresh_desktop=True)
                    command, errors = process.communicate(timeout=10)
                    self.assertEqual(process.returncode, 0, errors)
                    self.assertEqual(command.strip(), manager.desktop_exec("workshop"))
                finally:
                    if process.poll() is None:
                        process.kill()


@unittest.skipUnless(os.environ.get("LWT_INSTALLED_GUI") == "1", "requires X11 and xdotool")
class InstalledWorkshopGtkTests(unittest.TestCase):
    def test_modular_desktop_entry_opens_workshop_window(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "HOME": directory, "XDG_DATA_HOME": directory + "/data",
            "XDG_CONFIG_HOME": directory + "/config", "XDG_STATE_HOME": directory + "/state",
        }):
            manager = Manager(provision=Mock(), prepare=Mock())
            manager.bootstrap(ROOT, ["workshop"])
            desktop = manager.data / "applications/io.github.samvgamer.WorkshopToolkit.desktop"
            command = next(line[5:] for line in desktop.read_text().splitlines() if line.startswith("Exec="))
            environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            with tempfile.TemporaryFile() as output:
                with subprocess.Popen(shlex.split(command), stdin=subprocess.DEVNULL, stdout=output,
                                      stderr=output, cwd=directory, env=environment) as process:
                    try:
                        until = time.monotonic() + 12
                        while time.monotonic() < until and process.poll() is None:
                            result = subprocess.run(["xdotool", "search", "--onlyvisible", "--name",
                                                     "^Linux Workshop Toolkit$"], capture_output=True)
                            if result.returncode == 0:
                                return
                            time.sleep(.15)
                        output.seek(0)
                        self.fail(f"Installed Workshop did not appear (exit {process.poll()}): "
                                  + output.read().decode(errors="replace"))
                    finally:
                        if process.poll() is None:
                            process.terminate()
                            process.wait(timeout=5)


@unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION") == "1", "requires a GTK display")
class ManagerGtkTests(unittest.TestCase):
    def test_manager_exposes_review_controls_and_unpublished_storage(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib, Gtk
        from manager_ui import window_for

        manager = Mock()
        manager.warnings = []
        manager.manager_key = "manager"
        manager.stream = "general"
        manager.applications = {key: app for key, app in APPLICATIONS.items() if app.stream == "general"}
        manager.storage_scope.return_value.state.return_value = {"apps": {}}
        manager.startup_update_check.return_value = {"manager": "1.5.4-alpha"}
        manager.state.return_value = {"apps": {"manager": {"version": "1.5.3-alpha", "channel": "development"}}, "history": {}, "default": "development"}
        application = Gtk.Application()
        application.register(None)
        window = window_for(application, Gtk, Gdk, GLib, manager, check_on_open=True)
        window.present()
        def inspect(widget):
            yield widget
            child = widget.get_first_child()
            while child is not None:
                yield from inspect(child)
                child = child.get_next_sibling()
        loop = GLib.MainContext.default()
        deadline = time.monotonic() + 4
        while not any(isinstance(widget, Gtk.Label) and "1.5.4-alpha available" in widget.get_text()
                      for widget in inspect(window)):
            self.assertLess(time.monotonic(), deadline, "Startup check result was not displayed")
            while loop.pending():
                loop.iteration(False)
            time.sleep(.01)
        manager.startup_update_check.assert_called_once_with()
        labels = [widget.get_label() for widget in inspect(window) if isinstance(widget, (Gtk.Label, Gtk.Button))]
        self.assertIn("Update All", labels)
        self.assertIn("Refresh app menu", labels)
        self.assertIn("Super Storage", labels)
        self.assertIn("Storage Development", labels)
        buttons = [widget.get_label() for widget in inspect(window) if isinstance(widget, Gtk.Button)]
        self.assertEqual(buttons.count("Install"), 7)
        window.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)

