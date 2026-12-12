"""Standalone image recovery workflows and reviewed output preparation."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import stat
import tempfile
import threading
import time

from desktop_settings import config_path, read_json, write_json
from disk_clone import map_complete
from image_recover import RESERVE, Recovery, available, file_identity, open_image
import sort_rules
from super_transfer import DIR_FLAGS, Cancelled, Transfer, build_plan, identity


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
            created = Path(tempfile.mkdtemp(prefix=prefix, dir=f"/proc/self/fd/{fd}"))
            job = self.path / created.name
            if identity(job.lstat()) != identity(created.stat()):
                raise ValueError("Recovery output directory changed before the job started.")
            return job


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


class Job:
    def __init__(self, plan, attach):
        self.plan = plan
        self.attach = attach
        self.folder = None
        self.stage = "Preparing"
        self.message = ""
        self.result = None
        self.controller = None
        self.volumes = ()
        self.selection = None
        self.selected = threading.Event()
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.thread = threading.Thread(target=self.run, name="lwt-super-recovery")

    def stop(self):
        self.cancelled.set()

    def choose(self, index):
        if not self.selected.is_set() and 0 <= index < len(self.volumes):
            self.selection = self.volumes[index]
            self.selected.set()

    def checkpoint(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def record(self, stage):
        self.stage = stage
        if self.folder is not None:
            write_json(self.folder / "job.json", dict(
                schema=1, stage=stage, source=str(self.plan.image),
                mapfile=str(self.plan.mapfile) if self.plan.mapfile else None,
                profile=asdict(self.plan.profile), message=self.message, result=self.result))

    def execute(self, controller):
        self.checkpoint()
        self.controller = controller
        controller.start()
        try:
            while not controller.finished.wait(.15):
                if self.cancelled.is_set():
                    controller.request_cancel()
        finally:
            controller.thread.join()
        self.checkpoint()

    def carve(self, fd):
        self.record("Carving with PhotoRec")
        run = Recovery(self.plan.image, fd, self.plan.expected, self.folder)
        self.execute(run)
        if run.reason or run.code != 0 or run.job is None:
            raise ValueError(run.reason or "PhotoRec did not finish. Review the recovery log.")
        if not run.completed:
            self.message = "PhotoRec exited successfully. Review its log for scan coverage."
        return sorted(folder for folder in run.job.glob("recup_dir.*")
                      if stat.S_ISDIR(folder.lstat().st_mode))

    def organize(self, sources):
        self.checkpoint()
        self.record("Verifying recovered files")
        output = self.folder / "Recovered files"
        output.mkdir(mode=0o700)
        if not sources:
            self.result = {"done": 0, "verified": 0, "unmatched": 0}
            return

        def planner(paths, destination, checkpoint, on_scan, move=False):
            if self.plan.rules is None:
                plan = build_plan(paths, destination, checkpoint, on_scan, move=False)
            else:
                plan = sort_rules.sort_plan(self.plan.rules, self.plan.profile.recursive,
                                            paths, destination, checkpoint, on_scan, move=False)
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
        with self.attach(self.plan.image, fd) as mount:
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
            self.organize([source])
            mount.verify(self.selection, source)
        self.volumes = ()

    def run(self):
        fd = None
        final = "Incomplete"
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
            if self.message or (self.result and (self.result.get("phase") == "Completed with warnings"
                                                  or self.result["unmatched"])):
                final = "Completed with warnings"
        except Cancelled:
            final = "Cancelled"
            self.message = "Recovery cancelled. Existing output and logs are retained."
        except Exception as error:
            self.message = str(error)
        finally:
            if fd is not None:
                os.close(fd)
            try:
                self.record(final)
            except (OSError, ValueError) as error:
                self.stage = "Incomplete"
                self.message = f"{self.message} Could not save the job record. {error}".strip()
            self.finished.set()
