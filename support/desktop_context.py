"""Validated Nautilus requests and the separate Super selection clipboard."""
import os
from pathlib import Path
import stat
import subprocess
import time

from desktop_settings import COPY, SORT, COMPRESS, config_path, read_json, write_json
from super_transfer import identity

PROTOCOL = 2
MAX_SELECTION = 2048
MAX_REQUEST = 1024 * 1024
MAX_AGE = 86400
COMMANDS = {COPY: "SuperCopy", SORT: "SuperSort", COMPRESS: "SuperCompress"}
MODES = {COPY: ("copy", "move"), SORT: ("sort", "move-sort"), COMPRESS: ("compress", "extract", "browse")}


def snapshot(path, directory=False):
    path = Path(path)
    if not path.is_absolute() or path == Path("/"):
        raise ValueError("Choose a specific file or folder.")
    if path.is_symlink():
        raise ValueError("Symbolic links cannot be selected from Nautilus.")
    path = path.resolve(strict=True)
    info = path.stat()
    if not (stat.S_ISDIR(info.st_mode) or (not directory and stat.S_ISREG(info.st_mode))):
        raise ValueError("Selection must be an accessible file or folder.")
    return [str(path), *identity(info)]


def checked(record, directory=False):
    if not isinstance(record, list) or len(record) != 3 or not isinstance(record[0], str):
        raise ValueError("Invalid Nautilus selection.")
    if snapshot(record[0], directory) != record:
        raise ValueError("A Nautilus selection changed. Select it again.")
    return record[0]


def take(paths):
    if not 0 < len(paths) <= MAX_SELECTION:
        raise ValueError("Select between 1 and 2048 files or folders.")
    return list({tuple(record): record for path in paths if (record := snapshot(path))}.values())


def selection_path():
    return config_path("super-selection")


def remember(app, mode, paths):
    if app not in (COPY, SORT) or mode not in MODES[app]:
        raise ValueError("Invalid selection operation.")
    write_json(selection_path(), {"protocol": PROTOCOL, "app": app, "mode": mode, "sources": take(paths),
                                  "created": time.time()})


def recall(app):
    data = read_json(selection_path(), MAX_REQUEST)
    if (not isinstance(data, dict) or data.get("protocol") != PROTOCOL or data.get("app") != app or
            data.get("mode") not in MODES[app] or
            type(data.get("created")) not in (int, float) or
            not 0 <= time.time() - data["created"] <= MAX_AGE):
        return None
    return data


def load(app, path, release):
    path = Path(path)
    if path.parent != config_path("context").parent or not path.name.startswith(".context-"):
        raise ValueError("Invalid Nautilus request path.")
    data = read_json(path, MAX_REQUEST)
    path.unlink(missing_ok=True)
    if isinstance(data, dict) and (data.get("protocol") != PROTOCOL or data.get("release") != release):
        raise ValueError("Files is still using a different Toolkit version. Restart Files and select the sources again.")
    if (not isinstance(data, dict) or data.get("app") != app or data.get("mode") not in MODES[app]
            or not isinstance(data.get("sources"), list) or len(data["sources"]) > MAX_SELECTION):
        raise ValueError("Invalid Nautilus request.")
    validate(data)
    return data


def validate(data):
    paths = [checked(record) for record in data["sources"]]
    to = data.get("destination")
    return paths, checked(to, True) if to is not None else ""


def compact_window(request):
    return request is not None and request.get("full_window") is not True


def profile_path(app):
    return config_path(app + "-context-profile")


def job_profile(app, request, defaults=None):
    if not compact_window(request) or request.get("profile_job") is not True:
        return None
    profile = read_json(profile_path(app))
    if isinstance(profile, dict) and profile.get("enabled") is True:
        return profile
    return defaults


def destination_for_job(request, profile, sources, *, compress=False):
    """Explicit menu destinations take precedence over the saved profile."""
    if request.get("destination") is not None:
        return checked(request["destination"], True)
    if request.get("pick_destination") is True:
        return ""
    if profile["destination"]:
        return snapshot(profile["destination"], True)[0]
    if compress and profile["alongside"]:
        parents = {Path(path).parent for path in sources}
        if len(parents) == 1:
            return snapshot(parents.pop(), True)[0]
    return ""


def launch(root, app, *, mode, paths=(), destination=None, selection=None, quick=False,
           full_window=False, profile_job=False, pick_destination=False):
    import tempfile
    payload = {"protocol": PROTOCOL, "release": (root/"VERSION").read_text().strip(),
               "app": app, "mode": mode,
               "sources": selection if selection is not None else take(paths) if paths else [],
               "destination": snapshot(destination, True) if destination else None,
               "quick": quick is True, "full_window": full_window is True, "profile_job": profile_job is True,
               "pick_destination": pick_destination is True}
    validate(payload)
    parent = config_path("context").parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    for expired in parent.glob(".context-*"):
        if expired.lstat().st_mtime < time.time() - MAX_AGE:
            expired.unlink(missing_ok=True)
    fd, filename = tempfile.mkstemp(prefix=".context-", dir=parent)
    os.close(fd)
    path = Path(filename)
    try:
        write_json(path, payload)
        if path.stat().st_size > MAX_REQUEST:
            raise ValueError("Nautilus selection is too large.")
        subprocess.Popen(["/usr/bin/bash", str(root/"tools"/COMMANDS[app]),
                          "--context", filename], start_new_session=True)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
