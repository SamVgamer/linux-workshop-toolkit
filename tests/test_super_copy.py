"""Real file transfers, no-clobber publication, and GTK application integration."""
import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"support"))
import super_transfer as engine
import super_copy as app
import desktop_entry


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"source"
        self.dest=self.root/"destination"
        self.source.mkdir()
        self.dest.mkdir()
        self.log=self.root/"transfer.jsonl"

    def run_job(self,sources=None,**kwargs):
        run=engine.Transfer(sources or [self.source],self.dest,self.log,**kwargs)
        run.run()
        self.assertTrue(run.finished.is_set())
        return run.snapshot()

    def records(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_parallel_copy_and_move_collisions(self):
        import json
        roots=[]
        for i in range(12):
            folder=self.root/("parallel-"+str(i))
            folder.mkdir()
            path=folder/"same.bin"
            path.write_bytes(bytes([i])*65536)
            roots.append(path)
        result=self.run_job(sources=roots,workers=4,move=True)
        self.assertEqual(result["phase"],"Completed",result)
        self.assertEqual(result["done"],12)
        self.assertEqual(result["verified"],12*65536)
        self.assertEqual(result["moved_files"],12)
        self.assertEqual(result["inflight"],0)
        self.assertEqual(result["verify_inflight"],0)
        self.assertEqual(result["active_workers"],0)
        self.assertEqual(result["renamed"],11)
        self.assertEqual({p.read_bytes()[0] for p in self.dest.iterdir()},set(range(12)))
        self.assertFalse(any(p.exists() for p in roots))
        for line in self.log.read_text().splitlines():
            json.loads(line)

    def test_parallel_failure_retains_unverified_sources(self):
        roots=[]
        for i in range(8):
            p=self.source/("file-"+str(i))
            p.write_bytes(b"test")
            roots.append(p)
        with patch.object(engine,"digest_fd",return_value="bad-digest"):
            result=self.run_job(sources=roots,workers=4,move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertTrue(all(p.exists() for p in roots))
        self.assertEqual(list(self.dest.iterdir()),[])
        self.assertEqual(result["active_workers"],0)

    def test_parallel_pause_resume_and_cancel(self):
        import threading
        entered=threading.Barrier(5)
        release=threading.Event()
        second_release=threading.Event()
        sequence=iter(range(8))
        real_digest=engine.digest_fd
        roots=[]
        for i in range(8):
            p=self.source/("pause-"+str(i))
            p.write_bytes(b"test"*16384)
            roots.append(p)
        run=engine.Transfer(roots,self.dest,self.log,workers=4,move=True)
        def controlled(fd,checkpoint,progress=lambda n:None):
            index=next(sequence)
            entered.wait(timeout=10)
            if not (release if index<4 else second_release).wait(10):
                raise RuntimeError("Test gate timed out")
            return real_digest(fd,checkpoint,progress)
        with patch.object(engine,"digest_fd",side_effect=controlled):
            run.start()
            try:
                entered.wait(timeout=10)
                run.set_paused(True)
                release.set()
                time.sleep(.1)
                self.assertEqual(run.snapshot()["active_workers"],4)
                self.assertEqual(run.snapshot()["done"],0)
                self.assertTrue(all(p.exists() for p in roots))
                run.set_paused(False)
                # The second batch waits at the same barrier; cancel before
                # releasing it to ensure remaining originals stay intact.
                entered.wait(timeout=10)
                run.request_cancel()
            finally:
                run.request_cancel()
                release.set()
                second_release.set()
                run.thread.join(15)
        self.assertTrue(run.finished.is_set())
        result=run.snapshot()
        self.assertEqual(result["phase"],"Cancelled",result)
        self.assertEqual(result["moved_files"],4)
        self.assertEqual(result["active_workers"],0)
        self.assertEqual(len(list(self.dest.iterdir())),4)
        self.assertEqual(sum(p.exists() for p in roots),4)

    def test_worker_settings_default_and_preservation(self):
        settings=self.root/"worker-settings.json"
        self.assertEqual(app.load_settings(settings)["workers"],4)
        app.save_settings({"workers":32},settings)
        self.assertEqual(app.load_settings(settings)["workers"],32)
        app.save_settings({"workers":1},settings)
        self.assertEqual(app.load_settings(settings)["workers"],1)

    def test_parallel_policy_fallback(self):
        for options in ({"policy":"ask"},{"skip_identical":True}):
            run=engine.Transfer([self.source],self.dest,self.log,workers=8,**options)
            self.assertEqual(run.workers,1)

    def test_real_copy_with_keep_all_and_sha256(self):
        content=b"new content"*100
        path=self.source/"Report.pdf"
        path.write_bytes(content)
        folder=self.dest/self.source.name
        folder.mkdir()
        (folder/"Report.pdf").write_bytes(b"original")
        for number in range(1,201):
            (folder/f"Report ({number}).pdf").write_bytes(str(number).encode())
        (self.source/"empty").mkdir()
        os.utime(path,ns=(1234567890000000000,1234567890000000000))
        result=self.run_job()
        new=folder/"Report (201).pdf"
        self.assertEqual(result["phase"],"Completed",result)
        self.assertEqual(new.read_bytes(),content)
        self.assertEqual(path.read_bytes(),content)
        self.assertEqual((folder/"Report.pdf").read_bytes(),b"original")
        self.assertEqual((folder/"Report (200).pdf").read_bytes(),b"200")
        self.assertEqual(new.stat().st_mtime_ns,path.stat().st_mtime_ns)
        self.assertTrue((folder/"empty").is_dir())
        self.assertEqual(result["total"],len(content))
        self.assertEqual(result["copied"],len(content))
        self.assertEqual(result["verified"],len(content))
        self.assertEqual(result["renamed"],1)
        self.assertEqual(result["processed"],len(content))
        self.assertFalse(list(self.dest.rglob(".lwt-copy-*.part")))
        copied=next(r for r in self.records() if r["event"]=="copied")
        self.assertTrue(copied["verified"])
        self.assertEqual(copied["sha256"],hashlib.sha256(content).hexdigest())

    def test_move_forces_verification_and_removes_only_verified_originals(self):
        source=self.source/"Report.pdf"
        source.write_bytes(b"new")
        (self.source/"empty").mkdir()
        folder=self.dest/"source"
        folder.mkdir()
        (folder/"Report.pdf").write_bytes(b"old")
        result=self.run_job(move=True,verify=False)
        self.assertEqual(result["phase"],"Completed",result)
        self.assertEqual(result["verified"],3)
        self.assertEqual(result["moved"],3)
        self.assertEqual(result["moved_files"],1)
        self.assertFalse(self.source.exists())
        self.assertEqual(result["removed_dirs"],2)
        self.assertEqual((folder/"Report.pdf").read_bytes(),b"old")
        self.assertEqual((folder/"Report (1).pdf").read_bytes(),b"new")
        self.assertTrue((folder/"empty").is_dir())
        events=[r["event"] for r in self.records()]
        self.assertLess(events.index("copied"),events.index("move_pending"))
        self.assertLess(events.index("move_pending"),events.index("moved"))

    def test_move_skip_identical_retains_original(self):
        source=self.source/"a"
        source.write_bytes(b"same")
        folder=self.dest/"source"
        folder.mkdir()
        (folder/"a").write_bytes(b"same")
        result=self.run_job(move=True,skip_identical=True)
        self.assertEqual(result["phase"],"Completed with warnings",result)
        self.assertEqual(result["skipped"],1)
        self.assertEqual(result["moved_files"],0)
        self.assertEqual(source.read_bytes(),b"same")

    def test_move_unsupported_permissions_still_preserves_timestamp(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        os.utime(source,ns=(1234567890000000000,1234567890000000000))
        expected=source.stat().st_mtime_ns
        with patch.object(engine.os,"fchmod",side_effect=OSError(errno.EOPNOTSUPP,"Operation not supported")):
            result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Completed with warnings",result)
        self.assertEqual(result["metadata_warnings"],1)
        self.assertEqual(result["moved_files"],1)
        self.assertEqual(result["verified"],4)
        self.assertFalse(source.exists())
        self.assertEqual((self.dest/"a").read_bytes(),b"safe")
        self.assertEqual((self.dest/"a").stat().st_mtime_ns,expected)
        warning=next(r for r in self.records() if r["event"]=="metadata_warning")
        self.assertEqual(warning["attribute"],"permissions")
        self.assertTrue(warning["unsupported"])
        self.assertEqual(result["unsupported_permissions"],1)
        self.assertEqual(app.result_status(result,True),("Completed",True))

    def test_move_unsupported_timestamp_is_logged(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        with patch.object(engine.os,"utime",side_effect=OSError(errno.EOPNOTSUPP,"Operation not supported")):
            result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Completed with warnings",result)
        self.assertEqual(result["metadata_warnings"],1)
        self.assertEqual(result["moved_files"],1)
        self.assertFalse(source.exists())
        self.assertEqual((self.dest/"a").read_bytes(),b"safe")
        warning=next(r for r in self.records() if r["event"]=="metadata_warning")
        self.assertEqual(warning["attribute"],"modification time")
        self.assertEqual(result["unsupported_timestamps"],1)
        self.assertEqual(result["unsupported_permissions"],0)
        self.assertEqual(app.result_status(result,True),("Completed with warnings",False))

    def test_copy_permissions_only_result_is_completed_but_warnings_logged(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        with patch.object(engine.os,"fchmod",side_effect=OSError(errno.EOPNOTSUPP,"Operation not supported")):
            result=self.run_job([source])
        self.assertEqual(result["verified"],4)
        self.assertEqual(result["unsupported_permissions"],1)
        self.assertEqual(result["metadata_warnings"],1)
        self.assertEqual(result["warnings"],1)
        self.assertEqual(app.result_status(result),("Completed",True))
        self.assertTrue(source.exists())

    def test_permission_limitation_never_masks_other_failures(self):
        base=dict(phase="Completed with warnings",unsupported_permissions=1,
                  warnings=1,errors=0,excluded=0,skipped=0,retained_dirs=0)
        self.assertEqual(app.result_status(base,True),("Completed",True))
        for change in (dict(warnings=2),dict(errors=1),dict(excluded=1),
                       dict(skipped=1),dict(retained_dirs=1)):
            self.assertEqual(app.result_status({**base,**change},True),("Completed with warnings",False))
        for phase in ("Incomplete","Cancelled"):
            self.assertEqual(app.result_status({**base,"phase":phase},True),(phase,False))

    def test_move_metadata_io_failure_preserves_original(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        with patch.object(engine.os,"fchmod",side_effect=OSError(errno.EIO,"I/O error")):
            result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertEqual(result["moved_files"],0)
        self.assertEqual(source.read_bytes(),b"safe")
        self.assertFalse(list(self.dest.iterdir()))

    def test_unsupported_metadata_does_not_bypass_verification(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        with patch.object(engine.os,"fchmod",side_effect=OSError(errno.EOPNOTSUPP,"Operation not supported")), \
             patch.object(engine,"digest_fd",return_value="bad-digest"):
            result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertEqual(result["metadata_warnings"],1)
        self.assertEqual(result["moved_files"],0)
        self.assertEqual(source.read_bytes(),b"safe")
        self.assertFalse(list(self.dest.iterdir()))

    def test_move_failed_verification_keeps_original(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        with patch.object(engine,"digest_fd",return_value="bad-digest"):
            result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertEqual(source.read_bytes(),b"safe")
        self.assertEqual(result["moved_files"],0)
        self.assertFalse(list(self.dest.iterdir()))

    def test_move_failed_destination_sync_preserves_original(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        original=os.fsync
        def fail_directory(fd):
            if engine.stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError("simulated unsupported directory sync")
            return original(fd)
        with patch.object(engine.os,"fsync",side_effect=fail_directory):
            result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertEqual(result["moved_files"],0)
        self.assertEqual(source.read_bytes(),b"safe")
        self.assertEqual((self.dest/"a").read_bytes(),b"safe")

    def test_move_cancellation_before_unlink_preserves_original(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        run=engine.Transfer([source],self.dest,self.log,move=True)
        original=engine.remove_verified_source
        def cancel_before_remove(*args):
            run.request_cancel()
            return original(*args)
        with patch.object(engine,"remove_verified_source",side_effect=cancel_before_remove):
            run.run()
        self.assertEqual(run.snapshot()["phase"],"Cancelled")
        self.assertEqual(run.snapshot()["moved_files"],0)
        self.assertEqual(source.read_bytes(),b"safe")
        self.assertEqual((self.dest/"a").read_bytes(),b"safe")

    def test_move_changed_published_destination_retains_original(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        original=engine.remove_verified_source
        def change_before_remove(*args):
            (self.dest/"a").write_bytes(b"changed")
            return original(*args)
        with patch.object(engine,"remove_verified_source",side_effect=change_before_remove):
            result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertIn("destination changed",result["reason"].lower())
        self.assertEqual(source.read_bytes(),b"safe")
        self.assertEqual(result["moved_files"],0)

    def test_move_into_own_tree_rejected(self):
        source=self.dest/"a"
        source.write_bytes(b"original")
        result=self.run_job([source],move=True)
        self.assertEqual(result["phase"],"Incomplete")
        self.assertEqual(source.read_bytes(),b"original")
        self.assertEqual(list(self.dest.iterdir()),[source])

    def test_multi_source_collision_and_identical_policy(self):
        a=self.source/"report.txt"
        a.write_text("same")
        other=self.root/"other"
        other.mkdir()
        b=other/"report.txt"
        b.write_text("same")
        (self.dest/"report.txt").write_text("same")
        result=self.run_job([a,b],skip_identical=True)
        self.assertEqual(result["phase"],"Completed")
        self.assertEqual(result["skipped"],2)
        self.assertEqual(result["skipped_bytes"],8)
        self.assertEqual(result["processed"],8)
        self.assertEqual(result["copied"],0)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()),["report.txt"])
        result=self.run_job([a,b],skip_identical=False)
        self.assertEqual(result["renamed"],2)
        self.assertEqual(result["copied"],8)
        self.assertEqual((self.dest/"report (1).txt").read_text(),"same")
        self.assertEqual((self.dest/"report (2).txt").read_text(),"same")

    def test_ask_keep_all_is_global_for_job(self):
        for name in ("a","b","c"):
            (self.source/name).write_text("incoming")
            folder=self.dest/"source"
            folder.mkdir(exist_ok=True)
            (folder/name).write_text("existing")
        run=engine.Transfer([self.source],self.dest,self.log,policy="ask")
        run.start()
        try:
            deadline=time.monotonic()+5
            while not run.snapshot()["conflict"] and not run.finished.is_set() and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertIsNotNone(run.snapshot()["conflict"])
            run.choose("keep_all",True)
            self.assertTrue(run.finished.wait(5))
            result=run.snapshot()
            self.assertEqual(result["phase"],"Completed",result)
            self.assertEqual(result["renamed"],3)
            self.assertEqual(run.policy,"keep_all")
            for name in ("a","b","c"):
                self.assertEqual((self.dest/"source"/name).read_text(),"existing")
                self.assertEqual((self.dest/"source"/(name+" (1)")).read_text(),"incoming")
        finally:
            run.request_cancel()
            run.thread.join(5)

    def test_verification_failure_and_existing_destination_untouched(self):
        source=self.source/"a"
        source.write_bytes(b"safe data")
        (self.dest/"a").write_bytes(b"old data")
        with patch.object(engine,"digest_fd",return_value="bad-digest"):
            result=self.run_job([source])
        self.assertEqual(result["phase"],"Incomplete")
        self.assertIn("SHA-256",result["reason"])
        self.assertEqual((self.dest/"a").read_bytes(),b"old data")
        self.assertEqual(source.read_bytes(),b"safe data")
        self.assertEqual([p.name for p in self.dest.iterdir()],["a"])

    def test_cancel_during_verification_cleans_only_own_partial(self):
        source=self.source/"a"
        source.write_bytes(b"safe")
        (self.dest/"a").write_bytes(b"old")
        run=engine.Transfer([source],self.dest,self.log)
        original=engine.digest_fd
        def cancel_verify(fd,checkpoint,progress=lambda n:None):
            run.request_cancel()
            return original(fd,checkpoint,progress)
        with patch.object(engine,"digest_fd",side_effect=cancel_verify):
            run.run()
        self.assertEqual(run.snapshot()["phase"],"Cancelled")
        self.assertEqual(source.read_bytes(),b"safe")
        self.assertEqual((self.dest/"a").read_bytes(),b"old")
        self.assertEqual([p.name for p in self.dest.iterdir()],["a"])

    def test_pause_resume_and_cancel_conflict(self):
        source=self.source/"a"
        source.write_bytes(b"new")
        (self.dest/"a").write_bytes(b"old")
        run=engine.Transfer([source],self.dest,self.log,policy="ask")
        run.set_paused(True)
        run.start()
        try:
            time.sleep(.1)
            self.assertFalse(run.finished.is_set())
            self.assertTrue(run.snapshot()["paused"])
            run.set_paused(False)
            deadline=time.monotonic()+5
            while not run.snapshot()["conflict"] and not run.finished.is_set() and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertIsNotNone(run.snapshot()["conflict"])
            run.request_cancel()
            self.assertTrue(run.finished.wait(5))
            self.assertEqual(run.snapshot()["phase"],"Cancelled")
            self.assertEqual((self.dest/"a").read_bytes(),b"old")
            self.assertEqual(list(self.dest.iterdir()),[self.dest/"a"])
        finally:
            run.request_cancel()
            run.thread.join(5)

    def test_overlap_and_symlink_directories_rejected(self):
        nested=self.source/"nested"
        nested.mkdir()
        with self.assertRaises(ValueError):
            engine.build_plan([self.source],nested)
        source=self.source/"file"
        source.write_text("safe")
        outside=self.root/"outside"
        outside.mkdir()
        (self.dest/"source").symlink_to(outside,target_is_directory=True)
        result=self.run_job()
        self.assertEqual(result["phase"],"Incomplete")
        self.assertEqual(list(outside.iterdir()),[])
        self.assertTrue((self.dest/"source").is_symlink())

    def test_symbolic_link_is_excluded_and_conflict_is_not_followed(self):
        source=self.source/"file"
        source.write_text("source")
        other=self.root/"outside"
        other.write_text("outside")
        (self.source/"symlink").symlink_to(other)
        folder=self.dest/"source"
        folder.mkdir()
        (folder/"file").symlink_to(other)
        result=self.run_job()
        self.assertEqual(result["phase"],"Completed with warnings")
        self.assertEqual(result["excluded"],1)
        self.assertEqual(result["renamed"],1)
        self.assertEqual(other.read_text(),"outside")
        self.assertTrue((folder/"file").is_symlink())
        self.assertEqual((folder/"file (1)").read_text(),"source")

    def test_source_change_and_no_clobber_publish(self):
        source=self.source/"a"
        source.write_text("original")
        plan=engine.build_plan([source],self.dest)
        source.write_text("changed")
        with self.assertRaises(ValueError):
            engine.open_source(plan.files[0])
        (self.dest/"temp").write_text("incoming")
        (self.dest/"target").write_text("existing")
        fd=os.open(self.dest,engine.DIR_FLAGS)
        try:
            with self.assertRaises(FileExistsError):
                engine.publish(fd,"temp","target")
        finally:
            os.close(fd)
        self.assertEqual((self.dest/"target").read_text(),"existing")
        self.assertEqual((self.dest/"temp").read_text(),"incoming")

    def test_filename_length_and_archive_extensions(self):
        self.assertEqual(engine.numbered_name("backup.tar.gz",2),"backup (2).tar.gz")
        self.assertEqual(engine.numbered_name(".hidden",1),".hidden (1)")
        name=engine.numbered_name("é"*124+".txt",100,255)
        self.assertLessEqual(len(os.fsencode(name)),255)
        self.assertTrue(name.endswith(" (100).txt"))

    def test_settings_and_separate_desktop_entry(self):
        settings=self.root/"config/settings.json"
        app.save_settings(dict(policy="ask",verify=False,skip_identical=True,destination=str(self.dest)),settings)
        self.assertEqual(app.load_settings(settings)["policy"],"ask")
        self.assertFalse(app.load_settings(settings)["verify"])
        settings.write_text('{"policy":"invalid","verify":"false"}')
        self.assertEqual(app.load_settings(settings),app.DEFAULTS)
        entry=self.root/"SuperCopy.desktop"
        desktop_entry.install(ROOT,entry,desktop_entry.COPY_ID)
        data=entry.read_text()
        self.assertIn("Name=Super Copy\n",data)
        self.assertIn("SuperCopy",data)
        self.assertNotIn(" --gui",data)
        self.assertTrue(desktop_entry.remove(ROOT,entry,desktop_entry.COPY_ID))
        listing=subprocess.check_output(["bash",str(ROOT/"tools/Tools"),"--list"],text=True)
        self.assertEqual(len(listing.splitlines()),29)
        self.assertNotIn("SuperCopy ",listing)

    @unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION")=="1","GTK integration explicitly enabled")
    def test_real_gtk_copy_and_result(self):
        import gi
        gi.require_version("Gtk","4.0")
        from gi.repository import Gtk,GLib,Gio,Gdk,Pango
        source=self.source/"Example.txt"
        source.write_text("new content")
        (self.dest/"Example.txt").write_text("existing")
        application=Gtk.Application(application_id="io.github.samvgamer.SuperCopy.Test",
                                    flags=Gio.ApplicationFlags.NON_UNIQUE)
        failures=[]
        seen=[]
        with patch.object(app,"settings_path",return_value=self.root/"settings.json"), \
             patch.object(engine,"log_path",return_value=self.log):
            def activate(gtk_app):
                try:
                    window,controller=app.create_window(gtk_app,Gtk,GLib,Gio,Gdk,Pango,ROOT)
                    window.present()
                    self.assertIs(controller["start"].get_parent(),controller["page_actions"]["config"])
                    controller["add_paths"]([str(source)])
                    controller["destination"].set_text(str(self.dest))
                    self.assertTrue(controller["start"].get_sensitive())
                    controller["verify"].set_active(False)
                    controller["operation"].set_selected(1)
                    self.assertTrue(controller["verify"].get_active())
                    self.assertFalse(controller["verify"].get_sensitive())
                    self.assertEqual(controller["start"].get_label(),"Start move")
                    controller["start"].emit("clicked")
                    self.assertIsNotNone(controller["state"]["dialog"])
                    controller["state"]["dialog"].response(Gtk.ResponseType.CANCEL)
                    self.assertIsNone(controller["state"]["run"])
                    self.assertTrue(source.exists())
                    controller["operation"].set_selected(0)
                    self.assertFalse(controller["verify"].get_active())
                    controller["verify"].set_active(True)
                    controller["start"].emit("clicked")
                    deadline=time.monotonic()+10
                    def tick():
                        try:
                            if time.monotonic()>deadline:
                                raise AssertionError("GTK transfer timed out")
                            if controller["stack"].get_visible_child_name()=="result":
                                result=controller["state"]["result"]
                                self.assertEqual(result["phase"],"Completed",result)
                                self.assertEqual(result["renamed"],1)
                                self.assertEqual(result["verified"],len("new content"))
                                self.assertEqual((self.dest/"Example (1).txt").read_text(),"new content")
                                self.assertEqual((self.dest/"Example.txt").read_text(),"existing")
                                self.assertIsNotNone(controller["page_actions"]["result"].get_first_child())
                                seen.append("completed")
                                window.close()
                                gtk_app.quit()
                                return False
                            return True
                        except Exception as error:
                            failures.append(repr(error))
                            run=controller["state"]["run"]
                            if run:
                                run.request_cancel()
                                run.thread.join(2)
                            window.destroy()
                            gtk_app.quit()
                            return False
                    GLib.timeout_add(100,tick)
                except Exception as error:
                    failures.append(repr(error))
                    gtk_app.quit()
            application.connect("activate",activate)
            application.run([])
        self.assertFalse(failures,failures)
        self.assertEqual(seen,["completed"])


if __name__=="__main__":
    unittest.main(verbosity=2)
