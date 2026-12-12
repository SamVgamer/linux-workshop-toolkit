"""Preflight for Super Recovery jobs using a reviewed output directory."""

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile
import time

from image_recover import RESERVE, available
from super_transfer import DIR_FLAGS, identity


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
