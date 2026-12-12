"""Streaming libarchive bindings. The backend never writes extraction paths."""
from contextlib import contextmanager
import ctypes as c
from ctypes.util import find_library
import os
import stat

FORMATS = {"zip": ("zip", None), "7z": ("7zip", None), "tar": ("pax_restricted", None),
           "tar.gz": ("pax_restricted", "gzip"), "tar.zst": ("pax_restricted", "zstd"),
           "tar.xz": ("pax_restricted", "xz"), "tar.lz4": ("pax_restricted", "lz4")}
CHUNK = 1024 * 1024


class ArchiveError(ValueError):
    pass


class Backend:
    def __init__(self):
        library = find_library("archive")
        if not library:
            raise ArchiveError("Install the system libarchive package to use Super Compress.")
        self.lib = c.CDLL(library)
        ptr, string, size = c.c_void_p, c.c_char_p, c.c_size_t
        for name in ("read_new", "write_new", "entry_new"):
            self.bind(name, ptr)
        for name in ("read_free", "write_free", "write_close", "read_has_encrypted_entries",
                     "write_finish_entry", "entry_is_encrypted"):
            self.bind(name, c.c_int, ptr)
        self.bind("entry_free", None, ptr)
        for name in ("pathname", "hardlink", "symlink"):
            self.bind("entry_" + name, string, ptr)
        self.bind("entry_filetype", c.c_uint, ptr)
        self.bind("entry_size", c.c_int64, ptr)
        self.bind("entry_size_is_set", c.c_int, ptr)
        self.bind("entry_set_pathname", None, ptr, string)
        self.bind("entry_set_mode", None, ptr, c.c_uint)
        self.bind("entry_set_size", None, ptr, c.c_int64)
        self.bind("entry_set_mtime", None, ptr, c.c_long, c.c_long)
        self.bind("error_string", string, ptr)
        self.bind("read_open_fd", c.c_int, ptr, c.c_int, size)
        self.bind("read_open_filenames", c.c_int, ptr, c.POINTER(string), size)
        self.bind("read_add_passphrase", c.c_int, ptr, string)
        self.bind("read_next_header", c.c_int, ptr, c.POINTER(ptr))
        self.bind("read_data", c.c_ssize_t, ptr, ptr, size)
        self.bind("write_open_fd", c.c_int, ptr, c.c_int)
        self.bind("write_header", c.c_int, ptr, ptr)
        self.bind("write_data", c.c_ssize_t, ptr, string, size)
        for operation in ("write_set_filter_option", "write_set_format_option"):
            self.bind(operation, c.c_int, ptr, string, string, string)

    def bind(self, name, result, *args):
        method = getattr(self.lib, "archive_" + name)
        method.restype = result
        method.argtypes = args
        return method

    def check(self, code, archive):
        if code < 0:
            message = self.lib.archive_error_string(archive)
            raise ArchiveError(message.decode(errors="replace") if message else "Archive backend rejected the operation.")
        return code

    def enable(self, name, archive):
        result = self.bind(name, c.c_int, c.c_void_p)(archive)
        # Filter registration can return WARN if the library would launch an
        # external decompressor. Fail closed rather than invoke it.
        self.check(result, archive)

    @contextmanager
    def reader(self, fds, password=None):
        archive = self.lib.archive_read_new()
        if not archive:
            raise ArchiveError("Could not allocate an archive reader.")
        try:
            for name in ("zip_seekable", "7zip", "tar", "rar", "rar5"):
                self.enable("read_support_format_" + name, archive)
            for name in ("gzip", "zstd", "xz", "lz4"):
                self.enable("read_support_filter_" + name, archive)
            if password:
                self.check(self.lib.archive_read_add_passphrase(archive, password.encode()), archive)
            if len(fds) == 1:
                os.lseek(fds[0], 0, os.SEEK_SET)
                self.check(self.lib.archive_read_open_fd(archive, fds[0], CHUNK), archive)
            else:
                paths = [os.fsencode(f"/proc/self/fd/{fd}") for fd in fds]
                array = (c.c_char_p * (len(paths) + 1))(*paths, None)
                self.check(self.lib.archive_read_open_filenames(archive, array, CHUNK), archive)
            yield archive
        finally:
            self.lib.archive_read_free(archive)

    @contextmanager
    def writer(self, fd, format_name, level, threads):
        archive = self.lib.archive_write_new()
        if not archive:
            raise ArchiveError("Could not allocate an archive writer.")
        try:
            format_, filter_ = FORMATS[format_name]
            self.enable("write_set_format_" + format_, archive)
            if filter_:
                self.enable("write_add_filter_" + filter_, archive)
                self.option(archive, "filter", filter_, "compression-level", level)
                if filter_ in ("xz", "zstd") and threads > 1:
                    self.option(archive, "filter", filter_, "threads", threads)
            elif format_ in ("zip", "7zip"):
                self.option(archive, "format", format_, "compression-level", level)
            self.check(self.lib.archive_write_open_fd(archive, fd), archive)
            yield archive
            self.check(self.lib.archive_write_close(archive), archive)
        finally:
            self.lib.archive_write_free(archive)

    def option(self, archive, kind, module, key, value):
        method = getattr(self.lib, "archive_write_set_" + kind + "_option")
        self.check(method(archive, module.encode(), key.encode(), str(value).encode()), archive)

    def headers(self, archive):
        while True:
            entry = c.c_void_p()
            result = self.lib.archive_read_next_header(archive, c.byref(entry))
            if result == 1:
                return
            self.check(result, archive)
            yield entry

    def chunks(self, archive):
        buffer = c.create_string_buffer(CHUNK)
        while count := self.check(self.lib.archive_read_data(archive, buffer, CHUNK), archive):
            yield buffer.raw[:count]

    def write_entry(self, archive, parts, size, mtime_ns=0, directory=False, chunks=()):
        entry = self.lib.archive_entry_new()
        if not entry:
            raise ArchiveError("Could not allocate an archive entry.")
        try:
            name = "/".join(parts) + ("/" if directory else "")
            self.lib.archive_entry_set_pathname(entry, os.fsencode(name))
            self.lib.archive_entry_set_mode(entry, (stat.S_IFDIR | 0o755) if directory else (stat.S_IFREG | 0o644))
            self.lib.archive_entry_set_size(entry, size)
            self.lib.archive_entry_set_mtime(entry, *divmod(mtime_ns, 10**9))
            self.check(self.lib.archive_write_header(archive, entry), archive)
            for chunk in chunks:
                count = self.check(self.lib.archive_write_data(archive, chunk, len(chunk)), archive)
                if count != len(chunk):
                    raise ArchiveError("Incomplete archive write.")
            self.check(self.lib.archive_write_finish_entry(archive), archive)
        finally:
            self.lib.archive_entry_free(entry)
