"""Shared catalogue, update safety, desktop entry, and a real GTK/VTE launch."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"support"))
import launcher
import desktop_entry


class LauncherTests(unittest.TestCase):
    def test_real_catalogue_and_search(self):
        tools=launcher.catalogue(ROOT)
        self.assertEqual(len(tools),29)
        self.assertEqual(len(launcher.categories(tools)),6)
        self.assertEqual([t.name for t in launcher.filtered(tools,"Overview","")],list(launcher.QUICK_TOOLS))
        self.assertEqual([t.name for t in launcher.filtered(tools,"Benchmarks","storage benchmark")],["StorageBenchmark"])
        self.assertEqual(len(launcher.filtered(tools,"Benchmarks","")),4)
        self.assertEqual(launcher.filtered(tools,"Overview","nonexistent xyz"),[])
        self.assertNotIn("StressTest",[t.name for t in tools])
        self.assertEqual(launcher.command(tools[0]),["/usr/bin/bash",str(tools[0].path)])

    def test_cli_preserved(self):
        env={**os.environ,"LWT_NO_UPDATE_CHECK":"1","DISPLAY":":123"}
        p=subprocess.run(["bash",str(ROOT/"tools"/"Tools"),"--cli"],input="0\n",
                         capture_output=True,text=True,env=env,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn("Hardware & Diagnostics",p.stdout)
        self.assertIn("0. Exit",p.stdout)
        p=subprocess.run(["bash",str(ROOT/"tools"/"Tools"),"--gui","--cli"],
                         capture_output=True,text=True,env=env,timeout=10)
        self.assertEqual(p.returncode,2)

    def test_update_check_never_confirms(self):
        with patch.object(launcher.subprocess,"run",return_value=subprocess.CompletedProcess(
                [],0,"Installed: 0.10.0-alpha\nAvailable: 0.11.0-alpha\n","")) as run:
            self.assertEqual(launcher.check_update(ROOT),"Update available: 0.11.0-alpha")
            self.assertEqual(run.call_args.kwargs["stdin"],subprocess.DEVNULL)
            self.assertIn("--auto-check",run.call_args.args[0])

    def test_desktop_registration_and_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            root=folder/'space % $ " test'
            path=folder/"applications"/(desktop_entry.APP_ID+".desktop")
            self.assertEqual(desktop_entry.install(root,path),path)
            self.assertTrue(desktop_entry.owned(path,root))
            self.assertIn(" --gui\n",path.read_text())
            desktop_entry.install(root,path)
            self.assertFalse(desktop_entry.remove(folder,path))
            self.assertTrue(desktop_entry.remove(root,path))
            path.write_text("Unrelated")
            with self.assertRaises(ValueError):
                desktop_entry.install(root,path)
            self.assertFalse(desktop_entry.remove(root,path))
            self.assertEqual(path.read_text(),"Unrelated")
            path.unlink()
            other=folder/"other"
            other.write_text("keep")
            path.symlink_to(other)
            with self.assertRaises(ValueError):
                desktop_entry.install(root,path)
            self.assertFalse(desktop_entry.remove(root,path))
            self.assertEqual(other.read_text(),"keep")

    @unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION")=="1","GUI test explicitly enabled")
    def test_gtk_navigation_and_interactive_terminal(self):
        Gtk,Vte,GLib,Gio,Gdk=gui=launcher.load_gui()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"tools").mkdir()
            (root/"VERSION").write_text("0.11.0-alpha\n")
            shutil.copy(ROOT/"tools"/"Tools",root/"tools"/"Tools")
            script=root/"tools"/"Example"
            result=root/"confirmation"
            # Use a genuine PTY and a typed confirmation. No hardware action.
            script.write_text("#!/bin/bash\n# Description: Test-only command\n# Menu: Example\n"
                              "# Category: Test Tools\n"
                              "test -t 0 && test -t 1 || exit 4\n"
                              "read -r -p 'Type YES: ' answer\n"
                              "test \"$answer\" = YES || exit 5\n"
                              "printf confirmed > "+repr(str(result))+"\n")
            tools=launcher.catalogue(root)
            self.assertEqual(len(tools),1)
            app=Gtk.Application(application_id="io.github.samvgamer.WorkshopToolkit.Test",
                                flags=Gio.ApplicationFlags.NON_UNIQUE)
            failures=[]
            seen=[]
            def activate(application):
                try:
                    window,controller=launcher.create_window(application,gui,tools,root,True)
                    window.present()
                    controller["sidebar"].select_row(controller["rows"]["Test Tools"])
                    controller["search"].set_text("example")
                    controller["render"]()
                    child=controller["flow"].get_first_child()
                    if child is None:
                        raise AssertionError("Expected search result")
                    # Exercise the actual button, not just the launch helper.
                    child.get_child().emit("clicked")
                    start=time.monotonic()
                    sent=False
                    def tick():
                        nonlocal sent
                        try:
                            state=controller["state"]
                            if not state["active"]:
                                seen.append(state["returncode"])
                                if state["spawn_error"]:
                                    failures.append(state["spawn_error"])
                                controller["back"].emit("clicked")
                                if controller["stack"].get_visible_child_name()!="browse":
                                    failures.append("Navigation did not return")
                                window.destroy()
                                application.quit()
                                return False
                            if not sent and controller["terminal"].get_pty() is not None and time.monotonic()-start>.5:
                                controller["terminal"].feed_child(b"YES\n")
                                sent=True
                            if time.monotonic()-start>12:
                                failures.append("PTY tool did not finish")
                                window.destroy()
                                application.quit()
                                return False
                            return True
                        except Exception as error:
                            failures.append(repr(error))
                            window.destroy()
                            application.quit()
                            return False
                    GLib.timeout_add(100,tick)
                except Exception as error:
                    failures.append(repr(error))
                    application.quit()
            app.connect("activate",activate)
            app.run([])
            self.assertFalse(failures,failures)
            self.assertEqual(seen,[0])
            self.assertEqual(result.read_text(),"confirmed")
            entry=desktop_entry.install(root,root/(desktop_entry.APP_ID+".desktop"))
            parsed=Gio.DesktopAppInfo.new_from_filename(str(entry))
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed.get_executable(),"/usr/bin/bash")


if __name__=="__main__":
    unittest.main(verbosity=2)
