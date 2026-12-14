"""Disposable archive, context menu, lifecycle and GTK regression fixtures."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import unquote, urlsplit
import warnings
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"support"))
import archive_files
import archive_jobs
import desktop_context as context
import desktop_entry
import desktop_integration
import desktop_settings as desktop
import super_archive as archive
from archive_backend import ArchiveError, FORMATS
from super_transfer import Cancelled


def noop(*_args):
    pass


def stored_rar(payload, version):
    # Small synthetic store-only archives. No proprietary compressor needed.
    name = b"sample.txt"
    crc = zlib.crc32(payload)
    if version == 4:
        def header(tag, flags, fields):
            body = struct.pack("<BHH", tag, flags, len(fields) + 7) + fields
            return struct.pack("<H", zlib.crc32(body) & 0xffff) + body

        file_fields = struct.pack("<IIBIIBBHI", len(payload), len(payload), 3, crc,
                                  0, 20, 0x30, len(name), stat.S_IFREG | 0o644) + name
        return (b"Rar!\x1a\x07\x00" + header(0x73, 0, bytes(6)) +
                header(0x74, 0x8000, file_fields) + payload + header(0x7b, 0, b""))

    def header(fields):
        body = bytes([len(fields)]) + fields
        return struct.pack("<I", zlib.crc32(body)) + body

    file_fields = (bytes([2, 2, len(payload), 4, len(payload), 0xA4, 0x83, 0x02]) +
                   struct.pack("<I", crc) + bytes([0, 1, len(name)]) + name)
    return b"Rar!\x1a\x07\x01\x00" + header(b"\x01\x00\x00") + header(file_fields) + payload + header(b"\x05\x00\x00")


class ArchiveFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.src = self.root/"source"
        self.src.mkdir()
        (self.src/"space ü.txt").write_bytes(b"disposable data\n" * 64)
        (self.src/"empty").mkdir()
        self.target = self.root/"target"
        self.target.mkdir()
        self.expanded = self.root/"expanded"
        self.expanded.mkdir()
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root/"config"),
                                              "XDG_DATA_HOME": str(self.root/"desktop"),
                                              "XDG_STATE_HOME": str(self.root/"state")})
        environment.start()
        self.addCleanup(environment.stop)

    def opts(self, **values):
        return archive_jobs.validated(dict(archive_jobs.DEFAULTS, **values))

    def create(self, format_name="zip", name="sample", **values):
        output, size = archive.create([self.src], self.target, name,
                                      self.opts(format=format_name, **values), noop, noop)
        return self.target/output if output else None, size

@unittest.skipUnless(os.environ.get("LWT_GVFS_INTEGRATION") == "1", "requires the GVfs archive backend")
class ArchiveFilesMountTests(ArchiveFixture):
    def test_mount_reads_zip_member_through_readonly_gvfs(self):
        from gi.repository import Gio, GLib

        fixture = self.root / "Archive space % # ü.zip"
        with zipfile.ZipFile(fixture, "w") as writer:
            writer.writestr("folder/item.txt", b"Read directly from the archive.")
        before = fixture.read_bytes()
        loop = GLib.MainLoop()
        outcomes = []

        def complete(uri, error):
            outcomes.append((uri, error))
            loop.quit()

        archive_files.mount_archive(Gio, GLib, fixture, archive_jobs.archive_fingerprint(fixture),
                                    Gio.Cancellable(), complete)
        if not outcomes:
            loop.run()
        uri, error = outcomes[0]
        self.assertIsNone(error)
        location = Gio.File.new_for_uri(uri)
        details = location.query_filesystem_info("filesystem::readonly", None)
        self.assertTrue(details.get_attribute_boolean("filesystem::readonly"))
        found, contents, _etag = location.resolve_relative_path("folder/item.txt").load_contents(None)
        self.assertTrue(found)
        self.assertEqual(contents, b"Read directly from the archive.")
        self.assertEqual(fixture.read_bytes(), before)
        self.assertFalse((self.root / "folder").exists())


class ArchiveTests(ArchiveFixture):
    def test_archive_uri_preserves_special_characters(self):
        fixture = self.root / "Archive space % # ü.zip"
        location = urlsplit(archive_files.archive_uri(fixture))
        self.assertEqual(location.scheme, "archive")
        self.assertEqual(location.path, "/")
        self.assertEqual(unquote(unquote(location.netloc)), fixture.as_uri())


    def test_all_formats_verify_and_extract(self):
        for format_name in FORMATS:
            with self.subTest(format=format_name):
                output, size = self.create(format_name, name=format_name, threads=2)
                self.assertEqual(size, output.stat().st_size)
                members = archive.inspect_archive(output, None, noop, noop, verify=True)
                self.assertEqual(len(members), 3)
                extracted = archive.extract(output, self.expanded, None, None, "keep_all", noop, noop)
                result = self.expanded/extracted/self.src.name
                self.assertTrue((result/"empty").is_dir())
                self.assertEqual((result/"space ü.txt").read_bytes(), (self.src/"space ü.txt").read_bytes())
                self.assertTrue(output.exists())

    def test_preview_reads_text_without_writing_files(self):
        fixture=self.root/"read.zip"
        with zipfile.ZipFile(fixture,"w") as writer:
            writer.writestr("notes/readme.txt","Archive notes ü\n")
            writer.writestr("binary",b"text\0binary")
            writer.writestr("large.txt",b"x"*(archive.MAX_PREVIEW_BYTES+1))
        before=fixture.read_bytes()
        self.assertEqual(archive.preview_text(fixture,("notes","readme.txt"),None,noop,noop),
                         "Archive notes ü\n")
        with self.assertRaisesRegex(ArchiveError,"plain text"):
            archive.preview_text(fixture,("binary",),None,noop,noop)
        with self.assertRaisesRegex(ArchiveError,"256 KiB"):
            archive.preview_text(fixture,("large.txt",),None,noop,noop)
        with self.assertRaisesRegex(ArchiveError,"no longer exist"):
            archive.preview_text(fixture,("missing",),None,noop,noop)
        self.assertEqual(fixture.read_bytes(),before)
        self.assertFalse((self.root/"notes").exists())

    def test_browse_selectively_extracts_without_overwriting(self):
        output, _ = self.create()
        collision = self.expanded/"sample"
        collision.mkdir()
        (collision/"existing").write_bytes(b"existing")
        selected = {(self.src.name, "space ü.txt")}
        result = archive.extract(output, self.expanded, None, selected, "keep_all", noop, noop)
        self.assertEqual(result, "sample (1)")
        self.assertTrue((self.expanded/result/self.src.name/"space ü.txt").exists())
        self.assertFalse((self.expanded/result/self.src.name/"empty").exists())
        self.assertEqual((collision/"existing").read_bytes(), b"existing")
        self.assertIsNone(archive.extract(output, self.expanded, None, None, "skip", noop, noop))
        self.assertTrue(output.exists())

    def test_create_conflicts_and_source_tree_validation(self):
        first, _ = self.create("tar.lz4")
        repeated, _ = self.create("tar.lz4")
        self.assertEqual(repeated.name, "sample (1).tar.lz4")
        self.assertIsNone(self.create("tar.lz4", conflict="skip")[0])
        (self.src/"link").symlink_to(first)
        with self.assertRaisesRegex(ArchiveError, "link or special"):
            self.create()
        with self.assertRaisesRegex(ValueError, "overlap"):
            archive.create([self.src], self.src/"empty", "nested", self.opts(), noop, noop)
        (self.src/"link").unlink()
        result, _ = archive.create([self.src], self.root, "next to source", self.opts(), noop, noop)
        self.assertEqual(result, "next to source.zip")

    def test_rejects_traversal_and_collisions_before_publication(self):
        for names in (("../outside",), ("/absolute",), ("a\\b",), ("C:/absolute",),
                      ("child", "child/file"), ("repeat", "repeat")):
            with self.subTest(names=names):
                fixture = self.root/"unsafe.zip"
                with warnings.catch_warnings(), zipfile.ZipFile(fixture, "w") as zipped:
                    warnings.simplefilter("ignore")
                    for name in names:
                        zipped.writestr(name, b"test")
                with self.assertRaises(ArchiveError):
                    archive.extract(fixture, self.expanded, None, None, "keep_all", noop, noop)
                self.assertEqual(list(self.expanded.iterdir()), [])

    def test_accepts_tar_current_directory_prefix(self):
        fixture = self.root/"ordinary.tar"
        with tarfile.open(fixture, "w") as tar:
            tar.add(self.src, arcname=".")
        output = archive.extract(fixture, self.expanded, None, None, "keep_all", noop, noop)
        self.assertEqual((self.expanded/output/"space ü.txt").read_bytes(),
                         (self.src/"space ü.txt").read_bytes())

    def test_selective_worker_rejects_archive_changed_since_browsing(self):
        fixture, _ = self.create()
        options = self.opts()
        job = dict(paths=[str(fixture)], operation="browse", options=options)
        result = archive_jobs.run_job(job, noop, noop, noop)
        self.create(name="changed")
        (self.target/"changed.zip").replace(fixture)
        job.update(operation="extract", destination=context.snapshot(self.expanded, True),
                   selected=[[self.src.name, "space ü.txt"]], fingerprint=result["fingerprint"])
        with self.assertRaisesRegex(ArchiveError, "changed after browsing"):
            archive_jobs.run_job(job, noop, noop, noop)
        self.assertEqual(list(self.expanded.iterdir()), [])

    def test_abrupt_worker_cleanup_only_removes_its_stage(self):
        destination = context.snapshot(self.expanded, True)
        stage = self.expanded/".lwt-extract-fixture"
        stage.mkdir()
        relative = stage.name
        ident = context.snapshot(stage)[1:]
        (stage/"partial").touch()
        foreign = self.expanded/"keep"
        foreign.touch()
        archive_jobs.cleanup_stage(destination, (relative, [0, 0]))
        self.assertTrue(stage.exists())
        archive_jobs.cleanup_stage(destination, (relative, ident))
        self.assertFalse(stage.exists())
        self.assertTrue(foreign.exists())

    def test_rejects_symlinks_hardlinks_and_special_files(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE):
            with self.subTest(kind=kind):
                fixture = self.root/"unsafe.tar"
                with tarfile.open(fixture, "w") as tar:
                    item = tarfile.TarInfo("unsafe")
                    item.type = kind
                    item.linkname = "outside"
                    tar.addfile(item)
                with self.assertRaisesRegex(ArchiveError, "link or special"):
                    archive.extract(fixture, self.expanded, None, None, "keep_all", noop, noop)
        fixture = self.root/"unsafe.zip"
        with zipfile.ZipFile(fixture, "w") as zipped:
            item = zipfile.ZipInfo("unsafe")
            item.create_system = 3
            item.external_attr = (stat.S_IFLNK | 0o777) << 16
            zipped.writestr(item, b"outside")
        with self.assertRaisesRegex(ArchiveError, "link or special"):
            archive.extract(fixture, self.expanded, None, None, "keep_all", noop, noop)
        self.assertEqual(list(self.expanded.iterdir()), [])

    def test_cancellation_cleans_staging_after_writing_bytes(self):
        fixture, _ = self.create()
        def stop(_done, _total):
            raise Cancelled()
        with self.assertRaises(Cancelled):
            archive.extract(fixture, self.expanded, None, None, "keep_all", noop, stop)
        self.assertEqual(list(self.expanded.iterdir()), [])
        with self.assertRaises(Cancelled):
            archive.create([self.src], self.expanded, "cancel", self.opts(), noop, stop)
        self.assertEqual(list(self.expanded.iterdir()), [])
        self.assertTrue(fixture.is_file())

    def test_changed_archive_and_destination_are_rejected(self):
        fixture, _ = self.create()
        def replace_archive(_done, _total):
            fixture.rename(self.root/"old.zip")
            fixture.write_bytes(b"replacement")
        with self.assertRaisesRegex(ArchiveError, "Archive changed"):
            archive.extract(fixture, self.expanded, None, None, "keep_all", noop, replace_archive)
        self.assertEqual(list(self.expanded.iterdir()), [])
        fixture, _ = self.create()
        def replace_destination(_done, _total):
            self.expanded.rename(self.root/"old-destination")
            self.expanded.mkdir()
        with self.assertRaisesRegex(ValueError, "changed"):
            archive.extract(fixture, self.expanded, None, None, "keep_all", noop, replace_destination)
        self.assertEqual(list(self.expanded.iterdir()), [])
        self.assertEqual(list((self.root/"old-destination").iterdir()), [])

    def test_expansion_limit_and_invalid_content(self):
        fixture = self.root/"archive.zip"
        with zipfile.ZipFile(fixture, "w") as zipped:
            zipped.writestr("a.txt", b"abcdefgh")
        with patch.object(archive, "MAX_BYTES", 7):
            with self.assertRaisesRegex(ArchiveError, "expanded size"):
                archive.inspect_archive(fixture, None, noop, noop, verify=True)
        contents = fixture.read_bytes()
        fixture.write_bytes(contents.replace(b"abcdefgh", b"ijklmnop", 1))
        with self.assertRaises(ArchiveError):
            archive.inspect_archive(fixture, None, noop, noop, verify=True)

    def test_rar_and_rar5(self):
        for version in (4, 5):
            fixture = self.root/f"v{version}.rar"
            fixture.write_bytes(stored_rar(b"fixture v" + str(version).encode(), version))
            output = archive.extract(fixture, self.expanded, None, None, "keep_all", noop, noop)
            self.assertEqual((self.expanded/output/"sample.txt").read_bytes(),
                             b"fixture v" + str(version).encode())

    def test_detects_missing_rar_volumes(self):
        first = self.root/"set.part01.rar"
        first.touch()
        third = self.root/"set.part03.rar"
        third.touch()
        with self.assertRaisesRegex(ArchiveError, "Missing"):
            archive.rar_volumes(first, noop)
        second = self.root/"set.part02.rar"
        second.touch()
        self.assertEqual(archive.rar_volumes(third, noop), [first, second, third])

    @unittest.skipUnless(shutil.which("zip"), "zip fixture generator unavailable")
    def test_password_is_sent_over_stdin(self):
        source = self.src/"space ü.txt"
        fixture = self.root/"encrypted.zip"
        # The passphrase here is a literal synthetic fixture value.
        secret = "disposable-fixture"
        subprocess.run(["zip", "-j", "-q", "-P", secret, str(fixture), str(source)], check=True)
        with self.assertRaisesRegex(ArchiveError, "password"):
            archive.inspect_archive(fixture, None, noop, noop, verify=True)
        args = {"paths": [str(fixture)], "operation": "test", "options": self.opts(), "password": secret}
        proc = subprocess.run([sys.executable, str(ROOT/"support/archive_jobs.py")],
                              input=json.dumps(args), capture_output=True, text=True, check=True)
        self.assertIn('"result"', proc.stdout, proc.stderr)
        self.assertNotIn(secret, proc.stdout + proc.stderr)

    def test_parallel_jobs_and_preserved_profiles(self):
        archive_jobs.save_profile("Quick local ZIP", self.opts(level=1, verify=False))
        self.assertEqual(archive_jobs.profiles()["Quick local ZIP"]["level"], 1)
        requests = [dict(paths=[str(self.src)], destination=context.snapshot(self.target, True),
                         name=f"batch {i}", operation="compress", options=self.opts()) for i in range(4)]
        batch = archive_jobs.Batch(requests, 4, 2)
        self.assertEqual((batch.limit, batch.threads), (2, 2))
        self.assertTrue(batch.finished.wait(15))
        _, results, _ = batch.snapshot()
        self.assertEqual(len(results), len(requests))
        self.assertTrue(all("result" in entry for entry in results.values()), results)
        self.assertEqual(len(list(self.target.glob("*.zip"))), 4)

    def test_context_identity_and_distinct_application_settings(self):
        path = self.src/"space ü.txt"
        context.remember(desktop.COPY, "move", [str(path)])
        self.assertIsNone(context.recall(desktop.SORT))
        selected = context.recall(desktop.COPY)
        self.assertEqual(selected["mode"], "move")
        path.rename(path.with_name("previous"))
        path.write_bytes(b"new")
        with self.assertRaisesRegex(ValueError, "changed"):
            context.checked(selected["sources"][0])
        desktop.write_json(desktop.config_path(desktop.COPY + "-desktop"),
                           {"notifications": False, "nautilus": False, "cancellation": True})
        self.assertFalse(desktop.preferences(desktop.COPY)["notifications"])
        self.assertFalse(desktop.preferences(desktop.COPY)["nautilus"])
        self.assertTrue(desktop.preferences(desktop.SORT)["notifications"])
        self.assertFalse(desktop.preferences(desktop.SORT)["cancellation"])
        for status, event in (("PASS", "completion"), ("Cancelled", "cancellation"),
                              ("Completed with warnings", "warning"), ("FAIL", "failure")):
            self.assertEqual(desktop.classify(status), event)

    def test_stale_files_requests_and_selections_are_discarded(self):
        selection=context.take([str(self.src)])
        desktop.write_json(context.selection_path(), {"app":desktop.COPY,"mode":"copy",
                                                       "sources":selection,"created":time.time()})
        self.assertIsNone(context.recall(desktop.COPY))
        request=context.profile_path(desktop.COPY).with_name(".context-test")
        payload={"app":desktop.COPY,"mode":"copy","sources":selection}
        desktop.write_json(request,payload)
        release=(ROOT/"VERSION").read_text().strip()
        with self.assertRaisesRegex(ValueError,"Restart Files"):
            context.load(desktop.COPY,request,release)
        self.assertFalse(request.exists())
        payload.update(protocol=context.PROTOCOL,release="1.2.3-alpha")
        desktop.write_json(request,payload)
        with self.assertRaisesRegex(ValueError,"Restart Files"):
            context.load(desktop.COPY,request,release)
        payload.update(release=release)
        desktop.write_json(request,payload)
        self.assertEqual(context.load(desktop.COPY,request,release),payload)

    def test_choose_destination_takes_precedence_over_compression_defaults(self):
        defaults={"destination":str(self.target),"alongside":True}
        request={"pick_destination":True}
        self.assertEqual(context.destination_for_job(request,defaults,[str(self.src)],compress=True),"")
        request["destination"]=context.snapshot(self.expanded,True)
        self.assertEqual(context.destination_for_job(request,defaults,[str(self.src)],compress=True),str(self.expanded))

    def test_best_effort_notification_master_and_event_preferences(self):
        app, gio = Mock(), Mock()
        desktop.notify(app, gio, desktop.COPY, "completion", "Completed")
        app.send_notification.assert_called_once()
        app.send_notification.reset_mock()
        desktop.notify(app, gio, desktop.COPY, "cancellation", "Cancelled")
        app.send_notification.assert_not_called()
        desktop.write_json(desktop.config_path(desktop.COPY + "-desktop"), {"notifications": False})
        desktop.notify(app, gio, desktop.COPY, "failure", "Failed")
        app.send_notification.assert_not_called()
        app.send_notification.side_effect = RuntimeError("notification service unavailable")
        desktop.notify(app, gio, desktop.SORT, "failure", "Failed")
        app.send_notification.assert_called_once()

    def test_owned_integration_install_repair_and_downgrade(self):
        toolkit = self.root/"linux-workshop-toolkit"
        (toolkit/"assets").mkdir(parents=True)
        (toolkit/"tools").mkdir()
        shutil.copy(ROOT/"assets"/desktop_integration.EXTENSION, toolkit/"assets")
        extension = desktop_integration.extension_path()
        extension.parent.mkdir(parents=True)
        foreign = extension.with_name("other_addon.py")
        foreign.write_text("# unrelated")
        extension.write_text("# somebody else's")
        with self.assertRaisesRegex(ValueError, "unrelated"):
            desktop_integration.install(toolkit)
        extension.unlink()
        desktop_integration.install(toolkit)
        desktop_integration.install(toolkit)
        self.assertTrue(desktop_integration.owned(extension, toolkit))
        launcher = desktop_entry.install(toolkit, app_id=desktop_entry.COMPRESS_ID)
        copy_launcher = desktop_entry.install(toolkit, app_id=desktop_entry.COPY_ID)
        desktop.write_json(desktop.config_path("super-compress"), self.opts())
        with patch("pathlib.Path.home", return_value=self.root):
            desktop_integration.remove(toolkit, downgrade=True)
        self.assertFalse(extension.exists())
        self.assertFalse(launcher.exists())
        self.assertTrue(copy_launcher.exists())
        self.assertTrue(foreign.exists())
        self.assertTrue(desktop.config_path("super-compress").exists())


@unittest.skipUnless(os.environ.get("LWT_NAUTILUS_API"), "requires Nautilus introspection bindings")
class NautilusProviderTests(ArchiveFixture):
    def test_nautilus_provider_menus_forward_review_requests(self):
        import gi
        api = os.environ["LWT_NAUTILUS_API"]
        # Match the version pinned and imported by the native Python loader.
        gi.require_version("Nautilus", api)
        from gi.repository import Gio, Nautilus

        toolkit = Path(os.environ["XDG_DATA_HOME"])/"linux-workshop-toolkit"
        shutil.copytree(ROOT/"support", toolkit/"support", ignore=shutil.ignore_patterns("__pycache__"))
        (toolkit/"assets").mkdir()
        shutil.copy(ROOT/"VERSION", toolkit/"VERSION")
        shutil.copy(ROOT/"assets"/desktop_integration.EXTENSION, toolkit/"assets")
        desktop_integration.install(toolkit)
        module_spec = importlib.util.spec_from_file_location(
            "lwt_test_nautilus", desktop_integration.extension_path())
        extension = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(extension)

        class File:
            def __init__(self, path):
                self.path = path

            def get_uri(self):
                return Gio.File.new_for_path(str(self.path)).get_uri()

            def get_location(self):
                return Gio.File.new_for_path(str(self.path.parent))

            def is_directory(self):
                return self.path.is_dir()

        def item_map(items):
            return {item.props.label: item for item in items}

        self.assertIs(extension.Nautilus, Nautilus)
        self.assertEqual(gi.get_required_version("Nautilus"), api)
        self.assertTrue(extension.available())

        with patch.object(context, "launch") as launch:
            provider = extension.WorkshopToolkitMenus()
            source = self.src/"Selected"
            source.mkdir()
            items = item_map(provider.get_file_items([File(source)]))
            copy_items = item_map(items["Super Copy"].props.menu.get_items())
            copy_items["Cut/Move"].activate()
            menu = item_map(provider.get_background_items(File(self.target)))
            item_map(menu["Super Copy"].props.menu.get_items())["Paste here"].activate()
            request = launch.call_args.kwargs
            self.assertEqual(request["mode"], "move")
            self.assertEqual(request["destination"], str(self.target))
            self.assertFalse(request["quick"])
            self.assertTrue(request["profile_job"])
            self.assertEqual(context.validate({"sources": request["selection"]})[0], [str(source)])
            background_copy = item_map(menu["Super Copy"].props.menu.get_items())
            self.assertNotIn("Copy", background_copy)
            self.assertNotIn("Cut/Move", background_copy)
            background_compress = item_map(menu["Super Compress"].props.menu.get_items())
            self.assertNotIn("Compress Here", background_compress)
            self.assertNotIn("Sort to…", item_map(menu["Super Sort"].props.menu.get_items()))
            archive_items = item_map(items["Super Compress"].props.menu.get_items())
            archive_items["Compress Here"].activate()
            self.assertEqual(launch.call_args.kwargs["paths"], [str(source)])
            self.assertEqual(launch.call_args.kwargs["destination"], str(source.parent))
            self.assertTrue(launch.call_args.kwargs["profile_job"])
            archive_items["Compress to…"].activate()
            self.assertTrue(launch.call_args.kwargs["pick_destination"])
            sort_items = item_map(items["Super Sort"].props.menu.get_items())
            sort_items["Move and Sort to…"].activate()
            self.assertEqual(launch.call_args.kwargs["mode"], "move-sort")
            sort_items["Select for moving and sorting"].activate()
            menu = item_map(provider.get_background_items(File(self.target)))
            sort_dest = item_map(menu["Super Sort"].props.menu.get_items())
            sort_dest["Move and Sort here"].activate()
            self.assertEqual(launch.call_args.kwargs["mode"], "move-sort")
            self.assertEqual(launch.call_args.kwargs["selection"], context.take([str(source)]))
            copy_items["Open in app"].activate()
            self.assertTrue(launch.call_args.kwargs["full_window"])
            second_folder = self.src/"Second"
            second_folder.mkdir()
            mixed = [source,self.src/"space ü.txt",second_folder]
            records = context.take([str(path) for path in mixed])
            selected_menu = item_map(provider.get_file_items([File(path) for path in mixed]))
            background = item_map(provider.get_background_items(File(self.target)))
            self.assertEqual(provider.get_file_items([]), [])
            for app in selected_menu:
                self.assertNotEqual(selected_menu[app].props.name, background[app].props.name)
                selected_ids = {item.props.name for item in selected_menu[app].props.menu.get_items()}
                background_ids = {item.props.name for item in background[app].props.menu.get_items()}
                self.assertFalse(selected_ids & background_ids)
            item_map(selected_menu["Super Copy"].props.menu.get_items())["Copy"].activate()
            self.assertEqual(context.recall(desktop.COPY)["sources"],records)
            menu = item_map(provider.get_background_items(File(self.target)))
            item_map(menu["Super Copy"].props.menu.get_items())["Paste here"].activate()
            self.assertEqual(launch.call_args.kwargs["selection"],records)
            sorter_menu = item_map(selected_menu["Super Sort"].props.menu.get_items())
            sorter_menu["Select for sorting"].activate()
            self.assertEqual(context.recall(desktop.SORT)["sources"],records)
            menu = item_map(provider.get_background_items(File(self.target)))
            item_map(menu["Super Sort"].props.menu.get_items())["Sort here"].activate()
            self.assertEqual(launch.call_args.kwargs["selection"],records)
            compress = item_map(selected_menu["Super Compress"].props.menu.get_items())
            self.assertNotIn("Extract here",compress)
            compress["Compress Here"].activate()
            self.assertEqual(launch.call_args.kwargs["paths"],[str(path) for path in mixed])
            self.assertEqual(launch.call_args.kwargs["destination"],str(self.src))
            self.assertNotIn("Browse Archive",compress)
            fixture=self.target/"browser.zip"
            with zipfile.ZipFile(fixture,"w") as writer:
                writer.writestr("notes.txt","Browse fixture")
            archive_menu=item_map(provider.get_file_items([File(fixture)]))
            browse=item_map(archive_menu["Super Compress"].props.menu.get_items())["Browse Archive"]
            browse.activate()
            self.assertEqual(launch.call_args.kwargs["mode"],"browse")
            self.assertEqual(launch.call_args.kwargs["paths"],[str(fixture)])
            self.assertNotIn("destination",launch.call_args.kwargs)
            desktop.write_json(desktop.config_path(desktop.COPY + "-desktop"), {"nautilus": False})
            menu = item_map(provider.get_background_items(File(self.target)))
            self.assertNotIn("Super Copy", menu)
            self.assertIn("Super Sort", menu)
            self.assertIn("Super Compress", menu)

            # The modular provider uses the app's pinned revision and only
            # exposes installed apps, even when their versions differ.
            managed = self.root / "Linux-ToolKit"
            current = managed / "current"
            view = managed / "views/fixture"
            (view / "apps/manager").mkdir(parents=True)
            current.symlink_to(view)
            sort_runtime = self.root / "sort-revision"
            copy_runtime = self.root / "copy-revision"
            for runtime, version in ((sort_runtime, "1.4.0-alpha"), (copy_runtime, "1.3.0")):
                runtime.mkdir()
                (runtime / "VERSION").write_text(version)
            (view / "apps/super-sort").symlink_to(sort_runtime)
            (view / "apps/super-copy").symlink_to(copy_runtime)
            desktop.write_json(desktop.config_path(desktop.COPY + "-desktop"), {"nautilus": True})
            with patch.multiple(extension, CURRENT=current, PROFILE=view / "apps/manager",
                                LOADED_RELEASE=str(view)):
                menu = item_map(provider.get_file_items([File(source)]))
                self.assertEqual(set(menu), {"Super Copy", "Super Sort"})
                item_map(menu["Super Copy"].props.menu.get_items())["Copy to…"].activate()
                self.assertEqual(launch.call_args.args[0], copy_runtime)
                item_map(menu["Super Sort"].props.menu.get_items())["Sort to…"].activate()
                self.assertEqual(launch.call_args.args[0], sort_runtime)


@unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION") == "1", "requires GTK virtual display")
class ArchiveGtkTests(ArchiveFixture):
    def context_window(self, factory, **options):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango
        application = Gtk.Application(application_id=f"io.github.samvgamer.ContextWindowTests.{self._testMethodName}",
                                      flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.assertTrue(application.register())
        window, controls = factory(application, Gtk, GLib, Gio, Gdk, Pango, **options)
        self.addCleanup(window.destroy)
        window.present()
        self.wait_for(lambda: window.get_height() > 0)
        return window, controls

    def test_compress_workspace_displays_running_version(self):
        import super_compress
        _window, controls = self.context_window(super_compress.create_window)
        self.assertTrue(controls["version"].get_visible())
        self.assertEqual(controls["version"].get_text(), (ROOT / "VERSION").read_text().strip())

    def wait_for(self, predicate):
        from gi.repository import GLib
        loop = GLib.MainContext.default()
        deadline = time.monotonic() + 10
        while not predicate():
            while loop.pending():
                loop.iteration(False)
            self.assertLess(time.monotonic(), deadline, "GTK context job timed out")
            time.sleep(0.01)

    def request(self, mode, source, destination, **options):
        return dict(mode=mode, sources=context.take([str(source)]),
                    destination=context.snapshot(destination, True), **options)

    def test_context_quick_copy_uses_small_progress_and_result(self):
        import super_copy
        desktop.write_json(desktop.config_path(desktop.COPY + "-desktop"), {"quick_start": True})
        source = self.src/"space ü.txt"
        window, controls = self.context_window(
            super_copy.create_window, context=self.request("copy", source, self.target, quick=True))
        self.assertIsNotNone(controls["state"]["run"])
        self.assertLessEqual(window.get_height(), 340)
        self.assertLessEqual(window.get_width(), 620)
        self.wait_for(lambda: controls["stack"].get_visible_child_name() == "result")
        self.assertLessEqual(window.get_height(), 340)
        self.assertLessEqual(window.get_width(), 620)
        self.assertEqual((self.target/source.name).read_bytes(), source.read_bytes())

    def test_context_move_still_requires_confirmation(self):
        import super_copy
        desktop.write_json(desktop.config_path(desktop.COPY + "-desktop"), {"quick_start": True})
        source = self.src/"space ü.txt"
        _window, controls = self.context_window(
            super_copy.create_window, context=self.request("move", source, self.target, quick=True))
        self.assertEqual(controls["stack"].get_visible_child_name(), "config")
        controls["start"].emit("clicked")
        dialog = controls["state"]["dialog"]
        self.assertIsNotNone(dialog)
        self.assertIsNone(controls["state"]["run"])
        from gi.repository import Gtk
        dialog.response(Gtk.ResponseType.CANCEL)
        self.assertTrue(source.exists())
        self.assertEqual(list(self.target.iterdir()), [])

    def test_context_sort_preserves_preview_and_finishes_compactly(self):
        import super_copy
        import super_sort
        source = self.src/"space ü.txt"
        window, controls = self.context_window(
            super_copy.create_window, sorter=super_sort, context=self.request("sort", source, self.target))
        initial_height = window.get_height()
        controls["start"].emit("clicked")
        self.assertEqual(controls["stack"].get_visible_child_name(), "preview")
        self.wait_for(controls["preview_apply"].get_sensitive)
        self.assertIsNone(controls["state"]["run"])
        self.assertEqual(list(self.target.iterdir()), [])
        controls["preview_apply"].emit("clicked")
        self.assertEqual(controls["stack"].get_visible_child_name(), "progress")
        self.wait_for(lambda: controls["stack"].get_visible_child_name() == "result"
                      and window.get_height() < initial_height)
        self.assertLessEqual(window.get_height(), 340)
        self.assertLessEqual(window.get_width(), 620)
        outputs = list(self.target.rglob(source.name))
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0].read_bytes(), source.read_bytes())

    def test_context_extraction_hides_setup_during_job_and_results(self):
        import super_compress
        fixture, _ = self.create()
        window, controls = self.context_window(
            super_compress.create_window, request=self.request("extract", fixture, self.expanded))
        initial_height = window.get_height()
        self.assertTrue(controls["setup_scroll"].get_visible())
        controls["run"].emit("clicked")
        self.assertTrue(controls["bar"].get_visible())
        self.assertFalse(controls["setup_scroll"].get_visible())
        self.wait_for(lambda: controls["message"].get_text().startswith("Completed")
                      and window.get_height() < initial_height)
        self.assertLessEqual(window.get_height(), 340)
        self.assertLessEqual(window.get_width(), 620)
        self.assertFalse(controls["setup_scroll"].get_visible())
        self.assertTrue((self.expanded/"sample"/"source"/"space ü.txt").exists())

    def test_context_profile_editor_saves_its_own_settings(self):
        import super_copy
        window,_controls=self.context_window(super_copy.create_window)
        from gi.repository import Gtk
        fields=desktop.context_profile_fields()
        fields["workers"]=("Concurrent files",4,range(1,33))
        desktop.edit_context_profile(Gtk,window,desktop.COPY,fields,{"workers":9},
                                     lambda values:desktop.validated_context_profile(fields,values))
        dialog=next(w for w in Gtk.Window.list_toplevels() if w.get_transient_for()==window)
        dialog.response(Gtk.ResponseType.ACCEPT)
        self.assertEqual(desktop.read_json(context.profile_path(desktop.COPY)),
                         {"enabled":True,"destination":"","workers":9})
        self.assertIsNone(desktop.read_json(desktop.config_path(desktop.COPY)))

    def test_copy_profile_keeps_exact_folder_and_regular_settings(self):
        import super_copy
        folder = self.src/"Screenshots"
        folder.mkdir()
        (folder/"shot.txt").write_text("screenshot fixture")
        settings = desktop.config_path(desktop.COPY)
        desktop.write_json(settings, {"workers":2,"verify":True})
        desktop.write_json(context.profile_path(desktop.COPY),
                           {"enabled":True,"destination":str(self.expanded),
                            "workers":7,"verify":False,"policy":"skip"})
        window, controls = self.context_window(
            super_copy.create_window,
            context=self.request("copy",folder,self.target,profile_job=True))
        run = controls["state"]["run"]
        self.assertIsNotNone(run)
        self.assertFalse(run.verify)
        self.assertEqual(run.requested_workers,7)
        self.assertEqual(run.policy,"skip")
        self.wait_for(lambda: controls["stack"].get_visible_child_name() == "result")
        self.assertLessEqual(window.get_height(),340)
        self.assertEqual(list(self.target.iterdir()), [self.target/"Screenshots"])
        self.assertEqual((self.target/"Screenshots"/"shot.txt").read_text(), "screenshot fixture")
        self.assertEqual(list(self.expanded.iterdir()), [])
        self.assertEqual(desktop.read_json(settings), {"workers":2,"verify":True})

    @unittest.skipUnless(os.environ.get("DBUS_SESSION_BUS_ADDRESS"), "requires a session bus")
    def test_resident_application_is_reused_only_for_its_own_release(self):
        from gi.repository import Gio, GLib
        app_id="io.github.samvgamer.ToolkitResidentReleaseTest"
        old=desktop.release_action("1.2.3-alpha")
        new=desktop.release_action("1.2.4-alpha")
        ready=self.root/"resident-ready"
        code="""import sys
from pathlib import Path
from gi.repository import Gio

app_id, marker, ready = sys.argv[1:]
app = Gio.Application(application_id=app_id)
app.add_action(Gio.SimpleAction.new(marker, None))
def activated(application):
    application.hold()
    Path(ready).touch()
app.connect("activate", activated)
app.run([])
"""
        self.assertTrue(desktop.can_reuse_application(Gio,GLib,app_id,new))
        child=subprocess.Popen([sys.executable,"-c",code,app_id,old,str(ready)],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            self.wait_for(ready.exists)
            self.assertTrue(desktop.can_reuse_application(Gio,GLib,app_id,old))
            self.assertFalse(desktop.can_reuse_application(Gio,GLib,app_id,new))
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=5)

    def test_sort_without_context_profile_uses_regular_saved_rules_without_preview(self):
        import super_copy
        import super_sort
        rule=super_sort.rules.clean_rule("extension","txt","Notes")
        profile=super_sort.rules.clean_profile("Regular sorter",[rule])
        super_sort.rules.save_profiles([profile])
        desktop.write_json(desktop.config_path(desktop.SORT), {"profile":profile.name})
        source=self.src/"space ü.txt"
        _window, controls=self.context_window(super_copy.create_window,sorter=super_sort,
            context=self.request("sort",source,self.target,profile_job=True))
        self.assertIsNotNone(controls["state"]["run"])
        self.assertIsNone(controls["state"]["preview"])
        self.wait_for(lambda: controls["stack"].get_visible_child_name()=="result")
        self.assertEqual((self.target/"Notes"/source.name).read_bytes(),source.read_bytes())

    def test_compress_here_without_context_profile_writes_to_parent(self):
        import super_compress
        folder=self.src/"Selected"
        folder.mkdir()
        (folder/"content.txt").write_text("selected data")
        _window, controls=self.context_window(super_compress.create_window,
            request=self.request("compress",folder,self.src,profile_job=True))
        self.assertFalse(controls["setup_scroll"].get_visible())
        self.assertIsNotNone(controls["state"]["batch"])
        self.wait_for(lambda: controls["message"].get_text().startswith("Completed"))
        items=archive.inspect_archive(self.src/"Selected.zip",None,noop,noop,verify=True)
        self.assertEqual([m.parts for m in items],[("Selected",),("Selected","content.txt")])

    def test_sort_profile_starts_directly_with_saved_rules(self):
        import super_copy
        import super_sort
        rule=super_sort.rules.clean_rule("extension","txt","Notes")
        profile=super_sort.rules.clean_profile("My destination",[rule])
        super_sort.rules.save_profiles([profile])
        desktop.write_json(context.profile_path(desktop.SORT),
                           {"enabled":True,"profile":profile.name,"workers":3})
        source=self.src/"space ü.txt"
        _window, controls=self.context_window(super_copy.create_window,sorter=super_sort,
            context=self.request("sort",source,self.target,profile_job=True))
        self.assertIsNotNone(controls["state"]["run"])
        self.assertIsNone(controls["state"]["preview"])
        self.wait_for(lambda: controls["stack"].get_visible_child_name()=="result")
        self.assertEqual((self.target/"Notes"/source.name).read_bytes(),source.read_bytes())

    def test_move_and_sort_profile_keeps_confirmation_and_verification(self):
        import super_copy
        import super_sort
        desktop.write_json(context.profile_path(desktop.SORT), {"enabled":True,"verify":False})
        source=self.src/"space ü.txt"
        _window, controls=self.context_window(super_copy.create_window,sorter=super_sort,
            context=self.request("move-sort",source,self.target,profile_job=True))
        self.wait_for(lambda: controls["state"]["dialog"] is not None)
        self.assertIsNone(controls["state"]["preview"])
        self.assertIsNone(controls["state"]["run"])
        self.assertTrue(source.exists())
        from gi.repository import Gtk
        controls["state"]["dialog"].response(Gtk.ResponseType.ACCEPT)
        self.wait_for(lambda: controls["stack"].get_visible_child_name()=="result")
        self.assertTrue(controls["state"]["run"].verify)
        self.assertFalse(source.exists())
        self.assertEqual(len(list(self.target.rglob(source.name))),1)

    def test_profile_without_destination_opens_only_folder_picker(self):
        import super_copy
        desktop.write_json(context.profile_path(desktop.COPY), {"enabled":True})
        request={"mode":"copy","sources":context.take([str(self.src)]),"profile_job":True}
        window, controls=self.context_window(super_copy.create_window,context=request)
        self.wait_for(lambda: controls["state"]["chooser"] is not None)
        self.assertEqual(controls["stack"].get_visible_child_name(),"progress")
        self.assertFalse(controls["bar"].get_visible())
        self.assertIsNone(controls["state"]["run"])
        from gi.repository import Gtk
        controls["state"]["chooser"].emit("response",Gtk.ResponseType.CANCEL)
        self.wait_for(lambda: not window.get_visible())
        self.assertTrue(self.src.exists())

    def test_compression_profile_starts_directly_beside_selected_folder(self):
        import super_compress
        desktop.write_json(context.profile_path(desktop.COMPRESS),
                           {"enabled":True,"format":"tar.gz","level":3,"threads":2,"jobs":1,
                            "verify":True,"alongside":True})
        folder=self.src/"Selected"
        folder.mkdir()
        (folder/"content.txt").write_text("selected data")
        request={"mode":"compress","sources":context.take([str(folder)]),"profile_job":True}
        _window, controls=self.context_window(super_compress.create_window,request=request)
        self.assertFalse(controls["setup_scroll"].get_visible())
        self.assertIsNotNone(controls["state"]["batch"])
        self.wait_for(lambda: controls["message"].get_text().startswith("Completed"))
        self.assertEqual(controls["state"]["batch"].jobs[0]["options"]["level"],3)
        self.assertEqual([m.parts for m in archive.inspect_archive(self.src/"Selected.tar.gz",None,noop,noop,verify=True)],
                         [("Selected",),("Selected","content.txt")])
        self.assertTrue((folder/"content.txt").exists())
        self.assertIsNone(desktop.read_json(desktop.config_path(desktop.COMPRESS)))

    def mixed_request(self, mode, destination):
        for index in (1,2):
            folder=self.src/f"Selected{index}"
            folder.mkdir()
            (folder/f"child{index}.txt").write_text(f"selected {index}")
        (self.src/"leave.txt").write_text("unselected")
        paths=[self.src/"Selected1", self.src/"space ü.txt", self.src/"Selected2"]
        return {"mode":mode,"sources":context.take([str(path) for path in paths]),
                "destination":context.snapshot(destination,True),"profile_job":True}

    def test_mixed_context_copy_retains_each_selected_item(self):
        import super_copy
        request=self.mixed_request("copy",self.target)
        _window, controls=self.context_window(super_copy.create_window,context=request)
        self.wait_for(lambda: controls["stack"].get_visible_child_name()=="result")
        self.assertEqual({path.name for path in self.target.iterdir()},
                         {"Selected1","Selected2","space ü.txt"})
        self.assertEqual((self.target/"Selected1"/"child1.txt").read_text(),"selected 1")
        self.assertEqual((self.target/"Selected2"/"child2.txt").read_text(),"selected 2")

    def test_mixed_context_sort_uses_all_selected_roots(self):
        import super_copy
        import super_sort
        request=self.mixed_request("sort",self.target)
        _window, controls=self.context_window(super_copy.create_window,sorter=super_sort,context=request)
        self.wait_for(lambda: controls["stack"].get_visible_child_name()=="result")
        self.assertEqual({path.name for path in self.target.rglob("*.txt")},
                         {"child1.txt","child2.txt","space ü.txt"})

    def test_mixed_context_compress_archives_only_selected_items(self):
        import super_compress
        request=self.mixed_request("compress",self.src)
        _window, controls=self.context_window(super_compress.create_window,request=request)
        self.wait_for(lambda: controls["message"].get_text().startswith("Completed"))
        tested=archive.inspect_archive(self.src/"Archive.zip",None,noop,noop,verify=True)
        self.assertEqual({"/".join(item.parts) for item in tested if not item.directory},
                         {"Selected1/child1.txt","Selected2/child2.txt","space ü.txt"})

    def test_context_browse_launches_files_and_closes_progress(self):
        import super_compress
        fixture, _size = self.create()
        request = {"mode": "browse", "sources": context.take([str(fixture)])}
        files = Mock()
        files.launch_uris.return_value = True

        def mount(_gio, _glib, path, expected, _cancellable, complete):
            self.assertEqual(Path(path), fixture)
            self.assertEqual(expected, archive_jobs.archive_fingerprint(fixture))
            complete(archive_files.archive_uri(path), None)

        with patch.object(archive_files, "files_browser", return_value=files), \
                patch.object(archive_files, "mount_archive", side_effect=mount):
            window, _controls = self.context_window(super_compress.create_window, request=request)
            self.wait_for(lambda: files.launch_uris.called and not window.get_visible())
        files.launch_uris.assert_called_once()
        self.assertEqual(files.launch_uris.call_args.args[0], [archive_files.archive_uri(fixture)])

    @patch.object(archive_files, "files_browser", return_value=None)
    def test_context_browse_falls_back_and_previews_text(self, _files):
        import super_compress
        fixture=self.root/"browser.zip"
        with zipfile.ZipFile(fixture,"w") as writer:
            writer.writestr("notes.txt","Read directly inside the archive.")
        before=fixture.read_bytes()
        request={"mode":"browse","sources":context.take([str(fixture)])}
        _window, controls=self.context_window(super_compress.create_window,request=request)
        self.wait_for(lambda: controls["state"]["browsed"] is not None and controls["run"].get_sensitive())
        self.assertEqual(controls["state"]["member_rows"],[[["notes.txt"],len("Read directly inside the archive."),False]])
        row=controls["member_list"].get_first_child()
        preview=row.get_child().get_last_child()
        preview.emit("clicked")
        self.wait_for(lambda: controls["state"]["dialog"] is not None)
        dialog=controls["state"]["dialog"]
        view=dialog.get_content_area().get_first_child().get_child()
        buffer=view.get_buffer()
        self.assertFalse(view.get_editable())
        self.assertEqual(buffer.get_text(*buffer.get_bounds(),False),"Read directly inside the archive.")
        from gi.repository import Gtk
        dialog.response(Gtk.ResponseType.CLOSE)
        self.assertEqual(fixture.read_bytes(),before)
        self.assertFalse((self.root/"notes.txt").exists())

    def test_browse_button_opens_archive_picker(self):
        import super_compress
        _window, controls=self.context_window(super_compress.create_window)
        self.assertEqual(controls["browse"].get_label(),"Browse Archive…")
        controls["browse"].emit("clicked")
        self.wait_for(lambda: controls["state"]["chooser"] is not None)
        self.assertEqual(controls["state"]["chooser"].get_title(),"Select archive to browse")
        from gi.repository import Gtk
        controls["state"]["chooser"].emit("response",Gtk.ResponseType.CANCEL)
        self.assertIsNone(controls["state"]["batch"])

    @patch.object(archive_files, "files_browser", return_value=None)
    def test_archive_app_runs_and_browses(self, _files):
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango
        import super_compress
        app = Gtk.Application(application_id=super_compress.APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        errors = []
        seen = []

        def activated(application):
            try:
                win, ctl = super_compress.create_window(application, Gtk, GLib, Gio, Gdk, Pango)
                win.present()
                ctl["add_paths"]([str(self.src)])
                ctl["destination"].set_text(str(self.target))
                ctl["run"].emit("clicked")
                deadline = time.monotonic() + 15

                def tick():
                    try:
                        if time.monotonic() > deadline:
                            raise AssertionError("GTK archive workflow timed out.")
                        if not ctl["message"].get_text().startswith("Completed"):
                            return True
                        if not seen:
                            path = self.target/"Archive.zip"
                            self.assertTrue(path.is_file())
                            seen.append("created")
                            # Reopen the normal window for a separate browse job.
                            win.close()
                            browse, controller = super_compress.create_window(
                                application, Gtk, GLib, Gio, Gdk, Pango)
                            browse.present()
                            controller["operation"].set_selected(2)
                            controller["add_paths"]([str(path)])
                            controller["run"].emit("clicked")
                            GLib.timeout_add(100, lambda: browse_tick(browse, controller))
                            return False
                    except Exception as error:
                        errors.append(repr(error))
                        app.quit()
                    return False

                def browse_tick(browser, controller):
                    try:
                        if time.monotonic() > deadline:
                            raise AssertionError("GTK browse workflow timed out.")
                        if controller["state"]["browsed"] is None or not controller["run"].get_sensitive():
                            return True
                        self.assertEqual(len(controller["state"]["member_rows"]), 3)
                        seen.append("browsed")
                        browser.close()
                    except Exception as error:
                        errors.append(repr(error))
                    app.quit()
                    return False

                GLib.timeout_add(100, tick)
            except Exception as error:
                errors.append(repr(error))
                app.quit()

        app.connect("activate", activated)
        app.run([])
        self.assertFalse(errors, errors)
        self.assertEqual(seen, ["created", "browsed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
