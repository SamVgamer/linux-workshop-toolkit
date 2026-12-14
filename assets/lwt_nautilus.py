"""Linux Workshop Toolkit Nautilus 4 menu provider."""
import logging
import os
from pathlib import Path
import re
import sys
import subprocess
from urllib.parse import unquote, urlsplit

# nautilus-python selects the typelib for the running host before loading
# providers. Keep that selection on both Nautilus 4.0 and 4.1.
from gi.repository import Gio, GLib, GObject, Nautilus

DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
CURRENT = DATA/"Linux-ToolKit"/"current"
MODULAR = CURRENT/"apps"/"manager"
PROFILE = MODULAR if MODULAR.is_dir() else None
ROOT = PROFILE.resolve() if PROFILE else DATA/"linux-workshop-toolkit"
if ROOT.is_absolute() and (ROOT/"support"/"desktop_context.py").is_file():
    sys.path.insert(0, str(ROOT/"support"))
    try:
        import desktop_context as context
        import desktop_settings as settings
        from super_archive import is_archive_path
    finally:
        sys.path.remove(str(ROOT/"support"))
else:
    context = settings = None


def installed_release():
    try:
        if PROFILE:
            return os.readlink(CURRENT)
        return (ROOT/"VERSION").read_text().strip()
    except OSError:
        return ""


LOADED_RELEASE = installed_release()


def available():
    if PROFILE:
        return context is not None and PROFILE.is_dir() and any(
            (CURRENT/"apps"/app).is_dir() for app in context.COMMANDS)
    match = re.fullmatch(r"(\d+)\.(\d+)\.\d+(?:-alpha|-beta)?", installed_release())
    return context is not None and match is not None and tuple(map(int, match.groups())) >= (1, 2)


def restart_notice():
    subprocess.Popen(["zenity", "--info", "--no-markup", "--title=Linux Workshop Toolkit",
                      "--text=Files is using an older Toolkit menu. Close Files with “nautilus -q”, reopen it, and select the items again."],
                     start_new_session=True)


def local_path(file):
    # Selected items carry their own URI. The opened folder is supplied only
    # through the separate background callback.
    location = Gio.File.new_for_uri(file.get_uri())
    path = location.get_path()
    if path:
        return path
    # Translate a mounted SMB share only when it exactly matches a GIO mount
    # and its GVFS FUSE path is available to ordinary POSIX programs.
    uri = urlsplit(location.get_uri())
    if uri.scheme != "smb" or not uri.hostname or uri.port or uri.password:
        raise ValueError("This location does not have an accessible local mount.")
    for mount in Gio.VolumeMonitor.get().get_mounts():
        root = mount.get_root()
        if root.equal(location) or root.get_relative_path(location) is not None:
            mount_uri = urlsplit(root.get_uri())
            if mount_uri.scheme != "smb" or mount_uri.hostname != uri.hostname:
                continue
            share = unquote(mount_uri.path.strip("/"))
            fields = ["server=" + uri.hostname, "share=" + share]
            if mount_uri.username:
                fields.append("user=" + unquote(mount_uri.username))
            if any("," in field or "/" in field for field in fields):
                continue
            gvfs = Path(GLib.get_user_runtime_dir())/"gvfs"
            for entry in gvfs.glob("smb-share:*"):
                if sorted(entry.name.split(":", 1)[1].split(",")) != sorted(fields):
                    continue
                relative = root.get_relative_path(location)
                return str(entry/relative) if relative else str(entry)
    raise ValueError("This network location has no matching GVFS filesystem mount.")


def show_error(message):
    try:
        subprocess.Popen(["zenity", "--error", "--no-markup",
                          "--title=Linux Workshop Toolkit", "--text=" + message],
                         start_new_session=True)
    except OSError as error:
        logging.getLogger(__name__).warning("Could not show Toolkit menu error: %s", error)


class WorkshopToolkitMenus(GObject.GObject, Nautilus.MenuProvider):
    def item(self, scope, app, label, action=None):
        # Nautilus installs both menus in the same view action group.
        item = Nautilus.MenuItem(name=f"LWT::{scope}::{app}::{label}", label=label)
        if action:
            def activate(_item):
                try:
                    if LOADED_RELEASE == installed_release():
                        action()
                    else:
                        restart_notice()
                except (OSError, ValueError, RuntimeError, GLib.Error) as error:
                    show_error(str(error))
            item.connect("activate", activate)
        return item

    def menus(self, files=None, folder=None):
        if not available():
            return []
        scope = "background" if folder is not None else "selection"
        files = tuple(files or ())
        if scope == "selection" and not files:
            return []
        if LOADED_RELEASE != installed_release():
            return [self.item(scope,"toolkit","Restart Files to refresh Toolkit menus",restart_notice)]
        try:
            if len(files) > context.MAX_SELECTION:
                raise ValueError(f"Select at most {context.MAX_SELECTION:,} files and folders.")
            selection = [local_path(file) for file in files]
            destination = local_path(folder) if folder is not None else None
            extractable = files and all(not file.is_directory() for file in files)
            if len(files) == 1 and not extractable:
                destination = selection[0]
        except (OSError, ValueError, RuntimeError, GLib.Error) as error:
            if files:
                return [self.item(scope,"toolkit","Toolkit selection unavailable…",
                                  lambda message=str(error): show_error(message))]
            return []
        result = []
        for app in context.COMMANDS:
            root = CURRENT/"apps"/app if PROFILE else ROOT
            if PROFILE:
                if not root.is_dir():
                    continue
                root = root.resolve()
            pref = settings.preferences(app)
            if not pref["nautilus"]:
                continue
            mode = context.MODES[app][0]
            actions = {}
            if app == settings.COPY:
                saved = context.recall(app)
                if selection:
                    actions["Copy"] = lambda app=app: context.remember(app, "copy", selection)
                    actions["Cut/Move"] = lambda app=app: context.remember(app, "move", selection)
                    actions["Copy to…"] = lambda app=app, root=root: context.launch(root, app, mode="copy", paths=selection, profile_job=True)
                if destination and saved:
                    actions["Paste here"] = lambda app=app, saved=saved, quick=pref["quick_start"], root=root: context.launch(
                        root, app, mode=saved["mode"], selection=saved["sources"], destination=destination, quick=quick, profile_job=True)
            elif app == settings.SORT:
                saved = context.recall(app)
                if selection:
                    actions["Select for sorting"] = lambda app=app: context.remember(app, "sort", selection)
                    actions["Sort to…"] = lambda app=app, root=root: context.launch(
                        root, app, mode="sort", paths=selection, profile_job=True)
                    actions["Move and Sort to…"] = lambda app=app, root=root: context.launch(
                        root, app, mode="move-sort", paths=selection, profile_job=True)
                    actions["Select for moving and sorting"] = lambda app=app: context.remember(
                        app, "move-sort", selection)
                if destination and saved:
                    label = "Move and Sort here" if saved["mode"] == "move-sort" else "Sort here"
                    actions[label] = lambda app=app, saved=saved, root=root: context.launch(
                        root, app, mode=saved["mode"], selection=saved["sources"], destination=destination,
                        profile_job=True)
            elif selection:
                parents = {str(Path(path).parent) for path in selection}
                common_parent = next(iter(parents)) if len(parents) == 1 else None
                if common_parent and common_parent != "/":
                    actions["Compress Here"] = lambda app=app, root=root: context.launch(
                        root, app, mode="compress", paths=selection, destination=common_parent, profile_job=True)
                actions["Compress to…"] = lambda app=app, root=root: context.launch(
                    root, app, mode="compress", paths=selection, profile_job=True, pick_destination=True)
                if extractable:
                    if len(selection) == 1 and is_archive_path(selection[0]):
                        actions["Browse Archive"] = lambda app=app, root=root: context.launch(
                            root, app, mode="browse", paths=selection)
                    if common_parent and common_parent != "/":
                        actions["Extract here"] = lambda app=app, parent=common_parent, root=root: context.launch(
                            root, app, mode="extract", paths=selection, destination=parent, profile_job=True)
                    actions["Extract to…"] = lambda app=app, root=root: context.launch(
                        root, app, mode="extract", paths=selection, profile_job=True)
            actions["Open in app"] = lambda app=app, mode=mode, root=root: context.launch(
                root, app, mode=mode, paths=selection, destination=destination if not selection else None, full_window=True)
            menu = Nautilus.Menu()
            for label, action in actions.items():
                menu.append_item(self.item(scope, app, label, action))
            item = self.item(scope, app, settings.NAMES[app])
            item.set_submenu(menu)
            result.append(item)
        return result

    def get_file_items(self, files):
        return self.menus(files=files)

    def get_background_items(self, folder):
        return self.menus(folder=folder)
