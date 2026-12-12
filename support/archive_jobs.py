"""Isolated archive jobs with bounded parallelism and a private stdin protocol."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import resource
import shutil
import stat
import signal
import subprocess
import sys
import threading
import time

from archive_backend import ArchiveError, FORMATS
import desktop_settings
import super_archive as archive
from super_transfer import Cancelled, DIR_FLAGS, fingerprint, identity

DEFAULTS = {"format": "zip", "level": 6, "threads": 4, "jobs": 2,
            "verify": True, "conflict": "keep_all"}
ROOT = Path(__file__).resolve().parent
MAX_JOB_MEMORY = 768 * 1024**2


def validated(values):
    if not isinstance(values, dict):
        raise ValueError("Invalid compression settings.")
    result = dict(DEFAULTS, **values)
    if (result["format"] not in FORMATS or result["conflict"] not in ("keep_all", "skip") or
            type(result["verify"]) is not bool or
            any(type(result[key]) is not int or not low <= result[key] <= high
                for key, low, high in (("level", 0, 9), ("threads", 1, 32), ("jobs", 1, 8)))):
        raise ValueError("Invalid compression settings.")
    return {key: result[key] for key in DEFAULTS}


def profile_path():
    return desktop_settings.config_path("super-compress-profiles")


def profiles():
    raw = desktop_settings.read_json(profile_path())
    result = {"Default": DEFAULTS.copy()}
    if isinstance(raw, dict):
        for key, values in raw.items():
            if valid_profile_name(key):
                try:
                    result[key] = validated(values)
                except (ValueError, TypeError):
                    continue
    return result


def valid_profile_name(name):
    return (isinstance(name, str) and name and name != "Default" and len(name) <= 64
            and not any(ord(ch) < 32 for ch in name))


def save_profile(name, values):
    name = name.strip()
    if not valid_profile_name(name):
        raise ValueError("Enter a profile name up to 64 characters. Default is reserved.")
    saved = profiles()
    if len(saved) >= 100 and name not in saved:
        raise ValueError("The profile limit is 99 named profiles.")
    saved[name] = validated(values)
    del saved["Default"]
    desktop_settings.write_json(profile_path(), saved)


def report(data):
    print(json.dumps(data, ensure_ascii=True), flush=True)


def run_job(job, checkpoint, progress, stage_ready):
    import desktop_context
    if job.get("source_records"):
        for record in job["source_records"]:
            desktop_context.checked(record)
    paths = [Path(path) for path in job["paths"]]
    operation = job["operation"]
    options = validated(job["options"])
    if operation == "compress":
        name = job["name"]
        if not name.strip() or "/" in name or "\\" in name or len(os.fsencode(name)) > 225:
            raise ValueError("Enter a short archive name without path separators.")
        target = desktop_context.checked(job["destination"], True)
        output, size = archive.create(paths, target, name, options, checkpoint,
                                      progress, job["destination"], stage_ready)
        return {"output": output, "compressed": size}
    password = job.get("password")
    if operation == "preview":
        expected = job["fingerprint"]
        if archive_fingerprint(paths[0], checkpoint) != expected:
            raise ArchiveError("The archive changed. Browse it again before previewing a member.")
        text = archive.preview_text(paths[0], job["member"], password, checkpoint, progress)
        if archive_fingerprint(paths[0], checkpoint) != expected:
            raise ArchiveError("The archive changed while previewing.")
        return {"preview": text}
    if operation in ("browse", "test"):
        expected = archive_fingerprint(paths[0], checkpoint) if operation == "browse" else None
        members = archive.inspect_archive(paths[0], password, checkpoint, progress, operation == "test")
        if operation == "test":
            return {"entries": len(members), "bytes": sum(item.size for item in members)}
        if archive_fingerprint(paths[0], checkpoint) != expected:
            raise ArchiveError("Archive changed while browsing.")
        return {"entries": len(members), "fingerprint": expected,
                "files_supported": len(expected) == 1 and not password,
                "members": [[item.parts, item.size, item.directory] for item in members]}
    target = desktop_context.checked(job["destination"], True)
    chosen = job.get("selected")
    if chosen is not None:
        if archive_fingerprint(paths[0], checkpoint) != job.get("fingerprint"):
            raise ArchiveError("The archive changed after browsing. Browse it again before extracting.")
        chosen = {tuple(parts) for parts in chosen}
        if not chosen:
            raise ValueError("Select at least one archive member.")
    output = archive.extract(paths[0], target, password, chosen, options["conflict"],
                             checkpoint, progress, job["destination"], stage_ready)
    return {"output": output}


def archive_fingerprint(path, checkpoint=lambda: None):
    return [[str(part), *fingerprint(part.lstat())] for part in archive.rar_volumes(path, checkpoint)]


def cleanup_stage(destination, stage):
    """Remove only the worker's identified scratch entry after an abrupt exit."""
    name, expected = stage
    if not isinstance(name, str) or "/" in name or not name.startswith((".lwt-extract-", ".lwt-archive-")):
        return
    try:
        fd = os.open(destination[0], DIR_FLAGS)
        try:
            if list(identity(os.fstat(fd))) != destination[1:]:
                return
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if list(identity(info)) != expected:
                return
            if stat.S_ISDIR(info.st_mode):
                shutil.rmtree(name, dir_fd=fd)
            elif stat.S_ISREG(info.st_mode):
                os.unlink(name, dir_fd=fd)
        finally:
            os.close(fd)
    except OSError:
        # Renamed destinations and already-published stages stay untouched.
        pass


def child():
    cancelled = False

    def request_cancel(_signum, _frame):
        nonlocal cancelled
        cancelled = True

    def checkpoint():
        if cancelled:
            raise Cancelled()

    signal.signal(signal.SIGINT, request_cancel)
    signal.signal(signal.SIGXCPU, request_cancel)
    resource.setrlimit(resource.RLIMIT_AS, (MAX_JOB_MEMORY, MAX_JOB_MEMORY))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # The OS also bounds backend work when a codec fails to return control.
    resource.setrlimit(resource.RLIMIT_CPU, (1800, 1801))
    job = {}
    last_update = 0
    started = time.monotonic()

    def progress(done, total):
        nonlocal last_update
        now = time.monotonic()
        if now - last_update >= 0.10 or done == total:
            report({"progress": [done, total]})
            last_update = now

    try:
        job = json.load(sys.stdin)
        report({"ready": True})
        result = run_job(job, checkpoint, progress,
                         lambda name, ident: report({"stage": [name, ident]}))
        result["elapsed"] = time.monotonic() - started
        report({"result": result})
    except Cancelled:
        report({"cancelled": True})
    except (ArchiveError, OSError, ValueError, RuntimeError, MemoryError) as error:
        message = str(error) or "Archive worker reached a resource limit."
        if job.get("password"):
            message = message.replace(job["password"], "[redacted]")
        report({"error": message})


class Batch:
    def __init__(self, jobs, threads, concurrency):
        self.jobs = jobs
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.lock = threading.Lock()
        self.progress = {}
        self.results = {}
        self.processes = {}
        self.limit = min(len(jobs), concurrency, threads)
        self.threads = max(1, threads // self.limit)
        self.start = time.monotonic()
        threading.Thread(target=self.run, daemon=True, name="lwt-archive-batch").start()

    def run(self):
        try:
            with ThreadPoolExecutor(max_workers=self.limit) as pool:
                list(pool.map(self.worker, enumerate(self.jobs)))
        finally:
            self.finished.set()

    def stop(self):
        self.cancelled.set()
        with self.lock:
            for process, ready in self.processes.values():
                if ready:
                    self.interrupt(process)

    @staticmethod
    def interrupt(process):
        try:
            process.send_signal(signal.SIGINT)
        except ProcessLookupError:
            pass

    def worker(self, indexed_job):
        index, raw_job = indexed_job
        result = {"cancelled": True}
        stage = None
        try:
            if self.cancelled.is_set():
                return
            job = dict(raw_job, options=dict(raw_job["options"], threads=self.threads))
            with subprocess.Popen([sys.executable, str(ROOT/"archive_jobs.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True) as process:
                with self.lock:
                    self.processes[index] = (process, False)
                process.stdin.write(json.dumps(job, ensure_ascii=True))
                process.stdin.close()
                result = {"error": "Archive backend exited unexpectedly or reached an operating-system limit."}
                for line in process.stdout:
                    update = json.loads(line)
                    with self.lock:
                        if update.get("ready"):
                            self.processes[index] = (process, True)
                            if self.cancelled.is_set():
                                self.interrupt(process)
                        elif "stage" in update:
                            stage = update["stage"]
                        elif "progress" in update:
                            self.progress[index] = update["progress"]
                        else:
                            result = update
                process.wait()
        except (OSError, ValueError) as error:
            result = {"error": "Could not run archive worker: " + str(error)}
        finally:
            if stage is not None and raw_job.get("destination"):
                cleanup_stage(raw_job["destination"], stage)
            with self.lock:
                self.processes.pop(index, None)
                self.results[index] = result
            # Clear password from the retained batch inputs when this job ends.
            raw_job.pop("password", None)

    def snapshot(self):
        with self.lock:
            return dict(self.progress), dict(self.results), time.monotonic() - self.start


if __name__ == "__main__":
    child()
