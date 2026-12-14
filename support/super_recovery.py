"""Standalone image recovery workflows and reviewed output preparation."""

from collections import deque
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
import os
from pathlib import Path
import stat
import tempfile
import threading
import time

from desktop_settings import config_path, read_json, write_json
from disk_clone import map_complete
from image_recover import ANSI, RESERVE, Recovery, available, file_identity, open_image
import sort_rules
from super_transfer import DIR_FLAGS, Cancelled, Transfer, build_plan, identity, mount_id


@dataclass(frozen=True)
class RecoveryOutput:
    path: Path
    identity: tuple[int, int]

    @classmethod
    def inspect(cls, selected):
        path = Path(selected).resolve(strict=True)
        output = cls(path, identity(path.stat()))
        with output._checked_directory() as (_, free):
            return output, free

    @contextmanager
    def _checked_directory(self):
        if not self.path.is_dir() or not os.access(self.path, os.W_OK | os.X_OK):
            raise ValueError("Choose a writable output directory.")
        fd = os.open(self.path, DIR_FLAGS)
        try:
            if identity(os.fstat(fd)) != self.identity:
                raise ValueError("Recovery output directory changed. Select it again.")
            free = available(fd)
            if free < RESERVE:
                raise ValueError("Insufficient output space; reserve at least 512 MiB.")
            yield fd, free
        finally:
            os.close(fd)

    def create_job(self):
        prefix = time.strftime("Recovered-%Y%m%d-%H%M%S-")
        with self._checked_directory() as (fd, _):
            try:
                os.mkdir("Recovery jobs", mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            group = self.path / "Recovery jobs"
            group_fd = os.open(group.name, DIR_FLAGS, dir_fd=fd)
            try:
                expected = identity(os.fstat(group_fd))
                if identity(group.lstat()) != expected or mount_id(group_fd) != mount_id(fd):
                    raise ValueError("The recovery jobs folder changed or is on a different mount.")
                created = Path(tempfile.mkdtemp(prefix=prefix, dir=f"/proc/self/fd/{group_fd}"))
                job = group / created.name
                if identity(job.lstat()) != identity(created.stat()):
                    raise ValueError("Recovery output directory changed before the job started.")
                return job
            finally:
                os.close(group_fd)


@dataclass(frozen=True)
class Profile:
    method: str = "standard"
    organization: str = "copy"
    sort_profile: str = ""
    recursive: bool = True
    workers: int = 4

    def __post_init__(self):
        if (self.method not in ("standard", "deep")
                or self.organization not in ("copy", "sort")
                or not isinstance(self.sort_profile, str)
                or type(self.recursive) is not bool
                or type(self.workers) is not int or not 1 <= self.workers <= 32
                or (self.organization == "sort" and not self.sort_profile)):
            raise ValueError("Invalid recovery profile.")


def profiles():
    stored = read_json(config_path("super-recovery-profiles"))
    result = {}
    if isinstance(stored, dict):
        for name, fields in stored.items():
            try:
                result[name] = Profile(**fields)
            except (TypeError, ValueError):
                continue
    return result


def save_profile(name, profile):
    name = name.strip()
    if not name or name.casefold() == "custom" or len(name) > 64 or any(ord(char) < 32 for char in name):
        raise ValueError("Enter a profile name up to 64 characters.")
    saved = profiles()
    if name not in saved and len(saved) >= 50:
        raise ValueError("The recovery profile limit is 50.")
    saved[name] = profile
    write_json(config_path("super-recovery-profiles"), {key: asdict(value) for key, value in saved.items()})
    return name


@dataclass(frozen=True)
class Plan:
    image: Path
    expected: tuple
    output: RecoveryOutput
    free: int
    mapfile: Path | None
    map_expected: tuple | None
    profile: Profile
    rules: sort_rules.Profile | None


def inspect_map(path, size):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 32 * 1024**2:
            raise ValueError("Select a regular ddrescue mapfile smaller than 32 MiB.")
        if not map_complete(Path(f"/proc/self/fd/{fd}"), size):
            raise ValueError("The mapfile does not report a complete rescue of this image size.")
        expected = file_identity(info)
        if file_identity(path.lstat()) != expected:
            raise ValueError("The mapfile changed. Review the recovery again.")
        return expected
    finally:
        os.close(fd)


def review(image, destination, selected_map, profile):
    path, fd, expected = open_image(image)
    os.close(fd)
    output, free = RecoveryOutput.inspect(destination)
    mapfile = Path(selected_map).resolve(strict=True) if selected_map else None
    map_expected = inspect_map(mapfile, expected[2]) if mapfile else None
    rules = None
    if profile.organization == "sort":
        choices = [sort_rules.DEFAULT, *sort_rules.load_profiles()]
        rules = next((rule for rule in choices if rule.name == profile.sort_profile), None)
        if rules is None:
            raise ValueError("The selected Super Sort profile is unavailable.")
    return Plan(path, expected, output, free, mapfile, map_expected, profile, rules)


def mounted_sources(root, checkpoint, include_directory):
    """Select readable entries directly on the reviewed mounted filesystem."""
    sources, excluded = [], []
    root_fd = os.open(root, DIR_FLAGS)
    try:
        expected = mount_id(root_fd)
        with os.scandir(root_fd) as entries:
            for entry in entries:
                checkpoint()
                child = root / entry.name
                mode = entry.stat(follow_symlinks=False).st_mode
                directory = stat.S_ISDIR(mode)
                if directory and not include_directory(entry.name):
                    continue
                if not (directory or stat.S_ISREG(mode)):
                    excluded.append((str(child), "symbolic link or special file"))
                    continue
                permissions = os.R_OK | os.X_OK if directory else os.R_OK
                if not os.access(child, permissions):
                    excluded.append((str(child), "cannot read source with the current user"))
                    continue
                fd = os.open(entry.name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=root_fd)
                try:
                    if mount_id(fd) != expected:
                        raise ValueError("A nested mount was found in the source filesystem.")
                finally:
                    os.close(fd)
                sources.append(child)
    finally:
        os.close(root_fd)
    return sources, excluded


def log_excerpt(path):
    """Read the last part of a backend log without following a replaced file."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return ""
            data = os.pread(fd, 8192, max(0, info.st_size - 8192))
        finally:
            os.close(fd)
    except OSError:
        return ""
    return ANSI.sub(b"", data).decode("utf-8", errors="replace").replace("\r", "\n").strip()


class Job:
    def __init__(self, plan, attach):
        self.plan = plan
        self.attach = attach
        self.folder = None
        self.stage = "Preparing"
        self.message = ""
        self.cleanup_warning = None
        self.result = None
        self.controller = None
        self.carving = None
        self.activity_lock = threading.Lock()
        self.events = deque(maxlen=160)
        self.last_progress = time.monotonic()
        self.last_sample = None
        self.last_report = 0.
        self.volumes = ()
        self.selection = None
        self.selected = threading.Event()
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.thread = threading.Thread(target=self.run, name="lwt-super-recovery")

    def stop(self):
        if not self.cancelled.is_set():
            self.cancelled.set()
            self.log("Cancellation requested. Waiting for the active operation to return.")

    def log(self, message, progress=False):
        with self.activity_lock:
            self.events.append(f"{time.strftime('%H:%M:%S')}  {message}")
            if progress:
                self.last_progress = time.monotonic()

    def log_text(self):
        with self.activity_lock:
            return "\n".join(self.events)

    def quiet_seconds(self):
        with self.activity_lock:
            return time.monotonic() - self.last_progress

    def backend_logs(self):
        folder = self.folder
        if folder is None:
            return ""
        sources = [("Verified export", folder / "transfer.jsonl")]
        if self.carving is not None and self.carving.job is not None:
            raw = self.carving.job
            sources.extend((("PhotoRec log", raw / "photorec.log"),
                            ("PhotoRec console", raw / "terminal.log")))
        sections = []
        for label, path in sources:
            excerpt = log_excerpt(path)
            if excerpt:
                sections.append(f"{label}\n{excerpt}")
        return "\n\n".join(sections)

    def sample(self, controller):
        if isinstance(controller, Transfer):
            data = controller.snapshot()
            verified = data["verified"] + data["verify_inflight"]
            phase = data["phase"]
            current = data["current"]
            workers = data["active_workers"]
            if phase == "Scanning":
                detail = f"{phase} · {data['scanned']:,} source files found"
            else:
                detail = (f"{phase} · {workers} active workers · {data['done']:,} files exported"
                          f" · {data['processed']:,} bytes processed · {verified:,} bytes verified")
            if current:
                detail += f" · Last file reported {current}"
            sample = (phase, current, data["scanned"], data["done"], data["processed"], verified)
        else:
            detail = controller.status
            sample = (detail, controller.files, controller.bytes)
        now = time.monotonic()
        if sample != self.last_sample:
            with self.activity_lock:
                self.last_progress = now
            self.last_sample = sample
        if now - self.last_report >= 10:
            self.last_report = now
            self.log(detail)

    def choose(self, index):
        if not self.selected.is_set() and 0 <= index < len(self.volumes):
            self.selection = self.volumes[index]
            self.selected.set()

    def checkpoint(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def record(self, stage):
        self.stage = stage
        self.log(stage, progress=True)
        if self.folder is not None:
            write_json(self.folder / "job.json", dict(
                schema=1, stage=stage, source=str(self.plan.image),
                mapfile=str(self.plan.mapfile) if self.plan.mapfile else None,
                profile=asdict(self.plan.profile), message=self.message, result=self.result))

    def execute(self, controller):
        self.checkpoint()
        self.controller = controller
        self.last_sample = None
        self.last_report = 0.
        controller.start()
        try:
            while not controller.finished.wait(.15):
                if self.cancelled.is_set():
                    controller.request_cancel()
                self.sample(controller)
            self.sample(controller)
        except BaseException:
            controller.request_cancel()
            raise
        finally:
            controller.thread.join()
        self.checkpoint()

    def carve(self, fd):
        self.record("Carving with PhotoRec")
        run = Recovery(self.plan.image, fd, self.plan.expected, self.folder)
        self.carving = run
        self.execute(run)
        if run.reason or run.code != 0 or run.job is None:
            raise ValueError(run.reason or "PhotoRec did not finish. Review the recovery log.")
        if not run.completed:
            self.message = "PhotoRec exited successfully. Review its log for scan coverage."
        return sorted(folder for folder in run.job.glob("recup_dir.*")
                      if stat.S_ISDIR(folder.lstat().st_mode))

    def organize(self, sources, excluded=()):
        self.checkpoint()
        self.record("Exporting recovered files")
        self.log(f"Requested export workers {self.plan.profile.workers}")
        output = self.folder / "Recovered files"
        output.mkdir(mode=0o700)
        if not sources:
            self.result = {"done": 0, "verified": 0, "unmatched": 0, "excluded": len(excluded)}
            if excluded:
                write_json(self.folder / "excluded.json", excluded)
                self.message = "The source contained entries the current user could not export."
            return

        def planner(paths, destination, checkpoint, on_scan, move=False):
            if self.plan.rules is None:
                plan = build_plan(paths, destination, checkpoint, on_scan, move=False)
            else:
                plan = sort_rules.sort_plan(self.plan.rules, self.plan.profile.recursive,
                                            paths, destination, checkpoint, on_scan, move=False)
            plan.excluded.extend(excluded)
            if available(destination) < plan.total + RESERVE:
                raise ValueError("Insufficient space for the verified output. The raw results are retained.")
            return plan

        transfer = Transfer(sources, output, self.folder / "transfer.jsonl", planner=planner,
                            verify=True, move=False, workers=self.plan.profile.workers)
        self.execute(transfer)
        self.result = transfer.snapshot()
        if not self.result["phase"].startswith("Completed"):
            raise ValueError(self.result["reason"] or "The verified export did not finish.")

    def restore(self, fd):
        self.record("Attaching the image read-only")
        attachment = self.attach(self.plan.image, fd)
        try:
            with attachment as mount:
                self.volumes = mount.volumes(self.checkpoint)
                if len(self.volumes) == 1:
                    self.choose(0)
                else:
                    self.record("Choose a filesystem")
                    while not self.selected.wait(.15):
                        self.checkpoint()
                self.checkpoint()
                self.record("Mounting the filesystem read-only")
                source = mount.open(self.selection)
                def include_directory(name):
                    rules = self.plan.rules
                    if rules is None:
                        return True
                    system = rules.exclude_system and any(
                        fnmatchcase(name.casefold(), pattern.casefold()) for pattern in sort_rules.EXCLUDED)
                    return self.plan.profile.recursive and not system

                sources, excluded = mounted_sources(source, self.checkpoint, include_directory)
                self.organize(sources, excluded)
                mount.verify(self.selection, source)
                self.record("Releasing the read-only image")
        finally:
            self.volumes = ()
            self.cleanup_warning = getattr(attachment, "cleanup_warning", None)

    def run(self):
        fd = None
        final = "Incomplete"
        self.log(f"{self.plan.profile.method.title()} recovery from {self.plan.image}", progress=True)
        try:
            self.checkpoint()
            _, fd, expected = open_image(self.plan.image)
            if expected != self.plan.expected:
                raise ValueError("The selected image changed. Review the recovery again.")
            if self.plan.mapfile and inspect_map(self.plan.mapfile, expected[2]) != self.plan.map_expected:
                raise ValueError("The mapfile changed. Review the recovery again.")
            self.folder = self.plan.output.create_job()
            if self.plan.profile.method == "deep":
                self.organize(self.carve(fd))
            else:
                self.restore(fd)
            if file_identity(os.fstat(fd)) != expected or file_identity(self.plan.image.stat()) != expected:
                raise ValueError("The source image changed during recovery.")
            self.checkpoint()
            final = "Completed"
            if (self.message or self.cleanup_warning
                    or (self.result and (self.result.get("phase") == "Completed with warnings"
                                         or self.result["unmatched"]))):
                final = "Completed with warnings"
        except Cancelled:
            final = "Cancelled"
            self.message = "Recovery cancelled. Existing output and logs are retained."
        except Exception as error:
            self.message = str(error)
        finally:
            if fd is not None:
                os.close(fd)
            if self.cleanup_warning:
                self.message = "\n".join(filter(None, (self.message, self.cleanup_warning)))
            try:
                if self.message:
                    self.log(self.message)
                self.record(final)
            except (OSError, ValueError) as error:
                self.stage = "Incomplete"
                self.message = f"{self.message} Could not save the job record. {error}".strip()
                self.log(self.message)
            if self.folder is not None:
                try:
                    with (self.folder / "recovery.log").open("x", encoding="utf-8", errors="backslashreplace") as log:
                        log.write(self.log_text() + "\n")
                except OSError as error:
                    self.log(f"Could not save the recovery log. {error}")
            self.finished.set()
