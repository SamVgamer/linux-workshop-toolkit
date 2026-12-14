"""Exercise Super Recovery preflight without starting a recovery job."""

from contextlib import contextmanager
import hashlib
import json
import os
import shutil
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import desktop_entry
import desktop_settings
import sort_rules
import super_recovery as recovery
import super_recovery_imaging as imaging_support
from super_recovery_imaging import Imaging
from super_recovery_mount import Attachment, BLOCK, FILESYSTEM, LOOP, PARTITION
from super_recovery_ui import export_progress


class RecoveryOutputTests(unittest.TestCase):
    def test_creates_private_job_folders_in_the_reviewed_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "Recovery output"
            destination.mkdir()
            output, free = recovery.RecoveryOutput.inspect(destination)
            self.assertGreaterEqual(free, recovery.RESERVE)
            first = output.create_job()
            second = output.create_job()
            self.assertNotEqual(first, second)
            self.assertEqual(list(destination.iterdir()), [destination / "Recovery jobs"])
            for job in (first, second):
                self.assertEqual(job.parent, destination / "Recovery jobs")
                self.assertEqual(stat.S_IMODE(job.stat().st_mode), 0o700)

    def test_existing_jobs_are_preserved_and_group_symlinks_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            destination = root / "Recovery"
            destination.mkdir()
            previous = destination / "Recovered-old"
            previous.mkdir()
            unrelated = root / "unrelated"
            unrelated.mkdir()
            (destination / "Recovery jobs").symlink_to(unrelated, target_is_directory=True)
            output, _ = recovery.RecoveryOutput.inspect(destination)
            with self.assertRaises(OSError):
                output.create_job()
            self.assertTrue(previous.is_dir())
            self.assertEqual(list(unrelated.iterdir()), [])

    def test_replacement_after_review_leaves_both_directories_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "output"
            destination.mkdir()
            output, _ = recovery.RecoveryOutput.inspect(destination)
            moved = destination.rename(Path(tmp) / "original")
            destination.mkdir()

            with self.assertRaisesRegex(ValueError, "output directory changed"):
                output.create_job()
            self.assertEqual(list(destination.iterdir()), [])
            self.assertEqual(list(moved.iterdir()), [])

    def test_free_space_is_rechecked_after_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            output, _ = recovery.RecoveryOutput.inspect(tmp)

            with patch.object(recovery, "available", return_value=recovery.RESERVE - 1):
                with self.assertRaisesRegex(ValueError, "Insufficient output space"):
                    output.create_job()
            self.assertEqual(os.listdir(tmp), [])


class JobTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.image = self.root / "Image with spaces.dd"
        self.image.write_bytes(b"\0" * 4096)
        self.dest = self.root / "output"
        self.dest.mkdir()
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config"),
                                      "XDG_DATA_HOME": str(self.root / "data")})
        env.start()
        self.addCleanup(env.stop)

    def test_scoped_profiles_and_desktop_registration(self):
        profile = recovery.Profile(method="deep", workers=6)
        name = recovery.save_profile(" My recovery ", profile)
        self.assertEqual(recovery.profiles(), {name: profile})
        path = desktop_entry.install(self.root, app_id=desktop_entry.RECOVERY_ID)
        self.assertIn("TryExec=" + str(self.root / "source/tools/SuperRecovery"), path.read_text())
        self.assertTrue(desktop_entry.remove(self.root, app_id=desktop_entry.RECOVERY_ID))
        self.assertFalse(path.exists())

    def test_existing_image_and_complete_map_are_revalidated(self):
        mapfile = self.root / "source.map"
        mapfile.write_text("0x0000 + 1\n0x0000 0x1000 -\n")
        with self.assertRaisesRegex(ValueError, "complete rescue"):
            recovery.review(self.image, self.dest, mapfile, recovery.Profile())
        mapfile.write_text("0x0000 + 1\n0x0000 0x1000 +\n")
        plan = recovery.review(self.image, self.dest, mapfile, recovery.Profile())
        self.image.write_bytes(b"a" * 4096)
        job = recovery.Job(plan, None)
        job.run()
        self.assertEqual(job.stage, "Incomplete")
        self.assertIn("image changed", job.message)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_cleanup_warning_preserves_export_and_source_validation(self):
        tree = self.root / "mounted"
        tree.mkdir()
        payload = b"Verified recovery output"
        (tree / "file.txt").write_bytes(payload)
        warning = "Super Recovery could not detach the temporary disk image."

        class Mounted:
            cleanup_warning = None

            def __enter__(self):
                return self

            def volumes(self, _checkpoint):
                return ("volume",)

            def open(self, _volume):
                return tree

            def verify(self, _volume, _source):
                pass

            def __exit__(self, *_exception):
                self.cleanup_warning = warning

        plan = recovery.review(self.image, self.dest, None, recovery.Profile())
        job = recovery.Job(plan, lambda _path, _fd: Mounted())
        job.run()
        self.assertEqual(job.stage, "Completed with warnings")
        self.assertIn(warning, job.message)
        self.assertEqual(job.result["verified"], len(payload))
        copied = list((job.folder / "Recovered files").rglob("file.txt"))
        self.assertEqual([path.read_bytes() for path in copied], [payload])
        record = json.loads((job.folder / "job.json").read_text())
        self.assertEqual(record["stage"], job.stage)
        self.assertIn(warning, (job.folder / "recovery.log").read_text())

        with patch.object(Mounted, "verify", side_effect=ValueError("Read-only mount changed")):
            invalid = recovery.Job(plan, lambda _path, _fd: Mounted())
            invalid.run()
        self.assertEqual(invalid.stage, "Incomplete")
        self.assertIn("Read-only mount changed", invalid.message)
        self.assertIn(warning, invalid.message)

        original_exit = Mounted.__exit__

        def change_image(*exception):
            self.image.write_bytes(b"Changed source")
            original_exit(*exception)

        with patch.object(Mounted, "__exit__", autospec=True, side_effect=change_image):
            changed = recovery.Job(plan, lambda _path, _fd: Mounted())
            changed.run()
        self.assertEqual(changed.stage, "Incomplete")
        self.assertIn("source image changed during recovery", changed.message)
        self.assertIn(warning, changed.message)

    def test_standard_job_exports_and_verifies_a_mounted_fixture(self):
        tree = self.root / "mounted"
        tree.mkdir()
        (tree / "file.txt").write_bytes(b"Fixture")
        for index in range(50):
            (tree / f"sample-{index}.txt").write_bytes(b"x" * 4096)
        skipped = tree / "lost+found"
        skipped.mkdir()
        steps = []

        class Mounted:
            def volumes(self, _checkpoint):
                return ("volume",)

            def open(self, volume):
                steps.append(volume)
                return tree

            def verify(self, volume, path):
                steps.append((volume, path))

        @contextmanager
        def attach(path, fd):
            self.assertEqual(path, self.image)
            with self.assertRaises(OSError):
                os.write(fd, b"write attempt")
            yield Mounted()
            steps.append("released")

        plan = recovery.review(self.image, self.dest, None, recovery.Profile(workers=32))
        job = recovery.Job(plan, attach)
        can_access = os.access
        with patch.object(recovery.os, "access", side_effect=lambda path, mode: path != skipped and can_access(path, mode)):
            job.thread.start()
            if not job.finished.wait(15):
                job.stop()
                job.thread.join(5)
                self.fail("The verified export did not finish.")
            job.thread.join(5)
        self.assertEqual(job.stage, "Completed with warnings", job.message)
        self.assertEqual((job.folder / "Recovered files/file.txt").read_bytes(), b"Fixture")
        self.assertEqual(job.result["excluded"], 1)
        self.assertEqual(job.result["verified"], 50 * 4096 + 7)
        self.assertEqual(job.result["done"], 51)
        self.assertIn("Releasing the read-only image", (job.folder / "recovery.log").read_text())
        self.assertIn("Verified export", job.backend_logs())
        self.assertEqual(steps, ["volume", ("volume", tree), "released"])
        self.assertEqual(json.loads((job.folder / "job.json").read_text())["stage"], "Completed with warnings")

    def test_cancelled_partition_prompt_releases_attachment(self):
        class Mounted:
            def volumes(self, _checkpoint):
                return ("one", "two")

        released = []

        @contextmanager
        def attach(_path, _fd):
            try:
                yield Mounted()
            finally:
                released.append(True)

        plan = recovery.review(self.image, self.dest, None, recovery.Profile())
        job = recovery.Job(plan, attach)
        job.thread.start()
        until = time.monotonic() + 4
        try:
            while job.stage != "Choose a filesystem" and time.monotonic() < until:
                time.sleep(.01)
            self.assertEqual(job.stage, "Choose a filesystem")
        finally:
            job.stop()
            job.thread.join(5)
        self.assertEqual(released, [True])
        self.assertEqual(job.stage, "Cancelled", job.message)

    @unittest.skipUnless(os.environ.get("LWT_RECOVER_INTEGRATION") == "1", "requires PhotoRec")
    def test_deep_job_carves_sorts_and_keeps_the_original_bytes(self):
        import struct
        import zlib

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        rows = b"".join(b"\0" + bytes((x * 13 + y * 7) % 256 for x in range(512)) for y in range(256))
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 512, 256, 8, 0, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(rows, 0)) + chunk(b"IEND", b""))
        self.image.write_bytes(b"\0" * 1048576 + png + b"\0" * 1048576)
        original = hashlib.sha256(self.image.read_bytes()).digest()
        profile = recovery.Profile(method="deep", organization="sort", sort_profile=sort_rules.DEFAULT.name, workers=32)
        plan = recovery.review(self.image, self.dest, None, profile)
        job = recovery.Job(plan, None)
        job.thread.start()
        if not job.finished.wait(45):
            job.stop()
            job.thread.join(10)
            self.fail("Super Recovery did not finish the scripted scan.")
        self.assertTrue(job.stage.startswith("Completed"), job.message)
        self.assertEqual(hashlib.sha256(self.image.read_bytes()).digest(), original)
        raw = list(job.folder.glob("Recovered-*/recup_dir.*/*.png"))
        exported = list((job.folder / "Recovered files").rglob("*.png"))
        self.assertTrue(any(item.read_bytes() == png for item in raw))
        self.assertTrue(any(item.read_bytes() == png for item in exported))
        self.assertGreaterEqual(job.result["verified"], len(png))
        self.assertIn("PhotoRec log", job.backend_logs())
        self.assertIn("PhotoRec console", job.backend_logs())
        self.assertIn("Carving with PhotoRec", (job.folder / "recovery.log").read_text())


class ImagingTests(unittest.TestCase):
    def test_progress_uses_the_latest_complete_ddrescue_sample(self):
        lines = (
            "rescued: 871 MB, bad areas: 0, run time: 2s\n"
            "pct rescued: 21.10%, read errors: 0\n"
            "rescued:   1877 MB,   bad areas:    0, run time: 3s\n"
            "pct rescued:   45,50%, read errors: 0\n"
            "rescued: 1900 MB, bad areas: 0, run time: 4s\n"
            "pct rescued: 46."
        )
        self.assertEqual(imaging_support.imaging_progress(lines),
                         ("rescued: 1877 MB, bad areas: 0, run time: 3s", 45.5))
        self.assertEqual(imaging_support.imaging_progress("pct rescued: 0.00%"), ("", 0))
        self.assertEqual(imaging_support.imaging_progress("rescued: 3 MB\npct rescued: 101%"),
                         ("rescued: 3 MB", None))
        self.assertEqual(imaging_support.imaging_progress("Select the source drive."), ("", None))

    @unittest.skipUnless(os.environ.get("LWT_DDRESCUE_INTEGRATION") == "1", "requires GNU ddrescue")
    def test_native_ddrescue_regular_file_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.raw"
            image = root / "output.img"
            mapfile = root / "output.map"
            source.write_bytes(b"Disposable imaging fixture." * 32768)
            run = subprocess.run(["ddrescue", str(source), str(image), str(mapfile)],
                                 env=dict(os.environ, LC_ALL="C"), capture_output=True, check=True, timeout=15)
            with (root / "rescue.log").open("wb") as log:
                log.write(f"Image: {image}\nMapfile: {mapfile}\n".encode())
                log.write(run.stdout)
                log.write(b"\nMapfile reports all blocks rescued.\n")
            reader = Imaging.__new__(Imaging)
            reader.interrupted = False
            reader.log = root / "rescue.log"
            counters, percent = imaging_support.imaging_progress(reader.tail())
            self.assertIn("bad areas:", counters)
            self.assertEqual(percent, 100)
            self.assertEqual(image.read_bytes(), source.read_bytes())
            with patch.object(reader, "poll", return_value=0):
                self.assertEqual(reader.completed_files(), (image, mapfile))

    def test_prefills_only_the_completed_matching_pair_from_this_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "Disk with spaces.img"
            mapfile = image.with_suffix(".map")
            image.write_bytes(b"\0" * 4096)
            mapfile.write_text("0x0000 + 1\n0x0000 0x1000 +\n")
            reader = Imaging.__new__(Imaging)
            reader.log = root / "rescue.log"
            reader.interrupted = False
            reader.log.write_text(f"Image: {image}\nMapfile: {mapfile}\n"
                                  + "Progress line\n" * 6000 + "Mapfile reports all blocks rescued.\n")

            with patch.object(reader, "poll", return_value=0):
                self.assertNotIn(str(image), reader.tail())
                self.assertEqual(reader.completed_files(), (image, mapfile))
                reader.interrupted = True
                self.assertIsNone(reader.completed_files())
                reader.interrupted = False
                mapfile.write_text("0x0000 + 1\n0x0000 0x1000 -\n")
                self.assertIsNone(reader.completed_files())
            with patch.object(reader, "poll", return_value=1):
                self.assertIsNone(reader.completed_files())

    def test_rescue_has_no_terminal_and_keeps_private_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "tools"
            tools.mkdir()
            helper = root / "assets/gui-bin/askpass"
            helper.parent.mkdir(parents=True)
            helper.write_text("#!/bin/sh\nprintf '%s\\n' fixture-response\n")
            helper.chmod(0o700)
            sudo = root / "fake-sudo"
            sudo.write_text("""#!/usr/bin/python3
import os, subprocess, sys
assert sys.argv[1:] == ["-A", "--", "/bin/bash", "-c", "fixture"]
assert subprocess.check_output([os.environ["SUDO_ASKPASS"]]).strip() == b"fixture-response"
print("graphical authorization requested")
""")
            sudo.chmod(0o700)
            zenity = root / "fake-zenity"
            zenity.write_text("""#!/usr/bin/python3
import os, sys
assert sys.argv[1:] == ["--file-selection", "--directory", "--title=Choose folder for disk image and mapfile",
                        f"--filename={os.environ['HOME']}/Recovery/"]
print("image destination chooser opened")
""")
            zenity.chmod(0o700)
            worker = tools / "Rescue"
            worker.write_text(r"""#!/usr/bin/python3
import os
import sys, subprocess
assert os.getsid(0) == os.getpid() and not sys.stdin.isatty()
assert sys.stdin.read() == ""
assert os.environ["SUDO_ASKPASS"].endswith("/assets/gui-bin/askpass")
assert "LWT_UI_SOCKET" not in os.environ
subprocess.run(["sudo", "--", "/bin/bash", "-c", "fixture"], check=True)
subprocess.run(["zenity", "--file-selection", "--directory", "--title=Destination",
                "--filename=/original/"], check=True)
print("\x1b[2Jrescued: 321 kB", end="\r")
print("Mapfile reports all blocks rescued.")
""")
            worker.chmod(0o700)
            with patch.dict(os.environ, {"DISPLAY": "fixture", "LWT_UI_SOCKET": "unrelated", "HOME": tmp}), \
                    patch.multiple(imaging_support, SYSTEM_SUDO=str(sudo), SYSTEM_ZENITY=str(zenity)):
                imaging = Imaging(root, root / "logs")
                shim_dir = Path(imaging.shims.name)
                self.assertEqual(imaging.child.wait(5), 0, imaging.tail())
                self.assertEqual(imaging.poll(), 0)
            self.assertFalse(shim_dir.exists())
            self.assertTrue((root / "Recovery").is_dir())
            self.assertIn("graphical authorization requested", imaging.tail())
            self.assertIn("image destination chooser opened", imaging.tail())
            self.assertNotIn("fixture-response", imaging.tail())
            self.assertIn("rescued: 321 kB", imaging.tail())
            self.assertNotIn("\x1b", imaging.tail())
            self.assertEqual(stat.S_IMODE(imaging.log.stat().st_mode), 0o600)

    def test_cancel_signals_and_waits_for_rescue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worker = root / "tools/Rescue"
            worker.parent.mkdir()
            helper = root / "assets/gui-bin/askpass"
            helper.parent.mkdir(parents=True)
            helper.touch()
            helper.chmod(0o700)
            worker.write_text("""#!/usr/bin/python3
import signal
import sys
def finish(*_):
    print("cleanup complete", flush=True)
    sys.exit(130)
signal.signal(signal.SIGINT, finish)
print("started", flush=True)
signal.pause()
""")
            worker.chmod(0o700)

            with patch.dict(os.environ, {"DISPLAY": "fixture", "HOME": tmp}):
                imaging = Imaging(root, root / "logs")
                until = time.monotonic() + 5
                try:
                    while "started" not in imaging.tail() and time.monotonic() < until:
                        time.sleep(.02)
                    self.assertIn("started", imaging.tail())
                finally:
                    imaging.cancel()
                    self.assertEqual(imaging.child.wait(5), 130, imaging.tail())
                    self.assertEqual(imaging.poll(), 130)
            self.assertTrue(imaging.interrupted)
            self.assertIn("cleanup complete", imaging.tail())

    @unittest.skipUnless(os.environ.get("LWT_ASKPASS_INTEGRATION") == "1", "requires a disposable sudo-rs user")
    def test_native_sudo_rs_authenticates_without_a_terminal(self):
        self.assertNotEqual(os.geteuid(), 0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worker = root / "tools/Rescue"
            worker.parent.mkdir()
            worker.write_text("#!/bin/sh\nexec sudo -- /usr/bin/id -u\n")
            worker.chmod(0o700)
            helper = root / "assets/gui-bin/askpass"
            helper.parent.mkdir(parents=True)
            # Synthetic account credential exists only in the disposable test container.
            helper.write_text("#!/bin/sh\nprintf 'fixture-password\\n'\n")
            helper.chmod(0o700)
            with patch.dict(os.environ, {"DISPLAY": "fixture", "HOME": tmp}):
                imaging = Imaging(root, root / "logs")
                self.assertEqual(imaging.child.wait(15), 0, imaging.tail())
                self.assertEqual(imaging.poll(), 0)
            self.assertEqual(imaging.tail(), "0")


    @unittest.skipUnless(os.environ.get("LWT_ZENITY_INTEGRATION") == "1", "requires Zenity and an X11 display")
    def test_native_zenity_displays_the_imaging_folder_picker(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            output = path / "Recovery folder"
            output.mkdir()
            imaging_support.prepare_shims(path, output)
            command = [str(path / "zenity"), "--file-selection", "--directory", "--title=Destination",
                       f"--filename={path}/", "--timeout=8"]
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as picker:
                try:
                    until = time.monotonic() + 6
                    visible = False
                    while picker.poll() is None and time.monotonic() < until:
                        windows = subprocess.run(
                            ["xdotool", "search", "--onlyvisible", "--name",
                             "^Choose folder for disk image and mapfile$"],
                            check=False, capture_output=True, text=True, timeout=2)
                        if windows.returncode == 0 and windows.stdout.strip():
                            visible = True
                            break
                        time.sleep(.1)
                    stdout, stderr = picker.communicate(timeout=12)
                    self.assertTrue(visible, stderr)
                    self.assertEqual(picker.returncode, 5, stderr)
                    self.assertEqual(stdout, "")
                finally:
                    if picker.poll() is None:
                        picker.terminate()
                        picker.communicate(timeout=5)


class ExportProgressTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = dict(phase="Verifying destination", done=36, total=100_000_000,
                             processed=90_000_000, verified=5_000_000, verify_inflight=5_000_000,
                             skipped_bytes=0, cancelled=False, rate=0, eta=2)

    def test_verification_contributes_to_the_percentage_and_processing_speed(self):
        fraction, text = export_progress(self.snapshot)
        self.assertEqual(fraction, .5)
        self.assertIn("36 files · 5.00 MB verified", text)
        self.assertIn("50% complete · 50.00 MB/s processing · About 2s left", text)

    def test_scanning_and_initial_estimates_avoid_unreliable_metrics(self):
        fraction, text = export_progress(dict(self.snapshot, phase="Scanning", eta=None))
        self.assertIsNone(fraction)
        self.assertNotIn("%", text)
        fraction, text = export_progress(dict(self.snapshot, eta=None))
        self.assertEqual(fraction, .5)
        self.assertIn("Estimating time left…", text)
        self.assertNotIn("/s", text)
        _, text = export_progress(dict(self.snapshot, processed=16_000_000,
                                       verified=4_000_000, verify_inflight=0, eta=None))
        self.assertIn("10% complete", text)

    def test_completed_and_skipped_work_keeps_progress_at_one_hundred_percent(self):
        fraction, text = export_progress(dict(self.snapshot, processed=100_000_000,
                                               verified=90_000_000, verify_inflight=0,
                                               skipped_bytes=10_000_000, eta=None))
        self.assertEqual(fraction, 1)
        self.assertIn("100% complete", text)
        self.assertNotIn("Estimating", text)


class MountChecksTests(unittest.TestCase):
    def test_cleanup_checks_udisks_after_timeouts_without_reissuing_requests(self):
        class BusTimeout(Exception):
            def matches(self, _domain, code):
                return code == "timed out"

        mount = Attachment.__new__(Attachment)
        mount.image = Path("/fixture/image.dd")
        mount.loop = "/fixture/loop"
        mount.cleanup_warning = None
        mount.GLib = SimpleNamespace(Error=BusTimeout)
        mount.Gio = SimpleNamespace(io_error_quark=lambda: "io",
                                    IOErrorEnum=SimpleNamespace(TIMED_OUT="timed out"))
        part = "/fixture/partition"
        detached = {}
        unmounted = {mount.loop: {LOOP: {"SetupByUID": os.getuid(), "BackingFile": b"/fixture/image.dd"}}}
        mounted = {**unmounted, part: {PARTITION: {"Table": mount.loop},
                                      FILESYSTEM: {"MountPoints": [b"/fixture/mount"]}}}
        timeout = BusTimeout("Timeout was reached")
        mount.call = Mock(side_effect=timeout)
        mount.objects = Mock(side_effect=[mounted, mounted, mounted, unmounted, unmounted, detached])
        with patch("super_recovery_mount.time.sleep"):
            mount.__exit__(None, None, None)
        self.assertIsNone(mount.cleanup_warning)
        self.assertEqual(mount.call.call_args_list, [
            call(part, FILESYSTEM, "Unmount", "(a{sv})", ({},)),
            call(mount.loop, LOOP, "Delete", "(a{sv})", ({},)),
        ])

        mount.call.reset_mock()
        mount.objects = Mock(return_value=mounted)
        with patch("super_recovery_mount.time.monotonic", side_effect=[0, 5]):
            mount.__exit__(None, None, None)
        self.assertIn("could not unmount", mount.cleanup_warning)
        self.assertIn("Timeout was reached", mount.cleanup_warning)
        mount.call.assert_called_once_with(part, FILESYSTEM, "Unmount", "(a{sv})", ({},))

    def test_only_reviewed_readonly_loop_and_its_partitions_are_accepted(self):
        mount = Attachment.__new__(Attachment)
        mount.loop = "/fixture/loop"
        mount.image = Path("/fixture/image.dd")
        part = "/fixture/partition"
        objects = {
            mount.loop: {LOOP: {"SetupByUID": os.getuid(), "BackingFile": b"/fixture/image.dd\0"},
                         BLOCK: {"ReadOnly": True}},
            part: {PARTITION: {"Table": mount.loop}, BLOCK: {"ReadOnly": True}, FILESYSTEM: {}},
        }
        self.assertIs(mount.candidate((part, ""), objects), objects[part])
        objects[part][PARTITION]["Table"] = "/fixture/otherloop"
        with self.assertRaisesRegex(ValueError, "no longer on the read-only image"):
            mount.candidate((part, ""), objects)
        objects[mount.loop][BLOCK]["ReadOnly"] = False
        with self.assertRaisesRegex(ValueError, "not read-only"):
            mount.owned(objects)


@unittest.skipUnless(os.environ.get("LWT_MOUNT_INTEGRATION") == "1", "requires a real UDisks service")
class NativeMountTests(unittest.TestCase):
    setUp = JobTests.setUp

    def test_native_ext4_image_recovers_and_detaches_readonly(self):
        from gi.repository import Gio, GLib

        source = self.root / "contents"
        source.mkdir()
        fixture = b"Recovered from a disposable read-only ext4 image."
        (source / "readme.txt").write_bytes(fixture)
        with self.image.open("wb") as raw:
            raw.truncate(24 * 1024**2)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-d", str(source), str(self.image)], check=True)
        expected = hashlib.sha256(self.image.read_bytes()).digest()
        plan = recovery.review(self.image, self.dest, None, recovery.Profile())
        attachments = []

        def attach(path, fd):
            item = Attachment(Gio, GLib, path, fd)
            attachments.append(item)
            return item

        job = recovery.Job(plan, attach)
        job.run()
        self.assertTrue(job.stage.startswith("Completed"), job.message)
        self.assertEqual(len(attachments), 1)
        self.assertFalse(attachments[0].attached(attachments[0].objects()), "Image still attached")
        self.assertEqual(hashlib.sha256(self.image.read_bytes()).digest(), expected)
        files = list((job.folder / "Recovered files").rglob("readme.txt"))
        self.assertEqual([item.read_bytes() for item in files], [fixture])
        self.assertEqual(job.result["verified"], len(fixture))


    def test_desktop_automounted_partitions_are_reused_and_released(self):
        from gi.repository import Gio, GLib

        source = self.root / "contents"
        source.mkdir()
        fixture = b"Recovered after a concurrent desktop mount."
        (source / "readme.txt").write_bytes(fixture)
        partitions = [self.root / "standard.ext4", self.root / "sibling.exfat"]
        for partition in partitions:
            with partition.open("wb") as raw:
                raw.truncate(24 * 1024**2)
        subprocess.run(["mkfs.ext4", "-q", "-F", "-L", "Recovered data", "-d", str(source),
                        str(partitions[0])], check=True)
        subprocess.run(["mkfs.exfat", "-L", "Sibling", str(partitions[1])], check=True, capture_output=True)
        with self.image.open("wb") as raw:
            raw.truncate(56 * 1024**2)
        subprocess.run(["sfdisk", "--no-reread", "--no-tell-kernel", str(self.image)],
                       input="label: gpt\nstart=2048,size=49152,type=L\nstart=53248,size=49152,type=U\n",
                       text=True, check=True, capture_output=True)
        with self.image.open("r+b") as raw:
            for partition, offset in zip(partitions, (2048, 53248)):
                raw.seek(offset * 512)
                with partition.open("rb") as contents:
                    shutil.copyfileobj(contents, raw)
        original = hashlib.sha256(self.image.read_bytes()).digest()
        plan = recovery.review(self.image, self.dest, None, recovery.Profile())
        attachments = []

        def attach(path, fd):
            item = Attachment(Gio, GLib, path, fd)
            attachments.append(item)
            return item

        job = recovery.Job(plan, attach)
        job.thread.start()
        paths = []
        try:
            until = time.monotonic() + 15
            while job.stage != "Choose a filesystem" and not job.finished.is_set() and time.monotonic() < until:
                time.sleep(.05)
            self.assertEqual(job.stage, "Choose a filesystem", job.message)
            self.assertEqual(len(job.volumes), 2)
            selected = next(i for i, (_, label) in enumerate(job.volumes) if "Recovered data" in label)
            for choice in job.volumes:
                mounted, = attachments[0].call(choice[0], FILESYSTEM, "Mount", "(a{sv})",
                                                 ({"options": GLib.Variant("s", "ro")},))
                paths.append(mounted)
            self.assertTrue(all(os.path.ismount(path) for path in paths))
            job.choose(selected)
            self.assertTrue(job.finished.wait(15), job.message)
        finally:
            if not job.finished.is_set():
                job.stop()
            job.thread.join(10)
        self.assertTrue(job.stage.startswith("Completed"), job.message)
        self.assertFalse(attachments[0].attached(attachments[0].objects()))
        self.assertTrue(all(not os.path.ismount(path) for path in paths))
        self.assertEqual(hashlib.sha256(self.image.read_bytes()).digest(), original)
        self.assertEqual((job.folder / "Recovered files/readme.txt").read_bytes(), fixture)
        self.assertEqual(job.result["verified"], len(fixture))


@unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION") == "1", "requires a GTK display")
class RecoveryGtkTests(unittest.TestCase):
    def test_imaging_and_notification_settings_stay_in_the_app(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk
        import super_recovery_ui as ui

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp, "HOME": tmp}):
            app = Gtk.Application(application_id=f"{ui.APP_ID}.{self._testMethodName}",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
            self.assertTrue(app.register())
            window, controls = ui.create_window(app, Gtk, Gdk, Gio, GLib)
            self.assertEqual(controls["version"].get_text(), (ui.ROOT / "VERSION").read_text().strip())
            self.addCleanup(window.destroy)
            window.present()
            self.assertEqual(controls["settings"].get_icon_name(), "emblem-system-symbolic")
            self.assertEqual(controls["output"].get_text(), str(Path(tmp) / "Recovery"))
            self.assertEqual(controls["image_drive"].get_next_sibling(),
                             controls["image"].get_parent())
            self.assertTrue(controls["notifications"].get_active())
            controls["notifications"].set_active(False)
            self.assertFalse(desktop_settings.preferences("super-recovery")["notifications"])

            class Finished:
                interrupted = False
                log = Path(tmp) / "rescue.log"

                finished = False

                def poll(self):
                    return 0 if self.finished else None

                def completed_files(self):
                    return Path(tmp) / "Example.img", Path(tmp) / "Example.map"

                def tail(self):
                    if self.finished:
                        return "Mapfile reports all blocks rescued."
                    return "rescued: 1877 MB, bad areas: 0\npct rescued: 45.50%, read errors: 0"

            imaging = Finished()
            with patch.object(ui, "Imaging", return_value=imaging) as launch:
                controls["image_drive"].emit("clicked")
                launch.assert_called_once()
                self.assertFalse(controls["review"].is_sensitive())
                loop = GLib.MainContext.default()
                until = time.monotonic() + 5
                while "45.50%" not in controls["status"].get_text() and time.monotonic() < until:
                    while loop.pending():
                        loop.iteration(False)
                    time.sleep(.01)
                self.assertIn("45.50% · rescued: 1877 MB", controls["status"].get_text())
                self.assertAlmostEqual(controls["progress"].get_fraction(), 0.455)
                self.assertIsNone(controls["state"]["log_dialog"])
                imaging.finished = True
                until = time.monotonic() + 5
                while controls["state"]["imaging"] is not None and time.monotonic() < until:
                    while loop.pending():
                        loop.iteration(False)
                    time.sleep(.01)
                self.assertIsNone(controls["state"]["imaging"])
            self.assertTrue(controls["review"].is_sensitive())
            self.assertIn("Imaging completed", controls["status"].get_text())
            self.assertEqual(controls["image"].get_text(), str(Path(tmp) / "Example.img"))
            self.assertEqual(controls["mapfile"].get_text(), str(Path(tmp) / "Example.map"))
            self.assertIsNone(controls["state"]["job"])
            self.assertIsNone(controls["state"]["dialog"])
            self.assertIsNone(controls["state"]["log_dialog"])
            geometry = (window.get_width(), window.get_height())
            controls["view_log"].emit("clicked")
            dialog = controls["state"]["log_dialog"]
            self.assertIsNotNone(dialog)
            buffer = controls["state"]["log_view"].get_buffer()
            self.assertIn("all blocks rescued", buffer.get_text(*buffer.get_bounds(), False))
            dialog.close()
            self.assertIsNone(controls["state"]["log_dialog"])
            self.assertEqual((window.get_width(), window.get_height()), geometry)

    def test_partition_selection_opens_a_modal_and_requires_a_selection(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk
        import super_recovery_ui as ui

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp, "XDG_CONFIG_HOME": tmp}):
            directory = Path(tmp)
            image = directory / "sample.dd"
            image.write_bytes(b"\0" * 4096)
            app = Gtk.Application(application_id=f"{ui.APP_ID}.{self._testMethodName}",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
            self.assertTrue(app.register())
            window, controls = ui.create_window(app, Gtk, Gdk, Gio, GLib)
            self.addCleanup(window.destroy)
            window.present()
            controls["image"].set_text(str(image))

            class FixtureAttachment:
                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    pass

                def volumes(self, _checkpoint):
                    return (("/fixture/one", "Data · exfat · 1 GB"), ("/fixture/two", "Boot · vfat · 32 MB"))

            def wait_for(predicate):
                loop = GLib.MainContext.default()
                until = time.monotonic() + 5
                while not predicate() and time.monotonic() < until:
                    while loop.pending():
                        loop.iteration(False)
                    time.sleep(.01)

            with patch.object(ui, "Attachment", return_value=FixtureAttachment()):
                controls["review"].emit("clicked")
                controls["state"]["dialog"].response(Gtk.ResponseType.ACCEPT)
                job = controls["state"]["job"]
                try:
                    wait_for(lambda: controls["state"]["partition_dialog"] is not None)
                    dialog = controls["state"]["partition_dialog"]
                    self.assertIsNotNone(dialog, controls["status"].get_text())
                    self.assertTrue(dialog.get_modal())
                    self.assertEqual(dialog.get_title(), "Choose a partition to recover")
                    self.assertFalse(dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT).get_sensitive())
                    self.assertFalse(job.selected.is_set())
                    dialog.close()
                    wait_for(lambda: controls["state"]["job"] is None)
                    self.assertEqual(job.stage, "Cancelled")
                    self.assertIsNone(controls["state"]["partition_dialog"])
                finally:
                    job.stop()
                    job.thread.join(5)

    def test_recovery_log_is_available_while_the_worker_is_waiting(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk
        import super_recovery_ui as ui

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp, "XDG_CONFIG_HOME": tmp}):
            directory = Path(tmp)
            image = directory / "sample.dd"
            image.write_bytes(b"\0" * 4096)
            app = Gtk.Application(application_id=f"{ui.APP_ID}.{self._testMethodName}",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
            self.assertTrue(app.register())
            window, controls = ui.create_window(app, Gtk, Gdk, Gio, GLib)
            self.addCleanup(window.destroy)
            window.present()
            controls["image"].set_text(str(image))
            release = threading.Event()

            class FixtureAttachment:
                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    pass

                def volumes(self, _checkpoint):
                    return (("/fixture/one", "Data · exfat · 1 GB"),)

                def open(self, _volume):
                    release.wait(8)
                    raise ValueError("Fixture released")

            def wait_for(predicate):
                loop = GLib.MainContext.default()
                until = time.monotonic() + 5
                while not predicate() and time.monotonic() < until:
                    while loop.pending():
                        loop.iteration(False)
                    time.sleep(.01)

            with patch.object(ui, "Attachment", return_value=FixtureAttachment()):
                controls["review"].emit("clicked")
                controls["state"]["dialog"].response(Gtk.ResponseType.ACCEPT)
                job = controls["state"]["job"]
                try:
                    wait_for(lambda: job.stage == "Mounting the filesystem read-only")
                    self.assertEqual(job.stage, "Mounting the filesystem read-only")
                    self.assertTrue(controls["view_recovery_log"].get_visible())
                    with patch.object(job, "quiet_seconds", return_value=45):
                        wait_for(lambda: "No new progress reported for 45s" in controls["status"].get_text())
                        self.assertIn("No new progress reported for 45s", controls["status"].get_text())
                    controls["view_recovery_log"].emit("clicked")
                    dialog = controls["state"]["log_dialog"]
                    self.assertFalse(dialog.get_modal())
                    buffer = controls["state"]["log_view"].get_buffer()
                    self.assertIn("Mounting the filesystem read-only", buffer.get_text(*buffer.get_bounds(), False))
                    dialog.close()
                    self.assertFalse(job.finished.is_set())
                finally:
                    release.set()
                    job.thread.join(5)
                    wait_for(lambda: controls["state"]["job"] is None)
                self.assertTrue(controls["view_recovery_log"].get_visible())

    def test_launcher_reviews_image_before_starting(self):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk
        import super_recovery_ui as ui

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp}):
            directory = Path(tmp)
            image = directory / "sample.dd"
            image.write_bytes(b"\0" * 4096)
            app = Gtk.Application(application_id=f"{ui.APP_ID}.{self._testMethodName}",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
            self.assertTrue(app.register())
            window, controls = ui.create_window(app, Gtk, Gdk, Gio, GLib)
            self.addCleanup(window.destroy)
            window.present()
            controls["image"].set_text(str(image))
            self.assertFalse((directory / "Recovery").exists())
            controls["review"].emit("clicked")
            dialog = controls["state"]["dialog"]
            self.assertIsNotNone(dialog, controls["status"].get_text())
            self.assertIsNone(controls["state"]["job"])
            dialog.response(Gtk.ResponseType.CANCEL)
            self.assertIsNone(controls["state"]["job"])
            self.assertEqual(set(directory.iterdir()), {image, directory / "Recovery"})
            self.assertEqual(list((directory / "Recovery").iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
