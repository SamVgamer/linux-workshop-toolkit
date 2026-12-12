"""Manage only the Nautilus extension and registrations owned by this installation."""
import os
from pathlib import Path
import stat
import sys

import desktop_entry

EXTENSION = "lwt_nautilus.py"


def extension_path():
    return desktop_entry.registration_path().parent.parent/"nautilus-python"/"extensions"/EXTENSION


def owned(path, root):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    with os.fdopen(fd, "rb") as handle:
        return (stat.S_ISREG(os.fstat(handle.fileno()).st_mode) and
                handle.readline(8192) == marker(root))


def marker(root):
    return ("# X-LWT-Managed: " + ascii(str(root)) + "\n").encode()


def install(root):
    import tempfile
    path = extension_path()
    if (path.exists() or path.is_symlink()) and not owned(path, root):
        raise ValueError("An unrelated Nautilus extension already exists at " + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".lwt-extension-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(marker(root) + (root/"assets"/EXTENSION).read_bytes())
        if owned(path, root):
            os.replace(name, path)
        else:
            os.link(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def remove_extension(root):
    path = extension_path()
    if owned(path, root):
        path.unlink()


def remove(root, downgrade=False):
    remove_extension(root)
    if not downgrade:
        return
    desktop_entry.remove(root, app_id="io.github.samvgamer.SuperCompress")
    link = Path.home()/".local/bin/SuperCompress"
    if link.is_symlink() and os.readlink(link) == str(root/"tools"/"SuperCompress"):
        link.unlink()
    # The stable installer leaves prior payload files behind. The launcher
    # guards its version even if a cleanup error prevents removal.
    for path in (root/"tools/SuperCompress", root/"assets"/EXTENSION,
                 root/"assets"/("io.github.samvgamer.SuperCompress"+".svg")):
        if path.is_file() and not path.is_symlink():
            path.unlink()


def main():
    action, raw_root = sys.argv[1:]
    root = Path(raw_root)
    if not root.is_absolute():
        raise ValueError("Installation root must be absolute.")
    if action == "install":
        install(root)
    elif action in ("remove", "downgrade"):
        remove(root, downgrade=action == "downgrade")
    else:
        raise ValueError("Unknown desktop integration action.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print("Nautilus integration: " + str(error), file=sys.stderr)
        sys.exit(1)
