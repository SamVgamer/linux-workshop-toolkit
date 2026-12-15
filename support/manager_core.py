"""Stage application revisions and activate them through one directory link."""

import ast
from contextlib import contextmanager, ExitStack, nullcontext
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

from manager_catalog import (
    APPLICATIONS, CHANNELS, CONTEXT_APPS, DEFAULT_APPS, channel_for,
    validate_release, version_key,
)
from manager_raid_helper import DEPENDENCIES as RAID_HELPER_DEPENDENCIES
from manager_raid_helper import build_package, compare_versions, debian_version, helper_status, install_package
from suite_layout import STORAGE_ICON, STORAGE_ICON_NAME

REPOSITORY = "https://github.com/SamVgamer/linux-workshop-toolkit.git"
MARKER = "Linux Toolkit Manager 1\n"
OLD_MARKER = "Linux Workshop Toolkit\n"
APP_ID = "io.github.samvgamer."
ICONS = {"manager": "applications-system-symbolic", "workshop": APP_ID + "WorkshopToolkit",
         **{key: APP_ID + app.entry for key, app in APPLICATIONS.items() if key.startswith("super-")}}
ENTRY_IDS = {**ICONS, "manager": APP_ID + "ToolkitManager", "storage-manager": APP_ID + "ToolkitStorageManager"}
SYMBOLIC_ICONS = {"manager": "applications-system-symbolic", "storage-manager": "drive-harddisk-symbolic",
                  "super-storage": "drive-harddisk-symbolic"}
MANAGER_KEYS = {"manager", "storage-manager"}
TOKEN = re.compile(r"[a-z0-9][a-z0-9_-]{0,89}")


def user_path(variable, fallback):
    path = Path(os.environ.get(variable) or Path.home() / fallback)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{variable} must be an absolute path.")
    return path


def regular(path):
    return stat.S_ISREG(path.lstat().st_mode)


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o022):
        raise ValueError(f"Unsafe managed directory: {path}")


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def registration_identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def write_atomic(path, data, mode=0o600, *, previous=None, create_only=False, staging=None):
    directory = staging if staging and staging.stat().st_dev == path.parent.stat().st_dev else path.parent
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            if previous is not None and registration_identity(path.lstat()) != registration_identity(previous):
                raise FileExistsError("Registration changed during installation.")
            if create_only:
                os.link(temporary, path)
            else:
                os.replace(temporary, path)
            sync_dir(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def write_json(path, data):
    write_atomic(path, json.dumps(data, sort_keys=True, indent=2).encode() + b"\n")


def read_json(path):
    if not regular(path) or path.stat().st_size > 1024 * 1024:
        raise ValueError(f"Invalid Toolkit metadata: {path.name}")
    return json.loads(path.read_bytes())


def atomic_link(path, destination):
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".links-") as directory:
        temporary = Path(directory) / "link"
        temporary.symlink_to(destination)
        os.replace(temporary, path)
        sync_dir(path.parent)


def checked_file(root, name):
    path = root / name
    if path.resolve(strict=True) != path or not regular(path) or path.stat().st_size > 16 * 1024**2:
        raise ValueError(f"Unsafe application file: {name}")
    return path


def file_digest(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("Application files must not contain symbolic links.")
        if path.is_dir():
            continue
        if not regular(path):
            raise ValueError("Application files must be regular files.")
        digest.update(str(path.relative_to(root)).encode() + b"\0")
        digest.update(bytes((path.stat().st_mode & 0o111,)))
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def metadata_path(key, name):
    return f"super-storage/{name}" if APPLICATIONS[key].stream == "storage" else name


def release_version(source, key):
    return checked_file(source, metadata_path(key, "VERSION")).read_text().strip()


def release(source, key, channel):
    version = release_version(source, key)
    validate_release(key, channel, version)
    major_minor = version_key(version)[:2]
    if major_minor == (1, 3) and APPLICATIONS[key].stream == "general":
        return version
    metadata = read_json(checked_file(source, metadata_path(key, "toolkit-release.json")))
    if metadata != {"schema": 1, "stream": APPLICATIONS[key].stream}:
        raise ValueError("Unsupported application release layout.")
    return version


def local_modules(source, pending):
    modules = set()
    available = {path.stem for path in (source / "support").glob("*.py")}
    pending = list(pending)
    while pending:
        name = pending.pop()
        if name in modules:
            continue
        path = checked_file(source, f"support/{name}.py")
        modules.add(name)
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                pending.extend(alias.name for alias in node.names if alias.name in available)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in available:
                pending.append(node.module)
    return {f"support/{name}.py" for name in modules}


def package_files(key, source, adapter):
    app = APPLICATIONS[key]
    commands = "manager-bin" if key in MANAGER_KEYS else "tools"
    files = {f"tools/{name}": (source, f"{commands}/{name}") for name in app.commands}
    extras = set(app.extra) | local_modules(source, app.modules)
    files["VERSION"] = (source, metadata_path(key, "VERSION"))
    if key not in SYMBOLIC_ICONS:
        extras.add(f"assets/{ICONS[key]}.svg")
    files.update({name: (source, name) for name in extras})
    if key == "manager":
        for name in ("tools/Tools", "support/launcher.py"):
            files["compat/" + name] = (source, name)
    # v1.3 Workshop can run in the modular layout using the v1.4 menu.
    if key == "workshop" and version_key((source / "VERSION").read_text().strip())[:2] == (1, 3):
        bridge = adapter / "compat" if (adapter / "compat").is_dir() else adapter
        for name in ("tools/Tools", "support/launcher.py"):
            files[name] = (bridge, name)
    return files


def package_installed(package):
    result = subprocess.run(["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Status}", package],
                            text=True, capture_output=True)
    return result.stdout == "installed"


def dependencies(packages, graphical=False):
    missing = [package for package in sorted(set(packages)) if not package_installed(package)]
    if missing:
        # Package names come only from the installed Manager's catalog.
        privilege = ["/usr/bin/pkexec", "--disable-internal-agent"] if graphical else ["/usr/bin/sudo", "--"]
        for operation in (["update"], ["install", "-y", *missing]):
            subprocess.run([*privilege, "/usr/bin/apt-get", *operation],
                           cwd="/", check=True)


def prepare_runtime(key, runtime):
    if key == "workshop":
        path = runtime / ".venv"
        subprocess.run(["/usr/bin/python3", "-m", "venv", str(path)], check=True)
        subprocess.run([str(path / "bin/python"), "-m", "pip", "install",
                        "--disable-pip-version-check", "organize-tool==3.4.0"], check=True)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for name in ("input", "output"):
                (base / name).mkdir()
            subprocess.run([str(path / "bin/organize"), "check", str(runtime / "config/organize.yaml")],
                           env={**os.environ, "RECOVERY_SOURCE": str(base / "input"),
                                "RECOVERY_OUTPUT": str(base / "output")}, check=True)


class Manager:
    def __init__(self, graphical=False, provision=None, prepare=None, *, stream="general"):
        if stream not in ("general", "storage"):
            raise ValueError("Unknown Toolkit stream.")
        self.stream = stream
        self.manager_key = "manager" if stream == "general" else "storage-manager"
        self.default_channel = "development" if stream == "general" else "storage-development"
        self.applications = {key: app for key, app in APPLICATIONS.items() if app.stream == stream}
        self.default_apps = DEFAULT_APPS if stream == "general" else ("super-storage",)
        self.data = user_path("XDG_DATA_HOME", ".local/share")
        self.root = self.data / "Linux-ToolKit"
        if stream == "storage":
            self.root /= "storage"
        self.legacy = self.data / "linux-workshop-toolkit"
        self.current = self.root / "current"
        self.retired = self.root / "legacy-files"
        self.bin = Path.home() / ".local/bin"
        self.graphical = graphical
        self.provision = provision or dependencies
        self.prepare = prepare or prepare_runtime
        self.warnings = []

    @contextmanager
    def locked(self):
        if os.getuid() == 0:
            raise ValueError("Run Linux Toolkit Manager as your normal user.")
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=False)
        except FileExistsError:
            pass
        private_dir(self.root)
        lock = self.root / ".lock"
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                raise ValueError("Unsafe Toolkit lock.")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            marker = self.root / ".lwt-managed"
            if not marker.exists():
                if set(self.root.iterdir()) != {lock}:
                    raise ValueError("Linux-ToolKit already exists and is not managed.")
                write_atomic(marker, MARKER.encode())
            elif not regular(marker) or marker.read_text() != MARKER:
                raise ValueError("Linux-ToolKit already exists and is not managed.")
            for name in ("apps", "views"):
                private_dir(self.root / name)
            self.warnings.clear()
            yield
        except BlockingIOError as error:
            raise ValueError("Another Toolkit Manager operation is running.") from error
        finally:
            os.close(fd)

    def legacy_version(self, directory=None):
        if self.stream == "storage":
            return None
        directory = self.legacy if directory is None else directory
        marker = directory / ".lwt-install"
        try:
            info = directory.lstat()
            if (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022
                    and regular(marker) and marker.read_text() == OLD_MARKER):
                version = checked_file(directory, "VERSION").read_text().strip()
                version_key(version)
                return version
        except (OSError, ValueError):
            pass
        return None

    def state(self):
        if not self.current.is_symlink():
            if self.current.exists():
                raise ValueError("Invalid Toolkit activation pointer.")
            return {"apps": {}, "history": {}, "default": self.default_channel}
        target = Path(os.readlink(self.current))
        if (len(target.parts) != 2 or target.parts[0] != "views"
                or not TOKEN.fullmatch(target.parts[1])):
            raise ValueError("Invalid Toolkit activation pointer.")
        state = read_json(self.root / target / "state.json")
        if (set(state) != {"apps", "history", "default"}
                or state["default"] not in CHANNELS or CHANNELS[state["default"]][0] != self.stream
                or not isinstance(state["apps"], dict) or not isinstance(state["history"], dict)):
            raise ValueError("Invalid Toolkit installation state.")
        for key, record in state["apps"].items():
            self.validate_record(key, record)
        for key, records in state["history"].items():
            if not isinstance(records, list):
                raise ValueError("Invalid Toolkit rollback history.")
            for record in records:
                self.validate_record(key, record)
        return state

    def validate_record(self, key, record):
        if (key not in self.applications or not isinstance(record, dict)
                or set(record) != {"revision", "version", "channel", "commit", "digest"}
                or not TOKEN.fullmatch(record["revision"])
                or not re.fullmatch(r"[0-9a-f]{64}", record["digest"])
                or not re.fullmatch(r"[0-9a-f]{40}|local", record["commit"])):
            raise ValueError("Invalid application revision.")
        validate_release(key, record["channel"], record["version"])

    def revision(self, key, record):
        self.validate_record(key, record)
        parent = self.root / "apps" / key
        path = parent / record["revision"]
        if path.resolve(strict=True) != path or not path.is_dir() or not regular(path / "ready"):
            raise ValueError(f"Missing or invalid revision for {APPLICATIONS[key].name}.")
        return path

    def new_revision(self, key, source, channel, version, commit, *, cached=None, archived=False):
        parent = self.root / "apps" / key
        private_dir(parent)
        revision = Path(tempfile.mkdtemp(dir=parent, prefix="rev-"))
        cache, runtime = revision / "package", revision / "runtime"
        try:
            if cached is None:
                cache.mkdir()
                adapter = Path(__file__).resolve().parent.parent
                for name, (base, source_name) in package_files(key, source, adapter).items():
                    origin = checked_file(base, source_name)
                    target = cache / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(origin, target)
                    target.chmod(0o700 if name.startswith(("tools/", "assets/gui-bin/")) else 0o600)
            else:
                shutil.copytree(cached, cache)
            digest = file_digest(cache)
            shutil.copytree(cache, runtime)
            if not archived:
                self.prepare(key, runtime)
            for directory, _, files in os.walk(revision):
                for name in files:
                    path = Path(directory) / name
                    if not path.is_symlink():
                        with path.open("rb") as handle:
                            os.fsync(handle.fileno())
                sync_dir(Path(directory))
            write_atomic(revision / "ready", b"1\n")
            sync_dir(parent)
            return {"revision": revision.name, "version": version, "channel": channel,
                    "commit": commit, "digest": digest}
        except BaseException:
            shutil.rmtree(revision)
            raise

    @staticmethod
    def remember(state, key, record):
        old = state["apps"].get(key)
        if old and old != record:
            history = state["history"].setdefault(key, [])
            state["history"][key] = [old, *[item for item in history if item != record and item != old]]
        state["apps"][key] = record

    def activate(self, state):
        view = Path(tempfile.mkdtemp(dir=self.root / "views", prefix="view-"))
        (view / "apps").mkdir()
        (view / "tools").mkdir()
        for key, record in state["apps"].items():
            target = self.revision(key, record) / "runtime"
            (view / "apps" / key).symlink_to(target)
            for command in APPLICATIONS[key].commands:
                (view / "tools" / command).symlink_to(f"../apps/{key}/tools/{command}")
        write_json(view / "state.json", state)
        for name in ("apps", "tools"):
            sync_dir(view / name)
        sync_dir(self.root / "views")
        atomic_link(self.current, view.relative_to(self.root))
        self.integrate(state, refresh_desktop=True)
        self.finish_migration(state)

    def owned_link(self, path, command):
        if not path.is_symlink():
            return False
        old = self.legacy_version() is not None and os.readlink(path) == str(self.legacy / "tools" / command)
        return old or os.readlink(path) == str(self.current / "tools" / command)

    def registration(self, path, data, marker, legacy_marker, *, desktop=False, refresh=False):
        try:
            previous = path.lstat()
        except FileNotFoundError:
            previous = None
        try:
            if previous is not None:
                owned = False
                if stat.S_ISREG(previous.st_mode) and previous.st_size <= 1024 * 1024:
                    existing = path.read_text()
                    lines = existing.splitlines()
                    marked = marker.startswith("#") or "X-LWT-Managed=true" in lines
                    owned = marked and (marker in lines or
                                        (legacy_marker in lines and self.legacy_version() is not None))
                if not owned:
                    if data is not None:
                        self.warnings.append(f"Kept unrelated registration {path.name}.")
                    return
                if data == existing and not refresh:
                    return
            if data is None and previous is not None and registration_identity(path.lstat()) == registration_identity(previous):
                path.unlink()
            elif data is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                # Publish only the finished file into the watched applications
                # directory. A temporary file there can wake app monitors early.
                write_atomic(path, data.encode(), 0o644, previous=previous, create_only=previous is None,
                             staging=self.root if desktop else None)
        except (OSError, UnicodeError) as error:
            self.warnings.append(f"Could not update {path.name}: {error}")

    def desktop_command(self, key):
        app = APPLICATIONS[key]
        path = self.current / "tools" / app.entry
        return ["/usr/bin/bash", str(path), *(["--gui"] if key == "workshop" else [])]

    def desktop_exec(self, key):
        interpreter, target, *arguments = self.desktop_command(key)
        quoted = target.replace("%", "%%")
        quoted = "".join("\\" + ch if ch in '\\`"$' else ch for ch in quoted)
        quoted = quoted.replace("\\", "\\\\")
        return " ".join([interpreter, '"' + quoted + '"', *arguments])

    def launch(self, key, *, stderr=None):
        state = self.state()
        if key not in state["apps"]:
            raise ValueError(f"{APPLICATIONS[key].name} is not installed.")
        if self.legacy_version() and self.legacy_running(key):
            raise ValueError(f"Close the older {APPLICATIONS[key].name} window, then click Open again.")
        argv = self.desktop_command(key)
        if not Path(argv[1]).is_file():
            raise ValueError(f"Repair {APPLICATIONS[key].name} before opening it.")
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stderr=stderr, start_new_session=True)

    def integrate(self, state, *, refresh_desktop=False):
        self.bin.mkdir(parents=True, exist_ok=True)
        storage_icon = None
        if "super-storage" in state["apps"]:
            try:
                directory = self.root / "icons"
                private_dir(directory)
                icon_path = directory / f"{STORAGE_ICON_NAME}.svg"
                if not icon_path.exists() or not regular(icon_path) or icon_path.read_bytes() != STORAGE_ICON:
                    write_atomic(icon_path, STORAGE_ICON)
                storage_icon = str(icon_path)
            except (OSError, ValueError) as error:
                self.warnings.append(f"Could not install the Super Storage icon: {error}")
        refresh_entry = None
        refresh_key = "workshop" if "workshop" in state["apps"] else self.manager_key
        for key, app in self.applications.items():
            for command in app.commands:
                path = self.bin / command
                if self.owned_link(path, command):
                    if key not in state["apps"]:
                        path.unlink()
                    elif os.readlink(path) != str(self.current / "tools" / command):
                        atomic_link(path, self.current / "tools" / command)
                elif key in state["apps"]:
                    try:
                        path.symlink_to(self.current / "tools" / command)
                    except FileExistsError:
                        self.warnings.append(f"Kept unrelated command {command}.")
            marker = f"X-LWT-InstallRoot={self.root}"
            old = f"X-LWT-InstallRoot={self.legacy}"
            target = self.current / "tools" / app.entry
            raw_target = str(target)
            if any(ch in raw_target for ch in "\n\r\0"):
                self.warnings.append("Install path cannot be represented in a desktop entry.")
                continue
            desktop = self.data / "applications" / f"{ENTRY_IDS[key]}.desktop"
            icon = SYMBOLIC_ICONS.get(key)
            if key == "super-storage" and storage_icon:
                icon = storage_icon
            if icon is None:
                icon = str(self.current / "apps" / key / "assets" / f"{ICONS[key]}.svg")
            data = (f"[Desktop Entry]\nType=Application\nName={app.name}\nExec={self.desktop_exec(key)}\n"
                    f"TryExec={target}\nIcon={icon}\nTerminal=false\nCategories=System;Utility;\n"
                    f"StartupNotify=true\nStartupWMClass={ENTRY_IDS[key]}\nX-LWT-Managed=true\n{marker}\n")
            if key in state["apps"]:
                self.registration(desktop, data, marker, old, desktop=True)
                if key == refresh_key:
                    refresh_entry = (desktop, data, marker, old)
            else:
                self.registration(desktop, None, marker, old, desktop=True)
        if self.stream == "general":
            provider = self.data / "nautilus-python/extensions/lwt_nautilus.py"
            marker = "# X-LWT-Managed: " + ascii(str(self.root))
            old = "# X-LWT-Managed: " + ascii(str(self.legacy))
            data = None
            if CONTEXT_APPS.intersection(state["apps"]) and "manager" in state["apps"]:
                source = self.current / "apps/manager/assets/lwt_nautilus.py"
                data = marker + "\n" + source.read_text()
            self.registration(provider, data, marker, old)
        if refresh_desktop and refresh_entry:
            # Wake menu watchers after the complete set of shortcuts is ready.
            self.registration(*refresh_entry, desktop=True, refresh=True)

    def legacy_running(self, key=None):
        root = os.fsencode(self.legacy)
        if key is not None:
            app = APPLICATIONS[key]
            paths = [self.legacy / "tools" / app.entry,
                     self.legacy / "support" / (app.modules[0] + ".py")]
            expected = {os.fsencode(path) for path in paths}
        for process in Path("/proc").iterdir():
            if not process.name.isdecimal():
                continue
            try:
                with (process / "cmdline").open("rb") as stream:
                    args = stream.read(1024 * 1024).split(b"\0")
                if key is not None:
                    if expected.intersection(args):
                        return True
                    continue
                if any(arg == root or arg.startswith(root + b"/") for arg in args):
                    return True
                for name in ("cwd", "exe"):
                    target = os.fsencode(os.readlink(process / name))
                    if target == root or target.startswith(root + b"/"):
                        return True
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
        return False

    def legacy_packages(self, state, version):
        """Require a checked rollback copy for each retired application."""
        packages = []
        for key in DEFAULT_APPS:
            records = [state["apps"][key], *state["history"].get(key, [])]
            candidate = next((record for record in records if record["version"] == version
                              and record["commit"] == "local"), None)
            if candidate is None:
                return []
            cache = self.revision(key, candidate) / "package"
            if file_digest(cache) != candidate["digest"]:
                return []
            packages.append(cache)
        return packages

    def legacy_shortcuts_replaced(self):
        for key in ("manager", *DEFAULT_APPS):
            app = APPLICATIONS[key]
            desktop = self.data / "applications" / f"{ENTRY_IDS[key]}.desktop"
            target = self.current / "tools" / app.entry
            if not regular(desktop) or not target.is_file():
                return False
            entry = desktop.read_text().splitlines()
            if not {f"TryExec={target}", f"Exec={self.desktop_exec(key)}",
                    f"X-LWT-InstallRoot={self.root}"}.issubset(entry):
                return False
            if not all((self.current / "tools" / command).is_file() for command in app.commands):
                return False
            if any((self.bin / command).is_symlink() and
                   (self.bin / command).resolve().is_relative_to(self.legacy) for command in app.commands):
                return False
        provider = self.data / "nautilus-python/extensions/lwt_nautilus.py"
        return regular(provider) and provider.read_bytes().startswith(
            ("# X-LWT-Managed: " + ascii(str(self.root)) + "\n").encode())

    def remove_legacy_duplicates(self, packages):
        directories = set()
        for cache in packages:
            for copy in cache.rglob("*"):
                if copy.is_dir() or copy.name == "VERSION":
                    continue
                relative = copy.relative_to(cache)
                for base in (self.retired, self.retired / "source"):
                    path = base / relative
                    try:
                        saved = checked_file(base, str(relative))
                    except (OSError, ValueError):
                        continue
                    if saved.stat().st_nlink != 1 or saved.read_bytes() != copy.read_bytes():
                        continue
                    saved.unlink()
                    directories.update(folder for folder in saved.parents
                                       if folder != self.retired and folder.is_relative_to(self.retired))
        for directory in sorted(directories, key=lambda path: len(path.parts), reverse=True):
            if not any(directory.iterdir()):
                directory.rmdir()

    def finish_migration(self, state):
        if not set(DEFAULT_APPS).union({"manager"}).issubset(state["apps"]):
            return
        version = self.legacy_version()
        retired_version = None if (self.retired / ".migration-complete").is_file() else self.legacy_version(self.retired)
        if not version and not retired_version:
            return
        try:
            packages = self.legacy_packages(state, version or retired_version)
            if not packages:
                self.warnings.append("Legacy installation kept because its rollback copies could not be verified.")
                return
            if version:
                if self.retired.exists() or self.retired.is_symlink() or not self.legacy_shortcuts_replaced():
                    self.warnings.append("Legacy installation kept because its shortcuts or destination need attention.")
                    return
                if self.legacy_running():
                    self.warnings.append("Close the old Workshop window and reopen Toolkit Manager to finish migration.")
                    return
                self.legacy.rename(self.retired)
                sync_dir(self.data)
                sync_dir(self.root)
            self.remove_legacy_duplicates(packages)
            write_atomic(self.retired / ".migration-complete", b"1\n")
        except (OSError, ValueError) as error:
            self.warnings.append(f"Could not finish legacy cleanup: {error}")

    def bootstrap(self, source, selected=None):
        source = source.resolve(strict=True)
        explicit = selected is not None
        selected = tuple(selected) if explicit else self.default_apps
        if any(key not in self.applications for key in selected):
            raise ValueError("Application belongs to a different Toolkit stream.")
        version_channel = channel_for(release_version(source, self.manager_key))
        channel = version_channel if self.stream == "general" else {
            "development": "storage-development", "beta": "storage-beta",
        }.get(version_channel)
        if channel is None:
            raise ValueError("Unsupported Storage channel.")
        with self.locked():
            state = self.state()
            if state["apps"]:
                keys = (self.manager_key, *selected) if explicit else (self.manager_key,)
            else:
                keys = (self.manager_key, *selected)
                state["default"] = channel
                self.archive_legacy(state, selected)
            plan = [(key, source, channel, release(source, key, channel), "local") for key in dict.fromkeys(keys)]
            self.apply(state, plan)

    def archive_legacy(self, state, selected):
        version = self.legacy_version()
        source = self.legacy / "source"
        if not version or version_key(version)[:2] != (1, 3) or not (source / "VERSION").is_file():
            return
        channel = channel_for(version)
        for key in selected:
            if APPLICATIONS[key].stream != "general" or not (source / "tools" / APPLICATIONS[key].entry).is_file():
                continue
            if release(source, key, channel) != version:
                raise ValueError("The legacy repair package version differs from its installation.")
            record = self.new_revision(key, source, channel, version, "local", archived=True)
            state["history"][key] = [record]

    @contextmanager
    def fetch(self, channel, *, timeout=180):
        _, branch, _, _ = CHANNELS[channel]
        with tempfile.TemporaryDirectory(prefix="lwt-release-") as directory:
            base = Path(directory)
            repo = base / "git"
            clean = {key: value for key, value in os.environ.items()
                     if not key.startswith("GIT_") and key not in {"LD_PRELOAD", "LD_LIBRARY_PATH"}}
            clean.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null",
                         GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/bin/false")
            result = subprocess.run(
                ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "clone", "--depth", "1",
                 "--single-branch", "--branch", branch, "--", REPOSITORY, str(repo)],
                env=clean, timeout=timeout, capture_output=True, text=True)
            if result.returncode:
                raise ValueError(f"{CHANNELS[channel][2]} has no available release or could not be reached.")
            commit = subprocess.check_output(["/usr/bin/git", "-C", str(repo), "rev-parse", "HEAD"],
                                             env=clean, timeout=10, text=True).strip()
            if not re.fullmatch(r"[0-9a-f]{40}", commit):
                raise ValueError("Invalid Toolkit release commit.")
            yield repo, commit

    def apply(self, state, plan):
        if plan:
            packages = {package for key, *_ in plan for package in APPLICATIONS[key].packages}
            self.provision(packages, self.graphical)
            for key, source, channel, version, commit in plan:
                old = state["apps"].get(key)
                refreshing = not old or commit == "local" or old["commit"] != commit or old["channel"] != channel
                if refreshing:
                    record = self.new_revision(key, source, channel, version, commit)
                    self.remember(state, key, record)
        self.activate(state)

    def startup_update_check(self):
        """Reserve one automatic check window before contacting release servers."""
        if os.environ.get("LWT_NO_UPDATE_CHECK") == "1":
            return None
        with self.locked():
            attempt = self.root / "manager-startup-check"
            if attempt.exists() and 0 <= time.time() - attempt.stat().st_mtime < 24 * 60 * 60:
                return None
            write_atomic(attempt, b"1\n")
        return self.change(None, apply=False, fetch_timeout=15)

    def manage_raid_helper(self):
        if self.stream != "storage":
            raise ValueError("Manage the RAID helper from Storage Manager.")
        with self.locked():
            return self._manage_raid_helper(self.state())

    def _manage_raid_helper(self, state):
        with tempfile.TemporaryDirectory(prefix="lwt-raid-package-") as directory:
            if "storage-manager" not in state["apps"]:
                raise ValueError("Install Storage Manager before installing its RAID helper.")
            channel = state["apps"].get("super-storage", state["apps"]["storage-manager"])["channel"]
            with self.fetch(channel) as (source, _):
                version = debian_version(release(source, "storage-manager", channel))
                if compare_versions(version, "lt", "0.2.6~alpha"):
                    raise ValueError("The selected Storage release does not provide a RAID helper.")
                status, installed = helper_status()
                if installed and compare_versions(installed, "gt", version):
                    return f"Installed RAID helper {installed} is newer than {version}."
                dependencies = (*RAID_HELPER_DEPENDENCIES, "e2fsprogs") if compare_versions(
                    version, "ge", "0.4.0~alpha") else RAID_HELPER_DEPENDENCIES
                self.provision(dependencies, self.graphical)
                if status == "installed" and installed == version:
                    return f"RAID helper {installed} is already installed."
                package = build_package(source, release_version(source, "storage-manager"), Path(directory))
                install_package(package, self.graphical)
                if helper_status() != ("installed", version):
                    raise OSError("The RAID helper package did not finish installing. Check the system package status.")
                return f"RAID helper {version} installed."

    def install_openzfs_tools(self):
        if self.stream != "storage":
            raise ValueError("Install OpenZFS tools from Storage Manager.")
        with self.locked():
            if "storage-manager" not in self.state()["apps"]:
                raise ValueError("Install Storage Manager first.")
            self.provision(("zfsutils-linux",), self.graphical)

    def update_all(self, *, default=None, confirm=None):
        with self.locked():
            state = self.state()
            storage = self.stream == "storage" and "storage-manager" in state["apps"]
            raid = storage and helper_status()[0] == "installed"
            zfs = storage and package_installed("zfsutils-linux")
            tools = tuple(name for installed, name in ((raid, "RAID helper"), (zfs, "OpenZFS tools")) if installed)
            approved = False

            def approve(preview):
                nonlocal approved
                approved = confirm is None or confirm(preview, tools)
                return approved

            changes = self._change(None, state=state, default=default, apply=True,
                                   confirm=approve, fetch_timeout=180)
            if not approved:
                return ""
            messages = ["Application updates applied." if changes else "Applications are up to date."]
            errors = []

            def run_tool(name, operation):
                try:
                    messages.append(operation())
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    errors.append(f"{name} update failed. {error}")

            if storage and "super-storage" in state["apps"] and not package_installed("udisks2"):
                run_tool("UDisks", lambda: self.provision(("udisks2",), self.graphical) or "UDisks installed.")
            if raid:
                run_tool("RAID helper", lambda: self._manage_raid_helper(state)
                         if helper_status()[0] == "installed" else "RAID helper is no longer installed.")
            if zfs:
                run_tool("OpenZFS tools", self._update_openzfs_tools)
            if errors:
                raise OSError("\n".join((*messages, *errors, *self.warnings)))
            return "\n".join((*messages, *self.warnings))

    def _update_openzfs_tools(self):
        if not package_installed("zfsutils-linux"):
            return "OpenZFS tools are no longer installed."
        privilege = ["/usr/bin/pkexec", "--disable-internal-agent"] if self.graphical else ["/usr/bin/sudo", "--"]
        for operation in (["update"], ["install", "-y", "--only-upgrade", "--no-remove", "zfsutils-linux"]):
            result = subprocess.run([*privilege, "/usr/bin/apt-get", *operation],
                                    cwd="/", capture_output=True, text=True)
            if result.returncode:
                raise OSError(result.stderr.strip() or "Package manager or authentication failed.")
        return "OpenZFS tools are up to date."

    def change(self, requests, *, default=None, apply=True, confirm=None, fetch_timeout=180):
        # Read-only checks can keep using the captured view while an update
        # activates a newer one. They do not need to hold the mutation lock.
        with self.locked() if apply else nullcontext():
            return self._change(requests, state=self.state(), default=default, apply=apply,
                                confirm=confirm, fetch_timeout=fetch_timeout)

    def _change(self, requests, *, state, default, apply, confirm, fetch_timeout):
        with ExitStack() as stack:
            if requests is None:
                requests = {key: (default if default and APPLICATIONS[key].stream == self.stream else None)
                            for key in state["apps"]}
            if any(key not in self.applications for key in requests):
                raise ValueError("Application belongs to a different Toolkit stream.")
            if default and CHANNELS[default][0] != self.stream:
                raise ValueError("Channel belongs to a different Toolkit stream.")
            plan, previews, sources = [], {}, {}
            for key, desired in requests.items():
                app = APPLICATIONS[key]
                channel = desired or state["apps"].get(key, {}).get("channel", state["default"])
                if not app.available or CHANNELS[channel][0] != app.stream:
                    raise ValueError(f"{app.name} is unavailable on {CHANNELS[channel][2]}.")
                if channel not in sources:
                    sources[channel] = stack.enter_context(self.fetch(channel, timeout=fetch_timeout))
                source, commit = sources[channel]
                version = release_version(source, key)
                # An older stable release predates Manager. Keep the current
                # Manager while moving the selected general apps.
                if key == "manager" and default and version_key(version)[:3] < app.since:
                    continue
                release(source, key, channel)
                old = state["apps"].get(key)
                if old and old["channel"] == channel and version_key(version) < version_key(old["version"]):
                    continue
                if not old or (old["commit"], old["channel"]) != (commit, channel):
                    plan.append((key, source, channel, version, commit))
                    previews[key] = version
            if apply and (confirm is None or confirm(previews)):
                switch = default and default != state["default"]
                if default:
                    state["default"] = default
                if plan or switch:
                    self.apply(state, plan)
                else:
                    self.integrate(state, refresh_desktop=True)
            return previews

    def restore(self, keys=None, *, rollback=False):
        with self.locked():
            state = self.state()
            if keys is None:
                keys = tuple(state["apps"])
            plan = []
            for key in keys:
                if key not in state["apps"]:
                    raise ValueError(f"{APPLICATIONS[key].name} is not installed.")
                history = state["history"].get(key, [])
                if rollback and not history:
                    raise ValueError("No compatible previous revision is available.")
                old = history[0] if rollback else state["apps"][key]
                cache = self.revision(key, old) / "package"
                if file_digest(cache) != old["digest"]:
                    raise ValueError("Cached application files did not pass integrity checks.")
                plan.append((key, old, cache))
            self.provision({pkg for key, _, _ in plan for pkg in APPLICATIONS[key].packages}, self.graphical)
            for key, old, cache in plan:
                repaired = self.new_revision(key, None, old["channel"], old["version"], old["commit"], cached=cache)
                if rollback:
                    state["history"][key].remove(old)
                    self.remember(state, key, repaired)
                else:
                    state["apps"][key] = repaired
            self.activate(state)

    def reconcile(self, *, refresh_desktop=False):
        if self.current.is_symlink():
            with self.locked():
                state = self.state()
                self.integrate(state, refresh_desktop=refresh_desktop)
                self.finish_migration(state)

    def remove(self, key=None):
        with self.locked():
            state = self.state()
            if key == self.manager_key:
                raise ValueError("Use uninstall-all to remove the Manager with its applications.")
            if key is None:
                state["apps"].clear()
            elif state["apps"].pop(key, None) is None:
                raise ValueError("Application is not installed.")
            self.activate(state)
