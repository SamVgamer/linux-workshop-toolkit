"""Native GTK4 launcher for the existing Workshop Toolkit commands."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent.parent
APP_ID = "io.github.samvgamer.WorkshopToolkit"
ICONS = {
    "Overview": "view-grid-symbolic",
    "Hardware & Diagnostics": "computer-symbolic",
    "Hardware Testing": "emblem-ok-symbolic",
    "Stress Testing": "utilities-system-monitor-symbolic",
    "Benchmarks": "speedometer-symbolic",
    "Data Recovery & File Management": "drive-harddisk-symbolic",
    "Toolkit Management": "preferences-system-symbolic",
}
TOOL_ICONS = {
    "BatteryHealth": "battery-symbolic", "DriveHealth": "drive-harddisk-symbolic",
    "SystemInfo": "computer-symbolic", "MemoryInfo": "computer-symbolic",
    "DisplayInfo": "video-display-symbolic", "USBInfo": "drive-removable-media-symbolic",
    "SensorInfo": "utilities-system-monitor-symbolic", "KeyboardTest": "input-keyboard-symbolic",
    "ScreenTest": "video-display-symbolic", "AudioTest": "audio-speakers-symbolic",
    "Rescue": "drive-harddisk-symbolic", "Recover": "folder-saved-search-symbolic",
    "Sort": "folder-symbolic", "Mount": "media-mount-symbolic",
    "Unmount": "media-eject-symbolic", "Clone": "edit-copy-symbolic",
    "DataTransfer": "folder-copy-symbolic", "Verify": "emblem-ok-symbolic",
    "ToolsUpdate": "software-update-available-symbolic",
    "ToolsRepair": "preferences-system-symbolic", "ToolsVersion": "help-about-symbolic",
}
QUICK_TOOLS = ("DriveHealth", "SystemInfo", "CPUStressTest", "StorageBenchmark", "Recover", "Rescue")


@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    description: str
    category: str
    path: Path


def catalogue(root=ROOT):
    result = subprocess.run(["/usr/bin/bash", str(root/"tools"/"Tools"), "--catalog"],
                            capture_output=True, timeout=15, check=True)
    fields = result.stdout.decode("utf-8").split("\0")
    if fields[-1] != "" or (len(fields)-1)%5:
        raise ValueError("Invalid toolkit catalogue.")
    tools = []
    seen = set()
    for i in range(0, len(fields)-1, 5):
        name, label, desc, category, path = fields[i:i+5]
        expected = root/"tools"/name
        if (not re.fullmatch(r"[A-Z][A-Za-z0-9]*", name) or name in seen or
                name=="Tools" or Path(path)!=expected or not expected.is_file() or not desc):
            raise ValueError("Invalid toolkit command entry.")
        seen.add(name)
        tools.append(Tool(name,label,desc,category,expected))
    return tools


def categories(tools):
    return tuple(dict.fromkeys(t.category for t in tools))


def filtered(tools, category, query):
    words = query.casefold().split()
    if words:
        return [t for t in tools if all(w in
                (t.name+" "+t.label+" "+t.description+" "+t.category).casefold() for w in words)]
    if category == "Overview":
        by_name = {t.name:t for t in tools}
        return [by_name[n] for n in QUICK_TOOLS if n in by_name] or tools
    return [t for t in tools if t.category==category]


def command(tool):
    # No shell interpolation: only the selected installed toolkit script.
    return ["/usr/bin/bash",str(tool.path)]


def version(root=ROOT):
    return (root/"VERSION").read_text().strip()


def check_update(root=ROOT):
    """The existing updater owns its interval and lock. EOF prevents installation."""
    try:
        result=subprocess.run(["/usr/bin/bash",str(root/"tools"/"ToolsUpdate"),"--auto-check"],
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,text=True,timeout=35)
        match=re.search(r"(?m)^Available: ([0-9]+\.[0-9]+\.[0-9]+-alpha)$",result.stdout)
        if match:
            return "Update available: "+match.group(1)
        if result.returncode or "unavailable" in result.stdout.lower():
            return "Automatic update check unavailable"
    except (OSError,subprocess.SubprocessError):
        return "Automatic update check unavailable"
    return "Toolkit ready"


def load_gui():
    import gi
    gi.require_version("Gtk","4.0")
    gi.require_version("Vte","3.91")
    from gi.repository import Gtk,Vte,GLib,Gio,Gdk
    if not Gtk.init_check():
        raise RuntimeError("GTK display unavailable.")
    return Gtk,Vte,GLib,Gio,Gdk


def spawn_terminal(terminal,Vte,GLib,argv,callback):
    # The GI signature varies by binding version: older introspection exposes
    # child_setup_data even when no child setup function is supplied.
    args=(Vte.PtyFlags.DEFAULT,str(Path.home()),argv,None,
          GLib.SpawnFlags.DO_NOT_REAP_CHILD,None)
    tail=(10000,None,callback,None)
    try:
        terminal.spawn_async(*args,*tail)
    except TypeError:
        terminal.spawn_async(*args,None,*tail)


def create_window(app,gui,tools,root=ROOT,skip_check=False):
    Gtk,Vte,GLib,Gio,Gdk=gui
    installed_version=version(root)
    state={"category":"Overview","active":False,"tool":None,"checking":False,
           "restart":False,"returncode":None,"spawn_error":None}
    window=Gtk.ApplicationWindow(application=app)
    window.set_title("Linux Workshop Toolkit")
    window.set_default_size(1080,700)
    theme=Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    theme.add_search_path(str(root/"assets"))
    window.set_icon_name(APP_ID)
    css=Gtk.CssProvider()
    css.load_from_data(b"""
        .lwt-sidebar { background-color: alpha(@theme_fg_color, 0.045); }
        .lwt-card { padding: 14px; border-radius: 12px; }
        .lwt-card label { padding: 0; }
        .lwt-footer { padding: 9px 14px; }
        .lwt-subtle { opacity: 0.70; }
    """)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),css,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    header=Gtk.HeaderBar()
    titlebox=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
    title=Gtk.Label(label="Linux Workshop Toolkit")
    title.add_css_class("heading")
    subtitle=Gtk.Label(label=installed_version)
    subtitle.add_css_class("dim-label")
    subtitle.add_css_class("caption")
    titlebox.append(title)
    titlebox.append(subtitle)
    header.set_title_widget(titlebox)
    window.set_titlebar(header)

    outer=Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    stack=Gtk.Stack(vexpand=True,hexpand=True)
    outer.append(stack)

    browser=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0)
    searchbar=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=12)
    for setter in (searchbar.set_margin_top,searchbar.set_margin_bottom,
                   searchbar.set_margin_start,searchbar.set_margin_end):
        setter(12)
    search=Gtk.SearchEntry(hexpand=True)
    search.set_property("placeholder-text","Search utilities…")
    searchbar.append(search)
    browser.append(searchbar)
    browser.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    navigation=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,vexpand=True)
    sidebar_scroll=Gtk.ScrolledWindow()
    sidebar_scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    sidebar_scroll.set_size_request(246,-1)
    sidebar_scroll.add_css_class("lwt-sidebar")
    sidebar=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
    sidebar.add_css_class("navigation-sidebar")
    sidebar.set_margin_top(10)
    sidebar.set_margin_bottom(10)
    rows={}
    for category in ("Overview",*categories(tools)):
        row=Gtk.ListBoxRow()
        row.category=category
        box=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=9)
        for setter in (box.set_margin_top,box.set_margin_bottom,
                       box.set_margin_start,box.set_margin_end):
            setter(9)
        icon=Gtk.Image.new_from_icon_name(ICONS.get(category,"applications-utilities-symbolic"))
        box.append(icon)
        label=Gtk.Label(label=category,xalign=0,wrap=True,hexpand=True)
        box.append(label)
        if category!="Overview":
            count=Gtk.Label(label=str(sum(t.category==category for t in tools)))
            count.add_css_class("dim-label")
            box.append(count)
        row.set_child(box)
        sidebar.append(row)
        rows[category]=row
    sidebar_scroll.set_child(sidebar)
    navigation.append(sidebar_scroll)
    navigation.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

    scroll=Gtk.ScrolledWindow(vexpand=True,hexpand=True)
    scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
    body=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=14)
    for setter in (body.set_margin_top,body.set_margin_bottom,body.set_margin_start,body.set_margin_end):
        setter(22)
    heading=Gtk.Label(xalign=0,wrap=True)
    heading.add_css_class("title-1")
    description=Gtk.Label(xalign=0,wrap=True)
    description.add_css_class("dim-label")
    body.append(heading)
    body.append(description)
    flow=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,
                     column_spacing=12,row_spacing=12,min_children_per_line=1,max_children_per_line=2)
    flow.set_valign(Gtk.Align.START)
    body.append(flow)
    scroll.set_child(body)
    navigation.append(scroll)
    browser.append(navigation)
    stack.add_named(browser,"browse")

    console=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12)
    for setter in (console.set_margin_top,console.set_margin_bottom,
                   console.set_margin_start,console.set_margin_end):
        setter(14)
    console_heading=Gtk.Label(xalign=0,wrap=True)
    console_heading.add_css_class("title-1")
    console.append(console_heading)
    console_help=Gtk.Label(label="Use the tool's dialogs or enter requested confirmations in the console below. "
                                 "Ctrl+C requests cancellation where supported.",xalign=0,wrap=True)
    console_help.add_css_class("dim-label")
    console.append(console_help)
    terminal=Vte.Terminal(hexpand=True,vexpand=True)
    terminal.set_scrollback_lines(10000)
    terminal.set_size(80,18)
    terminal.set_allow_hyperlink(False)
    terminal.set_input_enabled(False)
    terminal_scroll=Gtk.ScrolledWindow(vexpand=True,hexpand=True)
    terminal_scroll.set_child(terminal)
    console.append(terminal_scroll)
    controls=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
    back=Gtk.Button(label="Back to tools")
    controls.append(back)
    interrupt=Gtk.Button(label="Send Ctrl+C")
    controls.append(interrupt)
    console_status=Gtk.Label(xalign=1,hexpand=True,wrap=True)
    controls.append(console_status)
    console.append(controls)
    stack.add_named(console,"console")

    outer.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
    footer=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
    footer.add_css_class("lwt-footer")
    status=Gtk.Label(label="Toolkit ready",xalign=0,hexpand=True,wrap=True)
    status.add_css_class("dim-label")
    footer.append(status)
    logs=Gtk.Button(label="Open logs")
    update=Gtk.Button(label="Check for updates")
    footer.append(logs)
    footer.append(update)
    outer.append(footer)
    window.set_child(outer)

    def notify(message):
        status.set_text(message)

    def restart_launcher():
        os.execv("/usr/bin/bash",["/usr/bin/bash",str(root/"tools"/"Tools"),"--gui","--no-update-check"])

    def finish(code,error=None):
        state["active"]=False
        state["returncode"]=code
        state["spawn_error"]=error
        terminal.set_input_enabled(False)
        interrupt.set_sensitive(False)
        back.set_sensitive(True)
        logs.set_sensitive(True)
        update.set_sensitive(not state["checking"])
        message=error or ("Command exited normally" if code==0 else f"Command exited with status {code}")
        # Exit 0 may also mean the user cancelled; it is not a diagnostic PASS.
        console_status.set_text(message)
        try:
            state["restart"]=version(root)!=installed_version
        except OSError:
            state["restart"]=True
        if state["restart"]:
            back.set_label("Restart toolkit")
            update.set_sensitive(False)
            notify("Toolkit files changed — restart before launching another utility.")
        else:
            notify(message)

    def child_exited(_terminal,status_code):
        if state["active"]:
            try:
                code=os.waitstatus_to_exitcode(status_code)
            except ValueError:
                code=status_code
            finish(code)

    terminal.connect("child-exited",child_exited)

    def launch(tool):
        if state["active"] or state["restart"]:
            return
        if state["checking"] and tool.name=="ToolsUpdate":
            notify("An automatic update check is running.")
            return
        if not tool.path.is_file():
            notify("Tool is missing. Use ToolsRepair or reinstall.")
            return
        try:
            if version(root)!=installed_version:
                state["restart"]=True
                restart_launcher()
                return
        except OSError:
            notify("Toolkit version file missing.")
            return
        state.update(active=True,tool=tool,returncode=None,spawn_error=None)
        terminal.reset(True,True)
        terminal.set_input_enabled(True)
        console_heading.set_text(tool.label)
        console_status.set_text("Starting "+tool.name+"…")
        back.set_sensitive(False)
        interrupt.set_sensitive(False)
        update.set_sensitive(False)
        logs.set_sensitive(False)
        stack.set_visible_child_name("console")
        notify(tool.label+" — running")
        def spawned(_term,pid,error,_data=None):
            if error is not None or pid<0:
                finish(1,"Could not start tool: "+str(error))
            elif state["active"]:
                console_status.set_text("Running")
                interrupt.set_sensitive(True)
                terminal.grab_focus()
        try:
            spawn_terminal(terminal,Vte,GLib,command(tool),spawned)
        except (TypeError,RuntimeError,GLib.Error) as error:
            finish(1,"Could not start tool: "+str(error))

    def card(tool):
        button=Gtk.Button(hexpand=True)
        button.add_css_class("lwt-card")
        button.set_tooltip_text("Launch "+tool.name)
        content=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
        content.set_hexpand(True)
        first=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=9)
        image=Gtk.Image.new_from_icon_name(TOOL_ICONS.get(tool.name,ICONS.get(tool.category,"applications-utilities-symbolic")))
        image.set_pixel_size(26)
        first.append(image)
        label=Gtk.Label(label=tool.label,xalign=0,wrap=True,hexpand=True)
        label.add_css_class("heading")
        first.append(label)
        first.append(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        content.append(first)
        caption=Gtk.Label(label=tool.description,xalign=0,wrap=True)
        caption.add_css_class("dim-label")
        content.append(caption)
        name=Gtk.Label(label=tool.name,xalign=0)
        name.add_css_class("caption")
        name.add_css_class("dim-label")
        content.append(name)
        button.set_child(content)
        button.connect("clicked",lambda _:launch(tool))
        return button

    def render(*_):
        query=search.get_text().strip()
        category=state["category"]
        items=filtered(tools,category,query)
        heading.set_text("Search results" if query else
                         "Welcome to Workshop Toolkit" if category=="Overview" else category)
        description.set_text(f"{len(items)} matching utilities" if query else
                             f"{len(tools)} utilities • {len(categories(tools))} categories\nFrequently used tools" if category=="Overview" else
                             f"{len(items)} utilities")
        while flow.get_first_child() is not None:
            flow.remove(flow.get_first_child())
        for tool in items:
            flow.append(card(tool))
        if not items:
            description.set_text("No matching utilities. Try another search.")

    def category_selected(_sidebar,row):
        if row is not None:
            state["category"]=row.category
            search.set_text("")
            render()

    def go_back(_button):
        if state["active"]:
            return
        if state["restart"]:
            restart_launcher()
        stack.set_visible_child_name("browse")
        render()

    def open_logs(_button):
        base=Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")
        directory=base/"linux-workshop-toolkit"/"logs"
        try:
            directory.mkdir(parents=True,exist_ok=True,mode=0o700)
            Gio.AppInfo.launch_default_for_uri(directory.as_uri(),None)
        except (OSError,ValueError,GLib.Error) as error:
            notify("Could not open logs: "+str(error))

    def request_update(_button):
        tool=next((t for t in tools if t.name=="ToolsUpdate"),None)
        if tool:
            launch(tool)

    def close_requested(_window):
        if state["active"]:
            console_status.set_text("A tool is still running. Finish or cancel it before closing the toolkit.")
            stack.set_visible_child_name("console")
            return True
        return False

    back.connect("clicked",go_back)
    interrupt.connect("clicked",lambda _:terminal.feed_child(b"\x03") if state["active"] else None)
    logs.connect("clicked",open_logs)
    update.connect("clicked",request_update)
    sidebar.connect("row-selected",category_selected)
    search.connect("search-changed",render)
    window.connect("close-request",close_requested)
    sidebar.select_row(rows["Overview"])
    stack.set_visible_child_name("browse")
    render()

    if not skip_check and os.environ.get("LWT_NO_UPDATE_CHECK")!="1" and any(t.name=="ToolsUpdate" for t in tools):
        state["checking"]=True
        update.set_sensitive(False)
        notify("Checking for updates…")
        def done(message):
            state["checking"]=False
            if not state["active"] and not state["restart"]:
                update.set_sensitive(True)
                notify(message)
            return False
        def worker():
            GLib.idle_add(done,check_update(root))
        threading.Thread(target=worker,daemon=True,name="lwt-update-check").start()

    # Expose only the UI controller to the integration tests; no test command
    # is installed or callable from the public launcher.
    return window,{"state":state,"launch":launch,"terminal":terminal,"search":search,
                   "sidebar":sidebar,"rows":rows,"flow":flow,"stack":stack,
                   "back":back,"update":update,"render":render}


def main():
    parser=argparse.ArgumentParser(description="Linux Workshop Toolkit graphical launcher")
    parser.add_argument("--no-update-check",action="store_true")
    args=parser.parse_args()
    if os.geteuid()==0:
        print("Launch the toolkit as your normal user.",file=sys.stderr)
        return 1
    try:
        gui=load_gui()
    except (ImportError,ValueError,RuntimeError) as error:
        print("Graphical launcher unavailable: "+str(error),file=sys.stderr)
        return 77
    Gtk,Vte,GLib,Gio,Gdk=gui
    try:
        tools=catalogue()
        app=Gtk.Application(application_id=APP_ID,flags=Gio.ApplicationFlags.FLAGS_NONE)
        def activate(application):
            existing=application.get_active_window()
            if existing:
                existing.present()
                return
            window,_=create_window(application,gui,tools,skip_check=args.no_update_check)
            window.present()
        app.connect("activate",activate)
        return app.run([])
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,GLib.Error) as error:
        print("Toolkit launcher: "+str(error),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
