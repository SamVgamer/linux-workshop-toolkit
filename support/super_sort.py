"""Super Sort: standalone GUI and visual rule/profile editor."""
import os
from pathlib import Path
import json
import sys

import sort_rules as rules
import super_copy
import super_transfer as transfer
import suite_layout

APP_ID="io.github.samvgamer.SuperSort"


def create_profile_controls(Gtk,Gdk,window,initial_name=""):
    profiles=[]
    load_error=None
    try:
        profiles=rules.load_profiles()
    except (OSError,ValueError,TypeError) as error:
        load_error=str(error)
    box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
    status=Gtk.Label(xalign=0,wrap=True)
    status.add_css_class("dim-label")
    model=Gtk.StringList.new([])
    dropdown=Gtk.DropDown(model=model,hexpand=True)
    recursive=Gtk.CheckButton(label="Include subfolders",active=True)
    row=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
    row.append(dropdown)
    box.append(row)
    box.append(recursive)
    box.append(status)
    state={"dialog":None,"chooser":None}

    def selected():
        index=dropdown.get_selected()
        all_profiles=[rules.DEFAULT,*profiles]
        return all_profiles[index] if index<len(all_profiles) else rules.DEFAULT

    def set_status(message):
        status.set_text(transfer.readable(message))

    def update_model(name=""):
        names=[p.name for p in [rules.DEFAULT,*profiles]]
        model.splice(0,model.get_n_items(),names)
        dropdown.set_selected(names.index(name) if name in names else 0)

    def persist(new,name):
        if load_error:
            raise ValueError("Profile storage is unreadable. Repair the file before editing saved profiles.")
        rules.save_profiles(new)
        profiles[:]=new
        update_model(name)

    def describe(*_):
        p=selected()
        if load_error:
            set_status("Saved profiles could not be loaded: "+load_error)
        else:
            set_status(f"{len(p.rules)} ordered rules • first match wins • unmatched files remain untouched"
                       +(" • Windows system folders excluded" if p.exclude_system else "")
                       +(" • Extension subfolders" if p.extension_folders else ""))
        edit.set_label("Customize…" if dropdown.get_selected()==0 else "Edit rules…")
        delete.set_sensitive(dropdown.get_selected()!=0 and not load_error)

    def editor(_):
        if state["dialog"] is not None:
            state["dialog"].present()
            return
        original=selected()
        existing=dropdown.get_selected()!=0
        draft=list(original.rules)
        dialog=Gtk.Dialog(title="Sorting profile",transient_for=window,modal=True)
        suite_layout.size_window(dialog,Gdk,(820,720))
        state["dialog"]=dialog
        body=dialog.get_content_area()
        body.set_spacing(8)
        for setter in (body.set_margin_top,body.set_margin_bottom,body.set_margin_start,body.set_margin_end):
            setter(12)
        name=Gtk.Entry(placeholder_text="Profile name",text=original.name if existing else "My sorting profile")
        body.append(Gtk.Label(label="Profile name",xalign=0))
        body.append(name)
        exclude=Gtk.CheckButton(label="Exclude Windows system folders",active=original.exclude_system)
        body.append(exclude)
        extension_folders=Gtk.CheckButton(label="Organise files into extension subfolders",active=original.extension_folders)
        body.append(extension_folders)
        body.append(Gtk.Label(label="Rules are evaluated from top to bottom. Only the first matching rule applies.",xalign=0,wrap=True))
        listing=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        scroller=Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(100)
        scroller.set_child(listing)
        body.append(scroller)
        actions=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=6)
        body.append(actions)
        kind=Gtk.DropDown.new_from_strings(list(rules.KIND_LABELS))
        value=Gtk.Entry(placeholder_text="e.g. jpg,png or invoice*.pdf")
        folder=Gtk.Entry(placeholder_text="Destination folder, e.g. Documents/Invoices")
        grid=Gtk.Grid(column_spacing=12,row_spacing=6)
        for i,(caption,widget) in enumerate((("Match",kind),("Value",value),("Destination",folder))):
            grid.attach(Gtk.Label(label=caption,xalign=0),0,i,1,1)
            widget.set_hexpand(True)
            grid.attach(widget,1,i,1,1)
        body.append(grid)
        message=Gtk.Label(xalign=0,wrap=True)
        message.add_css_class("error")
        body.append(message)
        warning=Gtk.Label(xalign=0,wrap=True)
        warning.add_css_class("dim-label")
        body.append(warning)
        edit_actions=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=6)
        body.append(edit_actions)

        def index():
            selected_row=listing.get_selected_row()
            return selected_row.get_index() if selected_row else None

        def refresh(select=None):
            warning.set_text(" ".join(rules.rule_warnings(draft)))
            warning.set_visible(bool(warning.get_text()))
            while listing.get_first_child():
                listing.remove(listing.get_first_child())
            for i,r in enumerate(draft):
                title=f"{i+1}. {rules.KIND_LABELS[rules.KINDS.index(r.kind)]}: {r.value or 'Any'} → {r.folder}"
                label=Gtk.Label(label=title,xalign=0,wrap=True)
                label.set_margin_top(5)
                label.set_margin_bottom(5)
                label.set_margin_start(8)
                label.set_margin_end(8)
                listing.append(label)
            if select is not None and 0<=select<len(draft):
                listing.select_row(listing.get_row_at_index(select))

        def selected_rule(*_):
            i=index()
            if i is not None:
                r=draft[i]
                kind.set_selected(rules.KINDS.index(r.kind))
                value.set_text(r.value)
                folder.set_text(r.folder)
            replace_btn.set_sensitive(i is not None)
            remove_btn.set_sensitive(i is not None)
            up.set_sensitive(i is not None and i>0)
            down.set_sensitive(i is not None and i<len(draft)-1)

        def make_rule():
            return rules.clean_rule(rules.KINDS[kind.get_selected()],value.get_text(),folder.get_text())

        def apply_rule(replacing):
            try:
                r=make_rule()
                i=index()
                if replacing and i is not None:
                    draft[i]=r
                else:
                    if len(draft)>=100:
                        raise ValueError("A profile supports up to 100 rules.")
                    draft.append(r)
                    i=len(draft)-1
                message.set_text("")
                refresh(i)
            except (ValueError,IndexError) as error:
                message.set_text(str(error))

        def shift(delta):
            i=index()
            if i is not None and 0<=i+delta<len(draft):
                draft[i],draft[i+delta]=draft[i+delta],draft[i]
                refresh(i+delta)

        def remove():
            i=index()
            if i is not None:
                draft.pop(i)
                refresh(min(i,len(draft)-1))

        def button(container,label,fn):
            b=Gtk.Button(label=label)
            b.connect("clicked",lambda _:fn())
            container.append(b)
            return b

        up=button(actions,"Move up",lambda:shift(-1))
        down=button(actions,"Move down",lambda:shift(1))
        remove_btn=button(actions,"Remove rule",remove)
        button(actions,"Clear rules",lambda:(draft.clear(),refresh(),selected_rule()))
        def open_library():
            library=Gtk.Dialog(title="Rule library",transient_for=dialog,modal=True)
            suite_layout.size_window(library,Gdk,(680,620))
            area=library.get_content_area()
            area.set_spacing(8)
            for setter in (area.set_margin_top,area.set_margin_bottom,area.set_margin_start,area.set_margin_end):
                setter(12)
            search=Gtk.SearchEntry(placeholder_text="Search available rules")
            area.append(search)
            scroll=Gtk.ScrolledWindow(vexpand=True)
            scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
            choices=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
            scroll.set_child(choices)
            area.append(scroll)
            checks=[]
            for rule in rules.RULE_LIBRARY:
                label=rule.folder+" — "+(rule.value or "All remaining files")
                check=Gtk.CheckButton(label=label)
                check.set_sensitive(rule not in draft)
                choices.append(check)
                checks.append((rule,check,label))
            def filter_rules(*_):
                query=search.get_text().casefold().strip()
                for _,check,label in checks:
                    check.set_visible(query in label.casefold())
            search.connect("search-changed",filter_rules)
            library.add_button("Cancel",Gtk.ResponseType.CANCEL)
            library.add_button("Add selected rules",Gtk.ResponseType.ACCEPT)
            def import_selected(obj,response):
                if response==Gtk.ResponseType.ACCEPT:
                    try:
                        draft[:]=rules.import_rules(draft,[r for r,c,_ in checks if c.get_active()])
                        refresh(0)
                        message.set_text("")
                    except ValueError as error:
                        message.set_text(str(error))
                obj.destroy()
            library.connect("response",import_selected)
            library.present()

        button(edit_actions,"Rule library…",open_library)
        button(edit_actions,"Add rule",lambda:apply_rule(False))
        replace_btn=button(edit_actions,"Update selected rule",lambda:apply_rule(True))
        listing.connect("row-selected",selected_rule)
        kind.connect("notify::selected",lambda *_:value.set_sensitive(rules.KINDS[kind.get_selected()]!="all"))
        refresh(0)
        selected_rule()
        dialog.add_button("Cancel",Gtk.ResponseType.CANCEL)
        dialog.add_button("Save profile",Gtk.ResponseType.ACCEPT)
        def response(obj,answer):
            if answer==Gtk.ResponseType.ACCEPT:
                try:
                    profile=rules.clean_profile(name.get_text(),draft,exclude.get_active(),extension_folders.get_active())
                    new=list(profiles)
                    if existing:
                        new[new.index(original)]=profile
                    else:
                        new.append(profile)
                    persist(new,profile.name)
                except (OSError,ValueError,TypeError) as error:
                    message.set_text(str(error))
                    return
            state["dialog"]=None
            obj.destroy()
        dialog.connect("response",response)
        dialog.present()

    def choose_profile(importing):
        if state["chooser"] is not None:
            return
        chooser=Gtk.FileChooserNative.new("Import sorting profile" if importing else "Export sorting profile",
                     window,Gtk.FileChooserAction.OPEN if importing else Gtk.FileChooserAction.SAVE,
                     "Import" if importing else "Export","Cancel")
        if not importing:
            chooser.set_current_name("sorting-profile.json")
        state["chooser"]=chooser
        def response(obj,code):
            try:
                if code==Gtk.ResponseType.ACCEPT:
                    path=obj.get_file().get_path()
                    if not path:
                        raise ValueError("Choose a mounted local or network path.")
                    if importing:
                        profile=rules.parse_profile(rules.read_json(path))
                        persist([*profiles,profile],profile.name)
                    else:
                        # Exclusive creation: never overwrite an existing file.
                        with open(path,"x",encoding="utf-8") as out:
                            json.dump(rules.profile_dict(selected()),out,ensure_ascii=True,indent=2)
                        set_status("Profile exported.")
            except (OSError,ValueError,TypeError) as error:
                set_status(error)
            finally:
                state["chooser"]=None
                obj.destroy()
        chooser.connect("response",response)
        chooser.show()

    def delete_profile(_):
        p=selected()
        if p==rules.DEFAULT:
            return
        try:
            persist([x for x in profiles if x!=p],rules.DEFAULT.name)
        except (OSError,ValueError) as error:
            set_status(error)

    edit=Gtk.Button(label="Customize…")
    edit.connect("clicked",editor)
    row.append(edit)
    delete=Gtk.Button(label="Remove profile")
    delete.connect("clicked",delete_profile)
    row.append(delete)
    exchange=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=6)
    for caption,importing in (("Import profile…",True),("Export profile…",False)):
        b=Gtk.Button(label=caption)
        b.connect("clicked",lambda _,i=importing:choose_profile(i))
        exchange.append(b)
    box.append(exchange)
    edit.set_sensitive(not load_error)
    dropdown.connect("notify::selected",describe)
    update_model(initial_name)
    describe()
    return box,selected,recursive


def main():
    return super_copy.main(sorter=sys.modules[__name__])


if __name__=="__main__":
    sys.exit(main())
