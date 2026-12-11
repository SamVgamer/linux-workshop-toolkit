"""Super Sort rules, preview, real sorting and shared desktop integration."""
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
import super_copy as copy_app
import super_sort as sort_app
import sort_rules as rules
import suite_layout
import desktop_entry


class SortTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"source"
        self.dest=self.root/"destination"
        self.source.mkdir()
        self.dest.mkdir()
        self.log=self.root/"sort.jsonl"

    def preview(self,profile=rules.DEFAULT,recursive=True,move=False):
        return rules.sort_plan(profile,recursive,[self.source],self.dest,move=move)

    def execute(self,preview,profile=rules.DEFAULT,recursive=True,move=False):
        planner=rules.checked_planner(profile,recursive,preview,engine.identity(self.dest.stat()))
        run=engine.Transfer([self.source],self.dest,self.log,move=move,planner=planner)
        run.run()
        return run.snapshot()

    def test_default_categories_preview_and_numbered_copy(self):
        for sub in ("A","B","AppData"):
            (self.source/sub).mkdir()
        (self.source/"A"/"report.PDF").write_bytes(b"A")
        (self.source/"B"/"report.PDF").write_bytes(b"B")
        (self.source/"A"/"image.png").write_bytes(b"picture")
        (self.source/"AppData"/"secret.pdf").write_bytes(b"excluded")
        (self.source/"unknown.bin").write_bytes(b"unknown")
        (self.dest/"Documents").mkdir()
        (self.dest/"Documents"/"report.PDF").write_bytes(b"existing")
        plan=self.preview()
        self.assertEqual(len(plan.files),3)
        self.assertEqual(plan.unmatched,1)
        self.assertEqual(plan.total,9)
        self.assertEqual(list((self.dest/"Documents").iterdir()),[self.dest/"Documents/report.PDF"])
        self.assertFalse((self.dest/"Pictures").exists())
        result=self.execute(plan)
        self.assertEqual(result["phase"],"Completed",result)
        self.assertEqual(result["verified"],9)
        self.assertEqual(result["renamed"],2)
        self.assertEqual(result["unmatched"],1)
        self.assertEqual((self.dest/"Documents/report.PDF").read_bytes(),b"existing")
        self.assertEqual((self.dest/"Documents/report (1).PDF").read_bytes(),b"A")
        self.assertEqual((self.dest/"Documents/report (2).PDF").read_bytes(),b"B")
        self.assertEqual((self.dest/"Pictures/image.png").read_bytes(),b"picture")
        self.assertTrue((self.source/"A/report.PDF").exists())

    def test_move_only_matching_files_never_removes_source_folders(self):
        (self.source/"nested").mkdir()
        (self.source/"nested/photo.jpg").write_bytes(b"photo")
        (self.source/"unknown.bin").write_bytes(b"unmatched")
        plan=self.preview(move=True)
        result=self.execute(plan,move=True)
        self.assertEqual(result["phase"],"Completed",result)
        self.assertEqual(result["moved_files"],1)
        self.assertFalse((self.source/"nested/photo.jpg").exists())
        self.assertTrue((self.source/"nested").is_dir())
        self.assertEqual((self.source/"unknown.bin").read_bytes(),b"unmatched")
        self.assertEqual((self.dest/"Pictures/photo.jpg").read_bytes(),b"photo")

    def test_custom_order_size_date_filename_and_nonrecursive(self):
        profile=rules.clean_profile("Custom",[
            rules.Rule("filename","invoice*.PDF","Invoices"),
            rules.Rule("extension","pdf","Documents"),
            rules.Rule("size_at_least","1","Large"),
            rules.Rule("modified_before","2020-01-01","Old"),
            rules.Rule("all","","Other")],False)
        (self.source/"Invoice001.pdf").write_bytes(b"invoice")
        (self.source/"memo.pdf").write_bytes(b"memo")
        (self.source/"large.bin").write_bytes(b"x"*1000000)
        old=self.source/"old.dat"
        old.write_bytes(b"old")
        os.utime(old,(1000000000,1000000000))
        (self.source/"recent.dat").write_bytes(b"recent")
        (self.source/"nested").mkdir()
        (self.source/"nested"/"inside.pdf").write_bytes(b"nested")
        plan=self.preview(profile,recursive=False)
        self.assertEqual({i.source.name:i.parts[0] for i in plan.files},
                         {"Invoice001.pdf":"Invoices","memo.pdf":"Documents","large.bin":"Large",
                          "old.dat":"Old","recent.dat":"Other"})
        self.assertEqual(len(self.preview(profile).files),6)

    def test_changed_preview_stops_before_writing(self):
        path=self.source/"report.pdf"
        path.write_bytes(b"old")
        plan=self.preview(move=True)
        path.write_bytes(b"changed")
        result=self.execute(plan,move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertIn("since preview",result["reason"])
        self.assertEqual(path.read_bytes(),b"changed")
        self.assertEqual(list(self.dest.iterdir()),[])

    def test_reject_paths_and_invalid_rules(self):
        for bad in ("../escape","/absolute","a/../b","a//b","a\\b"):
            with self.assertRaises(ValueError):
                rules.clean_rule("all","",bad)
        for kind,value in (("size_under","nan"),("modified_before","2025-02-30"),
                           ("filename",""),("extension",""),("unknown","x")):
            with self.assertRaises(ValueError):
                rules.clean_rule(kind,value,"Safe")
        (self.source/"a.pdf").write_bytes(b"keep")
        outside=self.root/"outside"
        outside.mkdir()
        (self.dest/"Documents").symlink_to(outside,target_is_directory=True)
        result=self.execute(self.preview(move=True),move=True)
        self.assertEqual(result["phase"],"Incomplete",result)
        self.assertTrue((self.source/"a.pdf").exists())
        self.assertEqual(list(outside.iterdir()),[])

    def test_extension_folders_and_library_catch_all(self):
        profile=rules.clean_profile("Library",rules.import_rules(
            [rules.Rule("all","","Unsorted")],
            [rules.Rule("extension","pdf","Documents"),rules.Rule("all","","Unsorted")]),
            extension_folders=True)
        self.assertEqual([r.kind for r in profile.rules],["extension","all"])
        self.assertEqual(rules.parse_profile(rules.profile_dict(profile)),profile)
        self.assertFalse(rules.parse_profile({"name":"Old","rules":[{"kind":"all","value":"","folder":"Other"}]}).extension_folders)
        self.assertTrue(rules.rule_warnings([rules.Rule("all","","Unsorted"),rules.Rule("extension","pdf","Documents")]))
        for name in ("report.PDF","unknown.bin","README"):
            (self.source/name).write_bytes(b"test")
        (self.source/"AppData").mkdir()
        (self.source/"AppData"/"ignored.pdf").write_bytes(b"test")
        plan=self.preview(profile)
        self.assertEqual({i.parts for i in plan.files},{
            ("Documents","PDF","report.PDF"),("Unsorted","BIN","unknown.bin"),
            ("Unsorted","NO_EXTENSION","README")})
        result=self.execute(plan,profile)
        self.assertEqual(result["phase"],"Completed",result)
        self.assertTrue((self.dest/"Documents/PDF/report.PDF").exists())
        self.assertFalse((self.dest/"Documents/PDF/ignored.pdf").exists())

    def test_profiles_roundtrip(self):
        p=rules.clean_profile("My profile",[rules.Rule("extension",".JPG,png","Images/2026")])
        path=self.root/"profiles.json"
        rules.save_profiles([p],path)
        self.assertEqual(rules.load_profiles(path),[p])
        self.assertEqual(rules.parse_profile(rules.profile_dict(p)),p)
        with self.assertRaises(ValueError):
            rules.save_profiles([p,p],path)
        self.assertEqual(rules.load_profiles(path),[p])

    def test_registration_and_monitor_sizing(self):
        self.assertEqual(suite_layout.preferred_size([(1920,1080)],(1000,880)),(1000,880))
        self.assertEqual(suite_layout.preferred_size([(1280,720)],(1000,880)),(1000,624))
        path=self.root/"SuperSort.desktop"
        desktop_entry.install(ROOT,path,desktop_entry.SORT_ID)
        self.assertIn("Name=Super Sort\n",path.read_text())
        self.assertTrue(desktop_entry.remove(ROOT,path,desktop_entry.SORT_ID))
        listing=subprocess.check_output(["bash",str(ROOT/"tools/Tools"),"--list"],text=True)
        self.assertEqual(len(listing.splitlines()),29)
        self.assertNotIn("SuperSort ",listing)

    @unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION")=="1","GTK integration explicitly enabled")
    def test_real_gtk_preview_then_copy(self):
        import gi
        gi.require_version("Gtk","4.0")
        from gi.repository import Gtk,GLib,Gio,Gdk,Pango
        source=self.source/"example.pdf"
        source.write_bytes(b"hello")
        application=Gtk.Application(application_id="io.github.samvgamer.SuperSort.Test",
                                    flags=Gio.ApplicationFlags.NON_UNIQUE)
        failures=[]
        seen=[]
        with patch.object(copy_app,"settings_path",return_value=self.root/"copy-settings.json"), \
             patch.object(rules,"config_file",return_value=self.root/"profiles.json"), \
             patch.object(engine,"log_path",return_value=self.log):
            def activate(gtk_app):
                try:
                    window,controls=copy_app.create_window(gtk_app,Gtk,GLib,Gio,Gdk,Pango,ROOT,sorter=sort_app)
                    window.present()
                    def descendants(widget):
                        yield widget
                        child=widget.get_first_child()
                        while child is not None:
                            yield from descendants(child)
                            child=child.get_next_sibling()
                    customize=next(w for w in descendants(window) if isinstance(w,Gtk.Button)
                                   and w.get_label()=="Customize…")
                    customize.emit("clicked")
                    windows=Gtk.Window.get_toplevels()
                    dialog=next(windows.get_item(i) for i in range(windows.get_n_items())
                                if isinstance(windows.get_item(i),Gtk.Dialog)
                                and windows.get_item(i).get_title()=="Sorting profile")
                    widgets=list(descendants(dialog))
                    next(w for w in widgets if isinstance(w,Gtk.Button) and w.get_label()=="Clear rules").emit("clicked")
                    next(w for w in widgets if isinstance(w,Gtk.Entry) and w.get_placeholder_text()=="Profile name").set_text("Test profile")
                    next(w for w in widgets if isinstance(w,Gtk.Entry) and w.get_placeholder_text()=="e.g. jpg,png or invoice*.pdf").set_text("pdf")
                    next(w for w in widgets if isinstance(w,Gtk.Entry) and w.get_placeholder_text()=="Destination folder, e.g. Documents/Invoices").set_text("Documents")
                    next(w for w in widgets if isinstance(w,Gtk.Button) and w.get_label()=="Add rule").emit("clicked")
                    dialog.response(Gtk.ResponseType.ACCEPT)
                    self.assertEqual(controls["profile"]().name,"Test profile")
                    self.assertEqual(len(rules.load_profiles()),1)
                    controls["add_paths"]([str(self.source)])
                    controls["destination"].set_text(str(self.dest))
                    self.assertEqual(controls["start"].get_label(),"Preview sort")
                    self.assertIs(controls["start"].get_parent(),controls["page_actions"]["config"])
                    controls["start"].emit("clicked")
                    deadline=time.monotonic()+10
                    def tick():
                        try:
                            if time.monotonic()>deadline:
                                raise AssertionError("Super Sort GUI timed out")
                            page=controls["stack"].get_visible_child_name()
                            if page=="preview" and controls["preview_apply"].get_sensitive():
                                self.assertFalse(list(self.dest.iterdir()))
                                self.assertTrue(source.exists())
                                self.assertEqual(len(controls["state"]["preview"]["plan"].files),1)
                                seen.append("preview")
                                controls["preview_apply"].emit("clicked")
                            elif page=="result":
                                result=controls["state"]["result"]
                                self.assertEqual(result["phase"],"Completed",result)
                                self.assertEqual(result["verified"],5)
                                self.assertEqual((self.dest/"Documents/example.pdf").read_bytes(),b"hello")
                                self.assertTrue(source.exists())
                                self.assertIsNotNone(controls["page_actions"]["result"].get_first_child())
                                seen.append("completed")
                                window.close()
                                gtk_app.quit()
                                return False
                            return True
                        except Exception as error:
                            failures.append(repr(error))
                            run=controls["state"]["run"]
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
        self.assertEqual(seen,["preview","completed"])


if __name__=="__main__":
    unittest.main(verbosity=2)
