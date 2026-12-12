"""Image-only PhotoRec carving with isolated output and read-only input."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import fcntl
import os
from pathlib import Path
import pty
import re
import select
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time

from file_transfer import dialog, graphical, select_folder
from load_tests import stop_group
from super_transfer import DIR_FLAGS, identity

PHOTOREC = "/usr/bin/photorec"
RESERVE = 512 * 1024**2
SCRIPT = "partition_none,options,keep_corrupted_file_no,paranoid,fileopt,everything,enable,wholespace,search"
ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[()][A-Za-z0-9]|[@-Z\\-_])")


def select_image():
    print("Recover — select a completed raw disk image, not the original drive.", flush=True)
    if graphical():
        p = subprocess.run(["zenity", "--file-selection", "--title=Disk image"],
                           capture_output=True, text=True)
        if p.returncode:
            return None
        return p.stdout.rstrip("\n") or None
    return input("Raw disk image: ").strip() or None


def file_identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def open_image(path):
    path = Path(path).resolve(strict=True)
    # Reject special files before opening, and recheck the opened object.
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Select a regular raw image file, never a physical device.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size < 512:
            raise ValueError("Select a nonempty raw disk image of at least one sector.")
        if file_identity(path.stat()) != file_identity(info):
            raise ValueError("Source image changed during selection.")
        # Don't silently treat compressed or virtual disk containers as raw.
        magic = os.pread(fd, 16, 0)
        if (magic.startswith((b"EVF\x09", b"EVF2", b"QFI\xfb", b"KDMV", b"\x1f\x8b",
                              b"PK\x03\x04", b"vhdxfile", b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd"))
                or os.pread(fd, 8, max(0, info.st_size-512)) == b"conectix"):
            raise ValueError("Compressed or virtual disk containers are not supported. Select a raw image.")
        return path, fd, file_identity(info)
    except BaseException:
        os.close(fd)
        raise


def available(path):
    space = os.statvfs(path)
    return space.f_bavail * space.f_frsize


@dataclass(frozen=True)
class RecoveryOutput:
    path: Path
    identity: tuple[int, int]

    @classmethod
    def inspect(cls, selected):
        path = Path(selected).resolve(strict=True)
        output = cls(path, identity(path.stat()))
        with output.open() as fd:
            return output, available(fd)

    @contextmanager
    def open(self):
        if not self.path.is_dir() or not os.access(self.path, os.W_OK | os.X_OK):
            raise ValueError("Choose a writable output directory.")
        fd = os.open(self.path, DIR_FLAGS)
        try:
            if identity(os.fstat(fd)) != self.identity:
                raise ValueError("Recovery output directory changed. Select it again.")
            if available(fd) < RESERVE:
                raise ValueError("Insufficient output space; reserve at least 512 MiB.")
            yield fd
        finally:
            os.close(fd)


def command(fd):
    # A separate argv item handles spaces without shell quoting. The fd points
    # to the already-open regular image, not a mutable user-supplied path.
    return [PHOTOREC, "/log", "/logname", "photorec.log", "/d", "recup_dir",
            "/cmd", f"/proc/self/fd/{fd}", SCRIPT]


def recovered_count(job):
    files = size = 0
    for directory in job.glob("recup_dir.*"):
        if directory.is_symlink() or not directory.is_dir():
            continue
        for parent, _, names in os.walk(directory, followlinks=False):
            for name in names:
                try:
                    info = (Path(parent) / name).lstat()
                    if stat.S_ISREG(info.st_mode):
                        files += 1
                        size += info.st_size
                except FileNotFoundError:
                    pass
    return files, size


def completed_marker(data):
    clean = ANSI.sub(b" ", data).replace(b"\r", b" ").replace(b"\n", b" ")
    return bool(re.search(rb"Recovery\s+completed|recovery\s+completed", clean, re.I))


class Recovery:
    def __init__(self, path, fd, expected, output):
        self.path, self.fd, self.expected, self.output = path, fd, expected, output
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.thread = None
        self.job = None
        self.elapsed = 0.
        self.reason = None
        self.code = None
        self.completed = False
        self.files = self.bytes = 0
        self.status = "Preparing recovery"

    def request_cancel(self, *_):
        self.cancel.set()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, name="lwt-photorec")
            self.thread.start()

    def verify_source(self):
        if (file_identity(os.fstat(self.fd)) != self.expected or
                file_identity(self.path.stat()) != self.expected):
            raise ValueError("Source image changed during recovery; stopped.")

    def run(self):
        start = time.monotonic()
        master = slave = None
        process = None
        tail = b""
        try:
            if self.cancel.is_set():
                self.reason = "Cancelled before start"
                return
            self.verify_source()
            prefix = time.strftime("Recovered-%Y%m%d-%H%M%S-")
            with self.output.open() as output_fd:
                created = Path(tempfile.mkdtemp(prefix=prefix, dir=f"/proc/self/fd/{output_fd}"))
                job_identity = identity(created.stat())
                job = self.output.path / created.name
                if identity(job.lstat()) != job_identity:
                    raise ValueError("Recovery output directory changed before PhotoRec started.")
                self.job = job
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 100, 0, 0))
            env = {**os.environ, "LC_ALL": "C", "TERM": "xterm",
                   "HOME": str(self.job), "XDG_CONFIG_HOME": str(self.job)}
            with (self.job / "terminal.log").open("wb") as transcript:
                process = subprocess.Popen(command(self.fd), cwd=self.job, env=env,
                                           stdin=slave, stdout=slave, stderr=slave,
                                           pass_fds=(self.fd,), start_new_session=True)
                os.close(slave)
                slave = None
                last_check = -5.
                while True:
                    self.elapsed = time.monotonic() - start
                    if self.cancel.is_set():
                        self.reason = "Cancelled; partial recovered files retained."
                        break
                    if self.elapsed-last_check >= 2:
                        self.verify_source()
                        if identity(self.job.lstat()) != job_identity:
                            raise ValueError("Recovery output directory changed.")
                        if available(self.job) < RESERVE:
                            self.reason = "Output free-space reserve reached; partial files retained."
                            break
                        last_check = self.elapsed
                    ready, _, _ = select.select([master], [], [], .2)
                    if ready:
                        try:
                            chunk = os.read(master, 65536)
                        except OSError as error:
                            if error.errno != errno.EIO:
                                raise
                            chunk = b""
                        if chunk:
                            transcript.write(chunk)
                            tail = (tail + chunk)[-32768:]
                            self.completed |= completed_marker(tail)
                            clean = ANSI.sub(b" ", tail).decode("utf-8", errors="replace")
                            # Report PhotoRec's own pass/sector text only when
                            # it can be recognised; otherwise use activity.
                            matches = re.findall(r"Pass\s+\d+\s*[-:]\s*Reading sector\s+\d+/\d+", clean, re.I)
                            self.status = matches[-1] if matches else "PhotoRec is scanning the image"
                            if re.search(r"not enough space|no space left|failed to create file", clean, re.I):
                                self.reason = "PhotoRec reported an output-space or file creation error."
                                break
                    if process.poll() is not None:
                        # Drain any terminal bytes that remained buffered at exit.
                        while select.select([master], [], [], 0)[0]:
                            try:
                                chunk = os.read(master, 65536)
                            except OSError as error:
                                if error.errno != errno.EIO:
                                    raise
                                break
                            if not chunk:
                                break
                            transcript.write(chunk)
                            tail = (tail + chunk)[-32768:]
                            self.completed |= completed_marker(tail)
                        self.code = process.returncode
                        break
            self.verify_source()
            if self.code not in (None, 0):
                self.reason = self.reason or f"PhotoRec exited with status {self.code}."
            if (self.job / "photorec.ses").exists():
                self.reason = self.reason or "PhotoRec left an unfinished recovery session."
            if not self.completed and not self.reason:
                self.status = "PhotoRec exited; review recovery log and files."
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.reason = str(error)
        finally:
            try:
                if process is not None:
                    stop_group(process)
                    self.code = process.wait()
            except (OSError, subprocess.SubprocessError) as error:
                self.reason = "PhotoRec shutdown could not be confirmed: " + str(error)
            for fd in (master, slave):
                if fd is not None:
                    os.close(fd)
            if self.job is not None:
                try:
                    self.files, self.bytes = recovered_count(self.job)
                except OSError as error:
                    self.reason = self.reason or "Unable to count recovered files: " + str(error)
            self.elapsed = time.monotonic()-start
            self.finished.set()


def progress_window(run):
    import gui_bridge as bridge
    if bridge.active():
        return bridge.monitor(run,"Recover files from image",lambda: {
            "detail":f"{run.elapsed:.0f}s elapsed\n{run.status}\nImage: {run.path}\nOutput: {run.job or run.output}"
                +("\nStopping…" if run.cancel.is_set() else "")})
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gio, GLib
    if not Gtk.init_check():
        raise RuntimeError("GTK display unavailable.")
    app = Gtk.Application(application_id="io.github.samvgamer.WorkshopRecover",
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title("Linux Workshop Toolkit — Recover")
        window.set_default_size(620, 300)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for setter in (outer.set_margin_top, outer.set_margin_bottom,
                       outer.set_margin_start, outer.set_margin_end):
            setter(20)
        title = Gtk.Label(label="Recover files from image", xalign=0)
        title.add_css_class("title-1")
        outer.append(title)
        outer.append(Gtk.Label(label=f"Image: {run.path}\nDestination: {run.output}",
                               xalign=0, wrap=True, selectable=True))
        progress = Gtk.ProgressBar()
        outer.append(progress)
        status = Gtk.Label(label="Preparing", xalign=0, wrap=True)
        outer.append(status)
        button = Gtk.Button(label="Cancel recovery")
        button.connect("clicked", run.request_cancel)
        outer.append(button)
        def close_requested(_):
            run.request_cancel()
            return True
        def tick():
            progress.pulse()
            status.set_text(f"{run.elapsed:.0f}s elapsed\n{run.status}"
                            + ("\nStopping…" if run.cancel.is_set() else ""))
            if run.finished.is_set():
                window.destroy()
                application.quit()
                return False
            return True
        window.connect("close-request", close_requested)
        window.set_child(outer)
        window.present()
        GLib.timeout_add(500, tick)
        GLib.idle_add(lambda: (run.start(), False)[1])
    app.connect("activate", activate)
    app.run([])


def main():
    parser = argparse.ArgumentParser(description="Carve files from a raw disk image with PhotoRec.")
    parser.parse_args()
    if os.geteuid() == 0:
        print("Run Recover as your normal user, not root.", file=sys.stderr)
        return 1
    os.umask(0o077)
    fd = None
    try:
        chosen = select_image()
        if chosen is None:
            return 0
        path, fd, expected = open_image(chosen)
        selected = select_folder("Recovery output", "Choose a writable folder for recovered files.")
        if selected is None:
            return 0
        output, free = RecoveryOutput.inspect(selected)
        warning = ("\nWARNING: available space is smaller than the image; recovery may stop early."
                   if free < expected[2]+RESERVE else "")
        if not dialog("question", "Confirm image recovery",
                      f"Image: {path}\nSize: {expected[2]/1024**3:.2f} GiB\n"
                      f"Output: {output.path}\nAvailable: {free/1024**3:.2f} GiB\n\n"
                      "Scan the entire raw image using PhotoRec. A new Recovered-* subfolder is created. "
                      "The original image is read-only input; never choose the original source drive as output. "
                      "File carving does not restore original filenames or folders. Encrypted and fragmented data may not recover."
                      + warning):
            return 0
        run = Recovery(path, fd, expected, output)
        previous = {}
        try:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                previous[sig] = signal.signal(sig, run.request_cancel)
            if graphical():
                try:
                    progress_window(run)
                except (ImportError, OSError, RuntimeError, ValueError) as error:
                    print("GUI unavailable: " + str(error), flush=True)
            run.start()
            while not run.finished.wait(2):
                print(f"{run.elapsed:.0f}s | {run.status}", flush=True)
        finally:
            if run.thread is not None:
                if not run.finished.is_set():
                    run.request_cancel()
                run.thread.join()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
        status = ("INCOMPLETE" if run.reason else "COMPLETED" if run.completed and run.code == 0
                  else "SCAN EXITED — REVIEW LOG")
        summary = (f"{status}\n\nRecovered files: {run.files:,}\n"
                   f"Recovered size: {run.bytes/1024**2:.2f} MiB\nElapsed: {run.elapsed:.1f}s\n"
                   f"Output: {run.job or 'No output created'}\n"
                   + (f"Reason: {run.reason}\n" if run.reason else "")
                   + "PhotoRec logs and partial results remain in the new recovery folder. "
                     "Inspect recovered files before using Sort. Do not execute unknown recovered programs.")
        print(summary, flush=True)
        if graphical():
            dialog("info" if not run.reason else "warning", "Recover — result", summary)
        return 0 if status == "COMPLETED" else 1
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("Recover: " + str(error), file=sys.stderr)
        if graphical():
            dialog("error", "Recover", str(error))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130
    finally:
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
