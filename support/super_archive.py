"""Bounded archive plans, streaming verification and no-clobber publication."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from archive_backend import ArchiveError, Backend, CHUNK, FORMATS
import super_transfer as transfer

MAX_ENTRIES = 100_000
MAX_BYTES = 128 * 1024**3
MAX_RATIO = 1000
MAX_DEPTH = 48
MAX_PREVIEW_BYTES = 256 * 1024
RAR_PART = re.compile(r"(.*)\.part(\d+)\.rar", re.IGNORECASE)
RAR_LEGACY = re.compile(r"(.*)\.r(\d{2})", re.IGNORECASE)
SUFFIXES = tuple(sorted((*FORMATS, "rar", "tgz", "txz", "tzst", "tlz4"), key=len, reverse=True))


@dataclass(frozen=True)
class Member:
    parts: tuple
    size: int
    directory: bool


def member_path(raw, directory):
    if not raw or b"\x00" in raw:
        raise ArchiveError("Archive member has no usable name.")
    name = os.fsdecode(raw)
    while name.startswith("./"):
        name = name[2:]
    if name.startswith("/"):
        raise ArchiveError("Archive contains an unsafe member path.")
    if directory:
        name = name.rstrip("/")
        if name in ("", "."):
            return ()
    parts = tuple(name.split("/"))
    if (len(raw) > 4096 or len(parts) > MAX_DEPTH or "\\" in name or
            any(piece in ("", ".", "..") or ":" in piece or
                len(os.fsencode(piece)) > 255 or any(ord(ch) < 32 or ord(ch) == 127 for ch in piece)
                for piece in parts)):
        raise ArchiveError("Archive contains an unsafe member path.")
    return parts


def describe(backend, entry):
    lib = backend.lib
    kind = lib.archive_entry_filetype(entry)
    directory = kind == stat.S_IFDIR
    if kind not in (stat.S_IFDIR, stat.S_IFREG) or lib.archive_entry_hardlink(entry) or lib.archive_entry_symlink(entry):
        raise ArchiveError("Archive contains a link or special file.")
    size = lib.archive_entry_size(entry)
    if size < 0 or (directory and size != 0) or (not directory and not lib.archive_entry_size_is_set(entry)):
        raise ArchiveError("Archive member has an invalid or unknown expanded size.")
    return Member(member_path(lib.archive_entry_pathname(entry), directory), size, directory)


def volume_group(path):
    part = RAR_PART.fullmatch(path.name) or RAR_LEGACY.fullmatch(path.name)
    if part or path.suffix.lower() == ".rar":
        return str(path.parent), (part[1] if part else path.stem).casefold()
    return str(path), None


def rar_volumes(path, checkpoint):
    match = RAR_PART.fullmatch(path.name)
    legacy = RAR_LEGACY.fullmatch(path.name)
    if not (match or legacy or path.suffix.lower() == ".rar"):
        return [path]
    base = (match or legacy).group(1) if match or legacy else path.stem
    modern, former = {}, {}
    first = None
    for sibling in path.parent.iterdir():
        checkpoint()
        if sibling.name.casefold() == (base + ".rar").casefold():
            if first is not None:
                raise ArchiveError("Multiple first RAR volumes have the same name.")
            first = sibling
        for pattern, group in ((RAR_PART, modern), (RAR_LEGACY, former)):
            part = pattern.fullmatch(sibling.name)
            if part and part[1].casefold() == base.casefold():
                if len(part[2]) > 4 or int(part[2]) in group:
                    raise ArchiveError("Ambiguous RAR volume numbering.")
                group[int(part[2])] = sibling
    if match:
        group, start = modern, 1
    elif former:
        if first is None:
            raise ArchiveError("The first .rar volume is missing.")
        group, start = former, 0
    elif legacy:
        raise ArchiveError("RAR volume set not found.")
    else:
        return [path]
    if len(group) > 128 or sorted(group) != list(range(start, start + len(group))):
        raise ArchiveError("Missing or too many RAR volumes.")
    return ([] if match else [first]) + [group[index] for index in sorted(group)]


def open_source(path, expected=None, parent_identity=None):
    parent = os.open(path.parent, transfer.DIR_FLAGS)
    try:
        if parent_identity is not None and transfer.identity(os.fstat(parent)) != parent_identity:
            raise ArchiveError("Source directory changed.")
        fd = os.open(path.name, transfer.FILE_FLAGS, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or (expected is not None and transfer.fingerprint(info) != expected):
                raise ArchiveError("Source changed or is not a regular file.")
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(parent)


@contextmanager
def inputs(paths):
    with ExitStack() as stack:
        descriptors = []
        for path in paths:
            path = path.absolute()
            if path.is_symlink():
                raise ArchiveError("Choose the original archive file.")
            path = path.resolve(strict=True)
            fd = open_source(path)
            stack.callback(os.close, fd)
            descriptors.append((fd, path, transfer.fingerprint(os.fstat(fd))))
        yield [fd for fd, _, _ in descriptors], sum(expected[3] for _, _, expected in descriptors)
        for fd, path, expected in descriptors:
            if (transfer.fingerprint(os.fstat(fd)) != expected or
                    transfer.fingerprint(path.lstat()) != expected):
                raise ArchiveError("Archive changed while it was being read.")


def check_zip_names(fds, checkpoint):
    if len(fds) != 1:
        return
    with os.fdopen(os.dup(fds[0]), "rb") as stream:
        if not zipfile.is_zipfile(stream):
            return
        # ZIP readers may normalize separators before exposing a pathname.
        # Validate the original central-directory name before streaming it.
        try:
            with zipfile.ZipFile(stream) as central:
                if len(central.infolist()) > MAX_ENTRIES:
                    raise ArchiveError("Archive exceeds the member limit.")
                for member in central.infolist():
                    checkpoint()
                    member_path(os.fsencode(member.orig_filename), member.is_dir())
        except (zipfile.BadZipFile, UnicodeError) as error:
            raise ArchiveError("ZIP directory could not be read safely.") from error


def walk(backend, fds, compressed, password, checkpoint, progress, action=None, chosen=None, trusted_size=False):
    check_zip_names(fds, checkpoint)
    members = {}
    directories = set()
    declared = 0
    path_components = 0
    entries_read = 0
    processed = 0
    path_bytes = 0
    limit = MAX_BYTES if trusted_size else min(MAX_BYTES, max(64 * CHUNK, compressed * MAX_RATIO))
    with backend.reader(fds, password) as archive:
        for entry in backend.headers(archive):
            checkpoint()
            entries_read += 1
            if entries_read > MAX_ENTRIES:
                raise ArchiveError("Archive exceeds the member limit.")
            item = describe(backend, entry)
            if not item.parts:
                continue
            path_components += len(item.parts)
            path_bytes += sum(len(os.fsencode(part)) for part in item.parts)
            if (item.parts in members or
                    path_components > MAX_ENTRIES * 4 or path_bytes > 8 * CHUNK):
                raise ArchiveError("Archive contains repeated names or exceeds the member limits.")
            for depth in range(1, len(item.parts)):
                ancestor = item.parts[:depth]
                if ancestor in members and not members[ancestor].directory:
                    raise ArchiveError("Archive has a file and folder path conflict.")
                directories.add(ancestor)
            if not item.directory and item.parts in directories:
                raise ArchiveError("Archive has a file and folder path conflict.")
            members[item.parts] = item
            declared += item.size
            if declared > limit:
                raise ArchiveError("Archive exceeds the expanded size or compression ratio limit.")
            encrypted = backend.lib.archive_entry_is_encrypted(entry) > 0
            if encrypted and not password:
                raise ArchiveError("Archive is encrypted. Enter its password to continue.")
            if action is None or (chosen is not None and item.parts not in chosen):
                continue

            def data():
                nonlocal processed
                size = 0
                for chunk in backend.chunks(archive):
                    checkpoint()
                    size += len(chunk)
                    if size > item.size:
                        raise ArchiveError("Archive member expanded beyond its declared size.")
                    processed += len(chunk)
                    progress(processed, declared)
                    yield chunk
                if size != item.size:
                    raise ArchiveError("Archive content ended before its declared size.")

            action(item, data())
    if chosen is not None and not chosen <= members.keys():
        raise ArchiveError("Some selected archive members no longer exist.")
    return members


def verify_all(_item, chunks):
    for _chunk in chunks:
        pass


def is_archive_path(path):
    name = Path(path).name.lower()
    return name.endswith(tuple("." + suffix for suffix in SUFFIXES)) or bool(RAR_LEGACY.fullmatch(name))


def archive_name(path):
    if match := RAR_PART.fullmatch(path.name) or RAR_LEGACY.fullmatch(path.name):
        return match[1] or "Archive"
    for suffix in SUFFIXES:
        if path.name.lower().endswith("." + suffix):
            return path.name[:-(len(suffix) + 1)] or "Archive"
    return path.stem or "Archive"


def commit(destination, temporary, name, conflict, checkpoint):
    transfer.validate_relative((name,))
    original = name
    while True:
        checkpoint()
        destination.check_root()
        try:
            transfer.publish(destination.fd, temporary, name)
            return name
        except FileExistsError:
            if conflict == "skip":
                return None
            name = transfer.next_name(destination.fd, original, checkpoint)


@contextmanager
def target_directory(path, expected=None):
    destination = transfer.Destination(path, set())
    try:
        if expected is not None and list(destination.ident) != expected[1:]:
            raise ArchiveError("The selected destination changed.")
        yield destination, Path(f"/proc/self/fd/{destination.fd}")
    finally:
        os.close(destination.fd)


def inspect_archive(path, password, checkpoint, progress, verify=False):
    backend = Backend()
    with inputs(rar_volumes(path, checkpoint)) as (fds, size):
        members = walk(backend, fds, size, password, checkpoint, progress,
                       verify_all if verify else None)
    return list(members.values())


def preview_text(path, parts, password, checkpoint, progress):
    """Read a small text member into memory through the bounded archive reader."""
    data = bytearray()

    def read(member, chunks):
        if member.directory or member.size > MAX_PREVIEW_BYTES:
            raise ArchiveError("Text previews are limited to files up to 256 KiB.")
        for chunk in chunks:
            data.extend(chunk)

    backend = Backend()
    with inputs(rar_volumes(path, checkpoint)) as (fds, size):
        walk(backend, fds, size, password, checkpoint, progress, read, {tuple(parts)})
    try:
        value = data.decode("utf-8-sig")
    except UnicodeError as error:
        raise ArchiveError("This member is not UTF-8 text.") from error
    if any((ord(char) < 32 and char not in "\t\n\r") or ord(char) == 127 for char in value):
        raise ArchiveError("This member is not plain text.")
    return value


def extract(path, target, password, selected, conflict, checkpoint, progress, expected=None,
            stage_ready=lambda *_: None):
    backend = Backend()
    with target_directory(target, expected) as (destination, anchored):
        with tempfile.TemporaryDirectory(prefix=".lwt-extract-", dir=anchored) as temporary:
            stage = Path(temporary)
            stage_ready(stage.name, transfer.identity(stage.stat()))

            def unpack(item, chunks):
                output = stage.joinpath(*item.parts)
                if item.directory:
                    output.mkdir(parents=True, exist_ok=True, mode=0o700)
                else:
                    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    with output.open("xb") as handle:
                        for chunk in chunks:
                            handle.write(chunk)
                        handle.flush()
                        os.fsync(handle.fileno())

            with inputs(rar_volumes(path, checkpoint)) as (fds, size):
                members = walk(backend, fds, size, password, checkpoint, progress)
                if not members:
                    raise ArchiveError("Archive has no members to extract.")
                expanded = sum(item.size for item in members.values()
                               if selected is None or item.parts in selected)
                space = os.statvfs(anchored)
                if expanded > space.f_bavail * space.f_frsize:
                    raise ArchiveError("The destination does not have enough free space.")
                if members != walk(backend, fds, size, password, checkpoint,
                                   lambda done, _: progress(done, expanded), unpack, selected):
                    raise ArchiveError("Archive member list changed during extraction.")
            return commit(destination, stage.name, archive_name(path), conflict, checkpoint)


def create(paths, target, name, options, checkpoint, progress, expected=None,
           stage_ready=lambda *_: None):
    backend = Backend()
    with target_directory(target, expected) as (destination, anchored):
        plan = transfer.build_plan(paths, target, checkpoint, allow_parent_destination=True)
        destination.check_root()
        if plan.excluded:
            raise ArchiveError("A source contains a link or special file.")
        if plan.total > MAX_BYTES or len(plan.files) + len(plan.dirs) > MAX_ENTRIES:
            raise ArchiveError("Sources exceed the archive size or member limits.")
        entries = {}
        planned_members = [Member(parts, 0, True) for parts in plan.dirs]
        planned_members.extend(Member(item.parts, item.size, False) for item in plan.files)
        for member in planned_members:
            parts = member.parts
            member_path(os.fsencode("/".join(parts)), member.directory)
            if parts in entries:
                raise ArchiveError("Selected sources have the same top-level name.")
            entries[parts] = member
        fd, temporary = tempfile.mkstemp(prefix=".lwt-archive-", dir=anchored)
        temp_name = Path(temporary).name
        done = 0
        digests = {}
        format_ = options["format"]
        try:
            stage_ready(temp_name, transfer.identity(os.fstat(fd)))
            with backend.writer(fd, format_, options["level"], options["threads"]) as archive:
                for parts in plan.dirs:
                    checkpoint()
                    backend.write_entry(archive, parts, 0, directory=True)
                for item in plan.files:
                    checkpoint()
                    source_fd = open_source(item.source, item.expected, item.parent_identity)
                    with os.fdopen(source_fd, "rb") as source:
                        digest = hashlib.sha256()

                        def chunks():
                            nonlocal done
                            remaining = item.size
                            while remaining:
                                checkpoint()
                                chunk = source.read(min(CHUNK, remaining))
                                if not chunk:
                                    raise ArchiveError("A source shrank during archiving.")
                                remaining -= len(chunk)
                                done += len(chunk)
                                if options["verify"]:
                                    digest.update(chunk)
                                yield chunk
                                progress(done, plan.total)

                        backend.write_entry(archive, item.parts, item.size, item.mtime_ns, chunks=chunks())
                        if transfer.fingerprint(os.fstat(source.fileno())) != item.expected:
                            raise ArchiveError("A source changed during archiving.")
                        digests[item.parts] = digest.digest()
            os.fsync(fd)
            if options["verify"]:
                def verify(item, chunks):
                    digest = hashlib.sha256()
                    for chunk in chunks:
                        digest.update(chunk)
                    if not item.directory and digest.digest() != digests.get(item.parts):
                        raise ArchiveError("Created archive did not match its source content.")

                if walk(backend, [fd], os.fstat(fd).st_size, None, checkpoint,
                        lambda count, _: progress(done + count, plan.total * 2), verify, trusted_size=True) != entries:
                    raise ArchiveError("Created archive member list did not match its sources.")
            checkpoint()
            return commit(destination, temp_name, name + "." + format_, options["conflict"], checkpoint), os.fstat(fd).st_size
        finally:
            os.close(fd)
            Path(temporary).unlink(missing_ok=True)
