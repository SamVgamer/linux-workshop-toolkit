"""GTK host for existing tool workers. No diagnostic or destructive I/O here."""
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import socket
import socketserver
import struct
import tempfile
import threading

import gui_bridge as bridge
import sensor_info as sensors
import integrated_views as views


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class Session:
    def __init__(self, root, GLib, callback):
        self.GLib, self.callback = GLib, callback
        self.root = root
        self.token = secrets.token_hex(32)
        self.closed = threading.Event()
        self.cancelled = False
        self.directory = Path(tempfile.mkdtemp(prefix="lwt-ui-",dir="/tmp"))
        self.socket = self.directory/"socket"
        self.pending = None
        session = self
        try:
            for name in ("zenity","sudo","askpass"):
                shim=self.directory/name
                shutil.copyfile(root/"assets/gui-bin"/name,shim)
                shim.chmod(0o700)
            class Handler(socketserver.StreamRequestHandler):
                def handle(self):
                    try:
                        credentials = self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
                        if struct.unpack("3i",credentials)[1] != os.getuid():
                            return
                        raw = self.rfile.readline(bridge.MAX_MESSAGE+1)
                        if len(raw)>bridge.MAX_MESSAGE:
                            return
                        payload=json.loads(raw)
                        if not isinstance(payload,dict) or not secrets.compare_digest(
                                str(payload.pop("token","")),session.token):
                            return
                        done=threading.Event()
                        result={}
                        def reply(**answer):
                            if not done.is_set():
                                result.update(answer)
                                done.set()
                        def dispatch():
                            if session.closed.is_set():
                                reply(accepted=False)
                            else:
                                try:
                                    session.callback(session,payload,reply)
                                except Exception as exc:
                                    session.pending=None
                                    print("Guided workflow error: "+str(exc),flush=True)
                                    reply(accepted=False)
                            return False
                        session.GLib.idle_add(dispatch)
                        while not done.wait(.1):
                            if session.closed.is_set():
                                return
                        self.wfile.write(json.dumps(result,ensure_ascii=True).encode()+b"\n")
                    except (OSError,ValueError,TypeError,struct.error):
                        return
            self.server=Server(str(self.socket),Handler)
            self.socket.chmod(0o600)
            self.thread=threading.Thread(target=lambda:self.server.serve_forever(poll_interval=.1),
                                         daemon=True,name="lwt-guided-session")
            self.thread.start()
        except BaseException:
            shutil.rmtree(self.directory,ignore_errors=True)
            raise

    def command(self, argv):
        return ["/usr/bin/env",bridge.ENV_SOCKET+"="+str(self.socket),
                bridge.ENV_TOKEN+"="+self.token,"LWT_UI_SHIM="+str(self.root/"support/gui_bridge.py"),
                "SUDO_ASKPASS="+str(self.directory/"askpass"),
                "PATH="+str(self.directory)+":"+os.environ.get("PATH","/usr/bin:/bin"),*argv]

    def cancel(self):
        self.cancelled=True
        if self.pending:
            self.pending(accepted=False)
            self.pending=None
            return True
        return False

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.cancel()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
        shutil.rmtree(self.directory,ignore_errors=True)


class Workflow:
    """Retained prompts and reports; the console remains a real PTY for sudo."""
    def __init__(self,Gtk,GLib,window,box,console,notify,actions,scroll):
        self.Gtk,self.GLib,self.window=Gtk,GLib,window
        self.box,self.console,self.notify=box,console,notify
        self.actions,self.scroll=actions,scroll
        self.session=None
        self.prompt_count=0
        self.mode=None
        self.chooser=None
        self.frames=[]
        self.refreshers={}
        self.details=None
        self.metric_box=None
        self.table_box=None
        self.bar=None
        self.timer=None
        self.controls={}
        self.on_state_change=lambda:None

    def dispose(self):
        if self.chooser is not None:
            self.chooser.destroy()
            self.chooser=None
        if self.session is not None:
            self.session.close()
            self.session=None
        if self.timer is not None:
            self.GLib.source_remove(self.timer)
            self.timer=None

    def start(self,root,title):
        self.dispose()
        self.prompt_count=0
        self.frames=[]
        self.mode="running"
        self.session=Session(root,self.GLib,self.receive)
        self.running("Preparing "+title+"…")
        return self.session

    def clear(self):
        self.report_status=None
        views.clear(self.box)
        views.clear(self.actions)
        self.actions.set_visible(False)
        self.scroll.get_vadjustment().set_value(0)
        self.GLib.idle_add(self.reset_scroll)
        self.refreshers={}
        self.frames=[]
        self.controls={}

    def reset_scroll(self):
        self.scroll.get_vadjustment().set_value(0)
        return False

    def running(self,message):
        self.clear()
        self.mode="running"
        self.box.append(views.label(self.Gtk,message,"title-3"))
        spinner=self.Gtk.Spinner(spinning=True,halign=self.Gtk.Align.START)
        self.box.append(spinner)
        self.box.append(views.label(self.Gtk,"Working on the selected operation.",dim=True))
        self.on_state_change()

    def cancel(self):
        if self.session is None:
            return False
        if self.chooser is not None:
            self.chooser.destroy()
            self.chooser=None
        handled=self.session.cancel()
        if handled:
            self.running("Cancelled — waiting for command to exit.")
        self.notify("Cancellation requested — waiting for the utility to exit.")
        return handled or self.mode=="progress"

    def complete(self,code):
        self.dispose()
        if self.mode not in ("report","prompt-result"):
            if self.mode in ("prompt","running"):
                self.clear()
            self.box.append(views.label(self.Gtk,
                "Command finished. Review its output below." if code==0 else
                f"Command exited with status {code}. Review its output below.","heading"))
            # Output remains available on demand, including unsuccessful commands.

    def receive(self,session,payload,reply):
        if session is not self.session or session.closed.is_set():
            reply(accepted=False)
            return
        kind=payload.get("type")
        if kind=="prompt":
            dialog=payload["dialog"]
            # Informational dialogs are retained reports, not blocking modal
            # windows. They must also remain available after cancellation.
            if dialog["kind"] in ("info","warning","error","text-info"):
                self.show_report({"title":dialog.get("title","Report"),"summary":dialog.get("text",""),
                                  "status": {"warning":"WARNING","error":"ERROR"}.get(dialog["kind"])})
                reply(accepted=True)
                return
            if session.cancelled or session.pending:
                reply(accepted=False)
                return
            session.pending=reply
            self.show_prompt(payload["dialog"],reply)
        elif kind=="report":
            self.show_report(payload)
            reply(accepted=True)
        elif kind=="progress":
            self.show_progress(payload)
            reply(accepted=True,cancel=session.cancelled)
        else:
            reply(accepted=False)

    def show_prompt(self,dialog,reply):
        Gtk=self.Gtk
        self.clear()
        self.mode="prompt"
        self.prompt_count+=1
        self.console.set_expanded(False)
        kind=dialog["kind"]
        self.box.append(views.label(Gtk,"Step "+str(self.prompt_count),dim=True))
        self.box.append(views.label(Gtk,dialog.get("title") or "Continue","title-2"))
        message=dialog.get("text","")
        if message:
            self.box.append(views.label(Gtk,message))
        value=lambda:""
        entry=None
        controls=self.actions
        accept=Gtk.Button(label=dialog.get("ok-label") or ("Continue" if kind not in ("question","info","warning","error","text-info") else "Confirm" if kind=="question" else "Close report"))
        accept.add_css_class("suggested-action")
        cancel=Gtk.Button(label=dialog.get("cancel-label") or "Cancel")
        if kind=="list":
            rows=dialog["rows"]
            widget=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
            widget.set_activate_on_single_click(False)
            widget.add_css_class("lwt-choice-list")
            for fields in rows:
                row=Gtk.ListBoxRow()
                content=views.vertical(Gtk,4)
                for setter in (content.set_margin_top,content.set_margin_bottom,content.set_margin_start,content.set_margin_end):
                    setter(10)
                primary=views.label(Gtk,fields[0],"heading")
                primary.set_selectable(False)
                content.append(primary)
                if len(fields)>1:
                    detail=fields[1] if len(fields)==2 else "  •  ".join(
                        f"{key}: {text}" for key,text in zip(dialog["columns"][1:],fields[1:]))
                    secondary=views.label(Gtk,detail,dim=True)
                    secondary.set_selectable(False)
                    content.append(secondary)
                row.set_child(content)
                widget.append(row)
            self.box.append(widget)
            widget.unselect_all()
            selected=views.label(Gtk,"Choose an item, then continue.",dim=True)
            self.box.append(selected)
            accept.set_sensitive(False)
            def change(_widget,row):
                index=row.get_index() if row is not None else -1
                accept.set_sensitive(0<=index<len(rows))
                selected.set_text("Selected: "+rows[index][0] if 0<=index<len(rows) else "Choose an item, then continue.")
            widget.connect("row-selected",change)
            value=lambda:rows[widget.get_selected_row().get_index()][0]
            self.controls["selection"]=widget
        elif kind in ("entry","file-selection"):
            entry=Gtk.Entry(hexpand=True)
            entry.set_text(dialog.get("entry-text",""))
            if kind!="file-selection":
                self.box.append(entry)
            self.controls["entry"]=entry
            value=entry.get_text
            if kind=="file-selection":
                entry.set_placeholder_text("Choose a folder or file…")
                accept.set_sensitive(False)
                entry.connect("changed",lambda w:accept.set_sensitive(bool(w.get_text().strip())))
                def browse(*_):
                    if self.chooser is not None:
                        return
                    mode=Gtk.FileChooserAction.SELECT_FOLDER if dialog.get("directory") else Gtk.FileChooserAction.OPEN
                    native=Gtk.FileChooserNative.new(dialog.get("title","Select"),self.window,mode,"Select","Cancel")
                    self.chooser=native
                    for spec in dialog.get("filters",[]):
                        name,_,patterns=spec.partition("|")
                        filt=Gtk.FileFilter()
                        filt.set_name(name.strip())
                        for pattern in patterns.split():
                            filt.add_pattern(pattern)
                        native.add_filter(filt)
                    from gi.repository import Gio
                    default=dialog.get("filename","")
                    if default:
                        folder=Path(default).expanduser()
                        if not folder.is_dir():
                            folder=folder.parent
                        if folder.is_dir():
                            native.set_current_folder(Gio.File.new_for_path(str(folder)))
                    def response(obj,result):
                        if result==Gtk.ResponseType.ACCEPT:
                            file=obj.get_file()
                            path=file.get_path() if file else None
                            if path:
                                entry.set_text(path)
                        obj.destroy()
                        if self.chooser is obj:
                            self.chooser=None
                    native.connect("response",response)
                    native.show()
                picker=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
                entry.set_hexpand(True)
                picker.append(entry)
                picker.append(views.action(Gtk,"Browse…",browse))
                self.box.append(picker)
        elif kind not in ("question","info","warning","error","text-info"):
            self.session.pending=None
            reply(accepted=False)
            return
        done=False
        def answer(accepted):
            nonlocal done
            if done or self.session is None or self.session.pending is not reply or (accepted and not accept.get_sensitive()):
                return
            done=True
            self.session.pending=None
            reply(accepted=accepted,value=value() if accepted else "")
            accept.set_sensitive(False)
            cancel.set_sensitive(False)
            if kind in ("info","warning","error","text-info"):
                self.mode="prompt-result"
            else:
                self.running("Continuing…" if accepted else "Cancelled — waiting for command to exit.")
                if not accepted:
                    self.report_status="Cancelled"
        accept.connect("clicked",lambda _:answer(True))
        cancel.connect("clicked",lambda _:answer(False))
        controls.append(accept)
        if kind not in ("info","warning","error","text-info"):
            controls.append(cancel)
        controls.set_visible(True)
        self.controls.update(accept=accept,cancel=cancel,kind=kind)
        self.on_state_change()
        if entry is not None:
            entry.connect("activate",lambda _:answer(True) if accept.get_sensitive() else None)

    def metrics(self,container,items):
        views.clear(container)
        if not items:
            return
        Gtk=self.Gtk
        cards=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,
                          min_children_per_line=1,max_children_per_line=3,
                          column_spacing=10,row_spacing=10)
        for title,value in items:
            card=views.vertical(Gtk,4)
            card.add_css_class("lwt-metric")
            caption=views.label(Gtk,str(title),dim=True)
            caption.set_max_width_chars(26)
            card.append(caption)
            result=views.label(Gtk,str(value),"title-2")
            result.set_max_width_chars(25)
            card.append(result)
            cards.append(card)
        container.append(cards)

    def table(self,container,rows):
        views.clear(container)
        if not rows:
            return
        # Use a horizontal scroller on narrow displays; no clipped numeric columns.
        scroll=self.Gtk.ScrolledWindow()
        scroll.set_policy(self.Gtk.PolicyType.AUTOMATIC,self.Gtk.PolicyType.NEVER)
        grid=self.Gtk.Grid(column_spacing=16,row_spacing=8)
        grid.set_margin_end(12)
        for y,row in enumerate(rows):
            for x,value in enumerate(row):
                widget=views.label(self.Gtk,str(value),"heading" if y==0 else None)
                widget.set_wrap(False)
                widget.set_xalign(0 if x==0 or y==0 else 1)
                widget.add_css_class("lwt-table-row")
                grid.attach(widget,x,y,1,1)
        scroll.set_child(grid)
        scroll.set_propagate_natural_height(True)
        container.append(scroll)

    def init_charts(self,charts):
        self.refreshers={}
        Gtk=self.Gtk
        self.chart_box=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,
                                   min_children_per_line=1,max_children_per_line=2,
                                   column_spacing=14,row_spacing=14)
        self.box.append(self.chart_box)
        for title,group,unit,*thresholds in charts:
            cutoff=thresholds[0] if thresholds else None
            reference=thresholds[1] if len(thresholds)>1 else None
            panel,refresh=sensors.graph_panel(self.Gtk,title,group,unit,cutoff,reference)
            child=Gtk.FlowBoxChild()
            child.set_child(panel)
            self.chart_box.append(child)
            child.set_visible(False)
            self.refreshers[group]=(child,refresh)

    def update_charts(self,payload,replace=False):
        incoming=[]
        for stamp,rows in payload.get("frames",[]):
            readings={}
            for key,title,group,unit,value in rows:
                readings[key]=sensors.Reading(key,title,group,unit,value)
            incoming.append((stamp,readings))
        if replace:
            self.frames=incoming[-1800:]
        else:
            merged=dict(self.frames)
            merged.update(incoming)
            self.frames=sorted(merged.items())[-1800:]
        groups={r.group for _,readings in self.frames for r in readings.values() if r.value is not None}
        for group,(panel,refresh) in self.refreshers.items():
            panel.set_visible(group in groups)
            if group in groups:
                refresh(self.frames)

    def show_progress(self,payload):
        Gtk=self.Gtk
        if self.mode!="progress":
            self.clear()
            self.mode="progress"
            self.console.set_expanded(False)
            self.box.append(views.label(Gtk,payload["title"],"title-2"))
            self.details=views.label(Gtk,"")
            self.box.append(self.details)
            self.bar=Gtk.ProgressBar(show_text=True)
            self.box.append(self.bar)
            self.metric_box=views.vertical(Gtk,5)
            self.box.append(self.metric_box)
            self.table_box=views.vertical(Gtk,5)
            self.box.append(self.table_box)
            self.init_charts(payload.get("charts",[]))
        self.details.set_text(payload.get("detail",""))
        fraction=payload.get("fraction")
        if isinstance(fraction,(int,float)) and math.isfinite(fraction):
            self.bar.set_fraction(min(1.,max(0.,fraction)))
            self.bar.set_text(f"{fraction*100:.0f}%")
        else:
            self.bar.pulse()
            self.bar.set_text("Working")
        self.metrics(self.metric_box,payload.get("metrics",[]))
        self.table(self.table_box,payload.get("table",[]))
        self.update_charts(payload)
        self.on_state_change()

    def show_report(self,payload):
        Gtk=self.Gtk
        self.clear()
        self.mode="report"
        self.report_status=payload.get("status")
        self.console.set_expanded(False)
        status=payload.get("status")
        banner=views.label(Gtk,status or payload["title"],"title-1")
        banner.set_xalign(.5 if status else 0)
        if status:
            banner.add_css_class("lwt-result-good" if status in ("PASS","COMPLETED","Good") else
                                 "lwt-result-bad" if status.startswith(("FAIL","Bad")) else "lwt-result-warning")
        self.box.append(banner)
        metrics=views.vertical(Gtk,5)
        self.box.append(metrics)
        self.metrics(metrics,payload.get("metrics",[]))
        for heading,rows in payload.get("sections",[]):
            views.section(Gtk,self.box,heading,rows)
        table=views.vertical(Gtk)
        self.box.append(table)
        self.table(table,payload.get("table",[]))
        self.init_charts(payload.get("charts",[]))
        self.update_charts(payload,replace=True)
        summary=payload.get("summary","")
        if summary:
            if payload.get("sections") or payload.get("charts") or payload.get("table"):
                expander=Gtk.Expander(label="Full report and log paths")
                expander.set_child(views.label(Gtk,summary))
                self.box.append(expander)
            else:
                self.box.append(views.label(Gtk,summary))
        self.on_state_change()
