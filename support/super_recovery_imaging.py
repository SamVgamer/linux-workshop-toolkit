"""Run the existing Rescue command from Super Recovery without a terminal."""

import os
from pathlib import Path
import signal
import subprocess
import tempfile

from image_recover import ANSI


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
        with tempfile.NamedTemporaryFile(prefix="imaging-", suffix=".log", dir=state, delete=False) as log:
            self.log = Path(log.name)
            # A new session and closed stdin prevent sudo from using a shell
            # terminal. The bundled askpass helper talks directly to sudo.
            self.child = subprocess.Popen([str(root / "tools/Rescue")], env=env,
                                          stdin=subprocess.DEVNULL, stdout=log,
                                          stderr=subprocess.STDOUT, start_new_session=True)
        self.interrupted = False

    def poll(self):
        return self.child.poll()

    def cancel(self):
        if self.child.poll() is not None or self.interrupted:
            return
        try:
            os.killpg(self.child.pid, signal.SIGINT)
        except ProcessLookupError:
            return
        self.interrupted = True

    def tail(self):
        with self.log.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - 16 * 1024))
            data = ANSI.sub(b"", stream.read(16 * 1024))
        return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").strip()
