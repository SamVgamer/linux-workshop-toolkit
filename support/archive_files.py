"""Open an archive in GNOME Files through the read-only GVfs backend."""
from pathlib import Path
from urllib.parse import quote

from super_transfer import fingerprint

MOUNT_TIMEOUT = 15


def archive_uri(path):
    # The mount host contains an escaped file URI, then the host itself is
    # escaped when embedded in an archive URI.
    return "archive://" + quote(quote(Path(path).as_uri(), safe=""), safe="") + "/"


def files_browser(Gio):
    return Gio.DesktopAppInfo.new("org.gnome.Nautilus.desktop")


def mount_archive(Gio, GLib, path, expected, cancellable, complete):
    """Return the verified read-only URI, or an error, on the main loop."""
    finished = False
    timeout = 0

    def finish(uri, error):
        nonlocal finished, timeout
        if finished:
            return
        finished = True
        if timeout:
            GLib.source_remove(timeout)
            timeout = 0
        complete(uri, error)

    def check_source():
        if expected != [[str(path), *fingerprint(Path(path).lstat())]]:
            raise ValueError("The archive changed. Browse it again before opening in Files.")

    def expired():
        nonlocal timeout
        timeout = 0
        finish(None, "Files did not finish mounting the archive.")
        cancellable.cancel()
        return False

    def queried(file, result):
        if finished:
            return
        try:
            info = file.query_filesystem_info_finish(result)
            if (info.get_attribute_string("filesystem::type") != "archive"
                    or not info.get_attribute_boolean("filesystem::readonly")):
                raise ValueError("Files did not provide a read-only archive mount.")
            check_source()
        except (OSError, ValueError, GLib.Error) as error:
            finish(None, str(error))
            return
        finish(file.get_uri(), None)

    def mounted(file, result):
        if finished:
            return
        try:
            file.mount_enclosing_volume_finish(result)
        except GLib.Error as error:
            if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                finish(None, str(error))
                return
        file.query_filesystem_info_async("filesystem::type,filesystem::readonly",
                                         GLib.PRIORITY_DEFAULT, cancellable, queried)

    try:
        check_source()
        if "archive" not in Gio.Vfs.get_default().get_supported_uri_schemes():
            raise ValueError("The GVfs archive backend is unavailable.")
        location = Gio.File.new_for_uri(archive_uri(path))
        timeout = GLib.timeout_add_seconds(MOUNT_TIMEOUT, expired)
        location.mount_enclosing_volume(Gio.MountMountFlags.NONE, None, cancellable, mounted)
    except (OSError, ValueError, GLib.Error) as error:
        finish(None, str(error))
