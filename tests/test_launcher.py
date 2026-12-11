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
import integrated_views as views
import gui_bridge as bridge


class LauncherTests(unittest.TestCase):
    def test_real_catalogue_and_search(self):
        tools=launcher.catalogue(ROOT)
        self.assertEqual(len(tools),29)
        self.assertEqual(len(launcher.categories(tools)),6)
        self.assertEqual(launcher.filtered(tools,"Overview",""),[])
        self.assertEqual(views.INTEGRATED | launcher.GUIDED,{t.name for t in tools})
        self.assertEqual([t.name for t in launcher.filtered(tools,"Benchmarks","storage benchmark")],["StorageBenchmark"])
        self.assertEqual(len(launcher.filtered(tools,"Benchmarks","")),4)
        self.assertEqual(launcher.filtered(tools,"Overview","nonexistent xyz"),[])
        self.assertNotIn("StressTest",[t.name for t in tools])
        self.assertEqual(launcher.command(tools[0]),["/usr/bin/bash",str(tools[0].path)])

    @unittest.skipIf(os.geteuid()==0,"Non-root GUI session required")
    def test_sudo_wrapper_scope_and_noninteractive_mode(self):
        # Replace only the absolute sudo executable in a disposable copy.
        # Never invoke real sudo or ask for a password in this test.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            fake=root/"fake-sudo"
            fake.write_text("#!/bin/bash\nprintf '%s\\n' \"$@\"\n")
            fake.chmod(0o700)
            shim=root/"sudo"
            shim.write_text((ROOT/"assets/gui-bin/sudo").read_text().replace("/usr/bin/sudo",str(fake)))
            env={**os.environ,"LWT_UI_SOCKET":"/tmp/fixture","LWT_UI_TOKEN":"fixture"}
            def args(*items,environment=env):
                return subprocess.check_output(["/bin/bash",str(shim),*items],env=environment,text=True).splitlines()
            self.assertEqual(args("-v"),["-A","-v"])
            self.assertEqual(args("--","smartctl","-a","/dev/fixture"),["-A","--","smartctl","-a","/dev/fixture"])
            self.assertEqual(args("-n","--","dmidecode"),["-n","--","dmidecode"])
            self.assertEqual(args("--non-interactive","-v"),["--non-interactive","-v"])
            self.assertEqual(args("-v",environment={**env,"LWT_UI_SOCKET":""}),["-v"])
            askpass=(ROOT/"assets/gui-bin/askpass").read_text()
            self.assertIn("exec /usr/bin/zenity --password",askpass)
            self.assertNotIn("gui_bridge",askpass)

    def test_guided_dialog_parsing(self):
        parsed=bridge.parse_dialog(["--list","--title=Choose","--print-column=1",
                                    "--column=Device","--column=Status","--",
                                    "/dev/example","Read-only","/dev/other","Unavailable"])
        self.assertEqual(parsed["rows"],[["/dev/example","Read-only"],["/dev/other","Unavailable"]])
        parsed=bridge.parse_dialog(["--file-selection","--directory","--title=Destination"])
        self.assertTrue(parsed["directory"])
        parsed=bridge.parse_dialog(["--entry","--text=Type ERASE exactly"])
        self.assertEqual(parsed["kind"],"entry")
        with self.assertRaises(ValueError):
            bridge.parse_dialog(["--list","--column=A","--column=B","--","missing cell"])
        with self.assertRaises(ValueError):
            bridge.parse_dialog(["--question","--unsupported"])
        with self.assertRaises(ValueError):
            bridge.parse_dialog(["--list","--print-column=ALL","--column=A","--","x"])

    def test_cpu_selection_and_cutoff(self):
        self.assertEqual(views.cpu_selection("All logical CPUs","",(0,2,4),(0,4)),(0,2,4))
        self.assertEqual(views.cpu_selection("Physical cores","",(0,2,4),(0,4)),(0,4))
        self.assertEqual(views.cpu_selection("Custom","2,4",(0,2,4),(0,4)),(2,4))
        with self.assertRaises(ValueError):
            views.cpu_selection("Single logical CPU","0,2",(0,2,4),(0,4))
        with self.assertRaises(ValueError):
            views.cpu_selection("Custom","1",(0,2,4),(0,4))
        policy=(95.,"reported",100.,"model",105.)
        self.assertEqual(views.cpu_cutoff(policy,False,0),(95.,"reported"))
        self.assertEqual(views.cpu_cutoff(policy,True,105.),(105.,"Technician-selected cutoff"))
        with self.assertRaises(ValueError):
            views.cpu_cutoff(policy,True,110.)
        self.assertEqual(views.cpu_cutoff((None,"",None,"",110.),False,0)[0],90.)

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
    def test_native_cpu_configuration_cancel_and_report(self):
        Gtk,Vte,GLib,Gio,Gdk=gui=launcher.load_gui()
        tools=launcher.catalogue(ROOT)
        app=Gtk.Application(application_id="io.github.samvgamer.WorkshopToolkit.NativeTest",
                            flags=Gio.ApplicationFlags.NON_UNIQUE)
        failures=[]
        seen=[]
        def fake_run(monitor):
            # No stress-ng, sysbench, privileged operation or physical load.
            monitor.logpath.write_text("simulated workload\n")
            monitor.snapshot=(1.,51.,52.)
            monitor.cancel.wait(3)
            monitor.reason="Cancelled by technician."
            monitor.code=-15
            monitor.finished.set()
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(views.load,"available_cpus",return_value=(0,2)), \
             patch.object(views.load,"physical_cpu_set",return_value=(0,)), \
             patch.object(views.load,"cpu_temperatures",return_value=[50.]), \
             patch.object(views.benchmark,"cpu_policy",return_value=(95.,"fixture",100.,"fixture",105.)), \
             patch.object(views,"make_log",return_value=Path(tmp)/"log"), \
             patch.object(views.sensors,"export_history",return_value=Path(tmp)/"history.csv"), \
             patch.object(views.load.StressMonitor,"run",fake_run), \
             patch.object(launcher,"spawn_terminal",side_effect=AssertionError("Native page spawned a terminal")):
            def activate(application):
                try:
                    window,controller=launcher.create_window(application,gui,tools,ROOT,True)
                    window.present()
                    # Overview consists of categories rather than arbitrary shortcuts.
                    children=[]
                    child=controller["flow"].get_first_child()
                    while child is not None:
                        children.append(child)
                        child=child.get_next_sibling()
                    self.assertEqual(len(children),6)
                    controller["sidebar"].select_row(controller["rows"]["Stress Testing"])
                    controller["search"].set_text("CPU stress")
                    controller["render"]()
                    controller["flow"].get_first_child().get_child().emit("clicked")
                    state=controller["state"]
                    page=state["native_page"]
                    self.assertEqual(controller["stack"].get_visible_child_name(),"native")
                    self.assertTrue(controller["sidebar"].get_visible())
                    controls=page.controller
                    self.assertFalse(controls["start"].get_sensitive())
                    controls["confirm"].set_active(True)
                    controls["start"].emit("clicked")
                    self.assertTrue(state["active"],controls["error"].get_text())
                    self.assertFalse(controller["sidebar"].get_sensitive())
                    self.assertFalse(controller["native_back"].get_sensitive())
                    controls["state"]["cancel_button"].emit("clicked")
                    started=time.monotonic()
                    def tick():
                        try:
                            if not state["active"]:
                                self.assertEqual(controls["state"]["result"],"INCOMPLETE")
                                self.assertIn("Cancelled by technician.",(Path(tmp)/"log").read_text())
                                self.assertTrue(controller["sidebar"].get_sensitive())
                                seen.append("cancelled")
                                controller["native_back"].emit("clicked")
                                self.assertEqual(controller["stack"].get_visible_child_name(),"browse")
                                self.assertIsNone(state["native_page"])
                                window.destroy()
                                application.quit()
                                return False
                            if time.monotonic()-started>8:
                                raise AssertionError("Native workload did not finish")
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
        self.assertEqual(seen,["cancelled"])

    @unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION")=="1","GUI test explicitly enabled")
    def test_guided_workflow_and_nonblocking_report(self):
        Gtk,Vte,GLib,Gio,Gdk=gui=launcher.load_gui()
        app=Gtk.Application(application_id="io.github.samvgamer.WorkshopToolkit.GuidedTest",
                            flags=Gio.ApplicationFlags.NON_UNIQUE)
        failures=[]
        seen=[]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ("tools","assets/gui-bin","support"):
                (root/name).mkdir(parents=True)
            (root/"VERSION").write_text("0.13.0-alpha\n")
            shutil.copy(ROOT/"tools/Tools",root/"tools/Tools")
            for helper in ("zenity","sudo","askpass"):
                shutil.copy(ROOT/"assets/gui-bin"/helper,root/"assets/gui-bin"/helper)
            shutil.copy(ROOT/"support/gui_bridge.py",root/"support/gui_bridge.py")
            script=root/"tools/MemoryInfo"
            script.write_text("""#!/bin/bash
# Description: Fixture with typed confirmation and retained report
# Menu: Memory Info
# Category: Hardware & Diagnostics
set -e
test -x "$SUDO_ASKPASS"
[[ "$(command -v sudo)" == "$(dirname "$SUDO_ASKPASS")/sudo" ]]
choice=$(zenity --list --title=Select --column=Option --column=Details -- one First two Second three Third four Fourth five Fifth six Sixth seven Seventh eight Eighth nine Ninth ten Tenth)
[[ $choice == two ]]
answer=$(zenity --entry --title=Confirm --text='Type FIXTURE to continue')
[[ $answer == FIXTURE ]]
zenity --question --title=Continue --text='Confirm the simulated operation'
/usr/bin/python3 -c 'import sys,os;sys.path.insert(0,os.path.dirname(os.environ["LWT_UI_SHIM"]));import gui_bridge as b;b.progress("Fixture workload","Working",fraction=.5);b.report("Memory Info",sections=[("Module",[("Size","16 GB")])])'
""")
            clone=root/"tools/Clone"
            clone.write_text("""#!/bin/bash
# Description: Fixture that must not execute when confirmation is cancelled
# Menu: Clone
# Category: Data Recovery & File Management
answer=$(zenity --entry --title='Final confirmation' --text='Type ERASE fixture') || exit 0
[[ $answer == 'ERASE fixture' ]] || exit 1
printf forbidden > "$(dirname "$0")/forbidden"
""")
            tools=launcher.catalogue(root)
            def activate(application):
                try:
                    window,controller=launcher.create_window(application,gui,tools,root,True)
                    window.present()
                    state=controller["state"]
                    workflow=controller["workflow"]
                    tool=next(t for t in tools if t.name=="MemoryInfo")
                    controller["launch"](tool,True)
                    begin=time.monotonic()
                    handled=set()
                    phase="report"
                    session_path=workflow.session.directory
                    self.assertFalse(controller["terminal_expander"].get_expanded())
                    def tick():
                        nonlocal phase,session_path
                        try:
                            if time.monotonic()-begin>15:
                                raise AssertionError("Guided fixture did not finish")
                            if phase=="report":
                                if not state["active"]:
                                    self.assertEqual(state["returncode"],0,state["spawn_error"])
                                    self.assertEqual(workflow.mode,"report")
                                    self.assertFalse(controller["terminal_expander"].get_expanded())
                                    self.assertFalse(controller["workflow_actions"].get_visible())
                                    self.assertFalse(session_path.exists())
                                    self.assertEqual(handled,{"list","entry","question"})
                                    self.assertTrue(controller["sidebar"].get_sensitive())
                                    seen.append("report retained")
                                    controller["back"].emit("clicked")
                                    controller["launch"](next(t for t in tools if t.name=="Clone"))
                                    session_path=workflow.session.directory
                                    phase="cancel"
                                    return True
                                kind=workflow.controls.get("kind")
                                if kind and kind not in handled:
                                    controls=workflow.controls
                                    self.assertTrue(controller["workflow_actions"].get_visible())
                                    self.assertIs(controls["accept"].get_parent(),controller["workflow_actions"])
                                    self.assertFalse(controller["terminal_expander"].get_expanded())
                                    if kind=="list":
                                        self.assertTrue(controller["sidebar"].get_sensitive())
                                        self.assertTrue(controller["back"].get_sensitive())
                                        controller["terminal_expander"].set_expanded(True)
                                        controller["terminal_expander"].set_expanded(False)
                                        self.assertFalse(controller["terminal_expander"].get_vexpand())
                                        self.assertTrue(controller["workflow_scroll"].get_vexpand())
                                        self.assertFalse(controls["accept"].get_sensitive())
                                        self.assertIs(controls["selection"].get_parent(),workflow.box)
                                        controls["selection"].select_row(controls["selection"].get_row_at_index(1))
                                        self.assertTrue(controls["accept"].get_sensitive())
                                    if kind=="entry":
                                        controls["entry"].set_text("FIXTURE")
                                    handled.add(kind)
                                    controls["accept"].emit("clicked")
                            elif not state["active"]:
                                self.assertEqual(state["returncode"],0)
                                self.assertFalse((root/"tools/forbidden").exists())
                                self.assertFalse(session_path.exists())
                                seen.append("cancelled")
                                window.destroy()
                                application.quit()
                                return False
                            elif workflow.controls.get("kind")=="entry":
                                controller["back"].emit("clicked")
                            return True
                        except Exception as error:
                            failures.append(repr(error))
                            workflow.cancel()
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
        self.assertEqual(seen,["report retained","cancelled"])

    @unittest.skipUnless(os.environ.get("LWT_GUI_INTEGRATION")=="1","GUI test explicitly enabled")
    def test_close_during_setup_and_monitored_operation(self):
        Gtk,Vte,GLib,Gio,Gdk=gui=launcher.load_gui()
        for during_progress in (False,True):
            with self.subTest(during_progress=during_progress), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                for name in ("tools","assets/gui-bin","support"):
                    (root/name).mkdir(parents=True)
                (root/"VERSION").write_text("0.13.2-alpha\n")
                shutil.copy(ROOT/"tools/Tools",root/"tools/Tools")
                for helper in ("zenity","sudo","askpass"):
                    shutil.copy(ROOT/"assets/gui-bin"/helper,root/"assets/gui-bin"/helper)
                shutil.copy(ROOT/"support/gui_bridge.py",root/"support/gui_bridge.py")
                script=root/"tools/Clone"
                header="#!/bin/bash\n# Description: Harmless close fixture\n# Menu: Clone\n# Category: Data Recovery & File Management\n"
                if during_progress:
                    script.write_text(header+"""exec /usr/bin/python3 -c '
import os,sys,time
from pathlib import Path
sys.path.insert(0,os.path.dirname(os.environ["LWT_UI_SHIM"]))
import gui_bridge as b
while True:
    answer=b.progress("Fixture","Working",fraction=.5,metrics=[["Completed","1/2"],["Elapsed","1s"]])
    if answer.get("cancel"):
        time.sleep(.3)
        Path(sys.argv[1]).write_text("cleaned")
        break
    time.sleep(.1)
' "$(dirname "$0")/cleaned"
""")
                else:
                    script.write_text(header+"""answer=$(zenity --entry --title=Confirm --text='Type ERASE fixture') || {
    sleep .3
    printf cleaned > "$(dirname "$0")/cleaned"
    exit 0
}
[[ $answer != 'ERASE fixture' ]] || printf forbidden > "$(dirname "$0")/forbidden"
""")
                app=Gtk.Application(application_id="io.github.samvgamer.WorkshopToolkit.CloseTest",
                                    flags=Gio.ApplicationFlags.NON_UNIQUE)
                failures=[]
                seen=[]
                def activate(application):
                    application.hold()
                    window,controller=launcher.create_window(application,gui,launcher.catalogue(root),root,True)
                    window.present()
                    controller["launch"](launcher.catalogue(root)[0])
                    workflow=controller["workflow"]
                    state=controller["state"]
                    session_path=workflow.session.directory
                    start=time.monotonic()
                    closing=False
                    def tick():
                        nonlocal closing
                        try:
                            if time.monotonic()-start>12:
                                raise AssertionError("Close did not complete safely")
                            if not closing:
                                ready=workflow.mode=="progress" if during_progress else workflow.controls.get("kind")=="entry"
                                if ready:
                                    window.close()
                                    if during_progress:
                                        self.assertIsNotNone(state["close_dialog"])
                                        self.assertFalse(state["close_after"])
                                        # Dismissing the close confirmation must not cancel the workload.
                                        state["close_dialog"].response(Gtk.ResponseType.CANCEL)
                                        self.assertTrue(state["active"])
                                        self.assertFalse(workflow.session.cancelled)
                                        window.close()
                                        state["close_dialog"].response(Gtk.ResponseType.ACCEPT)
                                    self.assertTrue(state["close_after"])
                                    self.assertTrue(state["active"])
                                    self.assertIn(window,application.get_windows())
                                    self.assertFalse((root/"tools/cleaned").exists())
                                    closing=True
                            elif window not in application.get_windows():
                                self.assertFalse(state["active"])
                                self.assertEqual((root/"tools/cleaned").read_text(),"cleaned")
                                self.assertFalse((root/"tools/forbidden").exists())
                                self.assertFalse(session_path.exists())
                                seen.append("closed")
                                application.release()
                                application.quit()
                                return False
                            return True
                        except Exception as error:
                            failures.append(repr(error))
                            workflow.cancel()
                            workflow.dispose()
                            window.destroy()
                            application.release()
                            application.quit()
                            return False
                    GLib.timeout_add(100,tick)
                app.connect("activate",activate)
                app.run([])
                self.assertFalse(failures,failures)
                self.assertEqual(seen,["closed"])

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
