"""Run the existing Rescue command from Super Recovery without a terminal."""

import os
from pathlib import Path
import re
from shlex import quote
import signal
import stat
import subprocess
import tempfile

from image_recover import ANSI
from super_recovery import inspect_map


SYSTEM_SUDO = "/usr/bin/sudo"
SYSTEM_ZENITY = "/usr/bin/zenity"
PERCENT_RESCUED = re.compile(r"pct rescued:\s*([0-9]{1,3}(?:[.,][0-9]+)?)\s*%")


def imaging_progress(details):
    """Read the latest complete ddrescue sample from the cleaned log tail."""
    counters = ""
    sample = None
    for line in details.splitlines():
        line = line.strip()
        if line.startswith("rescued:"):
            counters = " ".join(line.split())
        elif match := PERCENT_RESCUED.match(line):
            percent = float(match[1].replace(",", "."))
            if 0 <= percent <= 100:
                sample = counters, percent
    return sample if sample is not None else (counters, None)


def default_output_directory():
    return Path.home() / "Recovery"


def prepare_shims(directory, output):
    initial_folder = quote(f"--filename={output}/")
    # Scope the explicit askpass option and destination wording to Rescue
    # launched from Super Recovery. All other dialog arguments pass through.
    programs = {
        "sudo": f'exec {quote(SYSTEM_SUDO)} -A "$@"',
        "zenity": f'''if [ "$#" -ge 3 ] && [ "$1" = --file-selection ] &&
    [ "$2" = --directory ] && [ "$3" = --title=Destination ]; then
    shift 3
    case "${{1:-}}" in
        --filename=*) shift ;;
    esac
    set -- --file-selection --directory '--title=Choose folder for disk image and mapfile' {initial_folder} "$@"
fi
exec {quote(SYSTEM_ZENITY)} "$@"''',
    }
    for name, script in programs.items():
        path = directory / name
        path.write_text("#!/bin/sh\n" + script + "\n", encoding="utf-8")
        path.chmod(0o700)


class Imaging:
    def __init__(self, root, state):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            raise ValueError("Imaging requires a graphical session.")
        helper = root / "assets/gui-bin/askpass"
        if not os.access(helper, os.X_OK):
            raise ValueError("The Toolkit's graphical authentication helper is unavailable.")
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        env = dict(os.environ, SUDO_ASKPASS=str(helper))
        for key in ("LWT_UI_SOCKET", "LWT_UI_TOKEN", "LWT_UI_SHIM"):
            env.pop(key, None)
        self.shims = tempfile.TemporaryDirectory(prefix="lwt-imaging-")
        try:
            output = default_output_directory()
            try:
                output.mkdir(mode=0o700, exist_ok=True)
            except OSError:
                # An unavailable default should not prevent choosing a different folder.
                output = Path.home()
            prepare_shims(Path(self.shims.name), output)
            env["PATH"] = self.shims.name + ":" + env.get("PATH", os.defpath)
            with tempfile.NamedTemporaryFile(prefix="imaging-", suffix=".log", dir=state, delete=False) as log:
                self.log = Path(log.name)
                self.child = subprocess.Popen([str(root / "tools/Rescue")], env=env,
                                              stdin=subprocess.DEVNULL, stdout=log,
                                              stderr=subprocess.STDOUT, start_new_session=True)
        except BaseException:
            self.shims.cleanup()
            raise
        self.interrupted = False

    def poll(self):
        code = self.child.poll()
        if code is not None:
            self.shims.cleanup()
        return code

    def cancel(self):
        if self.poll() is not None or self.interrupted:
            return
        try:
            os.killpg(self.child.pid, signal.SIGINT)
        except ProcessLookupError:
            return
        self.interrupted = True

    def completed_files(self):
        """Return the completed image and matching map reported by this Rescue run."""
        if self.interrupted or self.poll() != 0:
            return None
        try:
            if "Mapfile reports all blocks rescued." not in self.tail().splitlines():
                return None
            # Rescue prints both output paths before imaging. Progress can be
            # much longer than the small tail retained for the live display.
            with self.log.open("rb") as stream:
                header = stream.read(64 * 1024).splitlines()
            paths = []
            for prefix in (b"Image: ", b"Mapfile: "):
                entries = [line[len(prefix):] for line in header if line.startswith(prefix)]
                if len(entries) != 1:
                    return None
                paths.append(Path(entries[0].decode("utf-8")))
            image, mapfile = paths
            if not image.is_absolute() or image.suffix != ".img" or mapfile != image.with_suffix(".map"):
                return None
            info = image.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size < 512:
                return None
            inspect_map(mapfile, info.st_size)
            return image, mapfile
        except (OSError, ValueError):
            return None

    def tail(self):
        with self.log.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - 16 * 1024))
            data = ANSI.sub(b"", stream.read(16 * 1024))
        return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").strip()
