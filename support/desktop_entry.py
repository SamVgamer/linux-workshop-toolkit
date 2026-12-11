"""Install or remove only the toolkit's own per-user desktop registration."""
import argparse
import os
from pathlib import Path
import stat
import sys
import tempfile

APP_ID="io.github.samvgamer.WorkshopToolkit"
MARKER="X-LWT-Managed=true"


def escape_value(value):
    return value.replace("\\","\\\\").replace("\n","\\n").replace("\r","\\r").replace("\t","\\t")


def exec_arg(value):
    if any(c in value for c in ("\n","\r","\0")):
        raise ValueError("Unsupported desktop launcher path.")
    # Desktop-entry string escaping is applied after quoting the Exec token.
    # A literal percent must not become a desktop-entry field code.
    value=value.replace("%","%%")
    return '"'+"".join("\\"+c if c in '\\\x60"$' else c for c in value)+'"'


def entry(root):
    root=Path(root)
    if not root.is_absolute():
        raise ValueError("Installation root must be absolute.")
    cmd="/usr/bin/bash "+exec_arg(str(root/"tools"/"Tools"))+" --gui"
    return "\n".join((
        "[Desktop Entry]", "Type=Application", "Name=Linux Workshop Toolkit",
        "Comment=Hardware diagnostics, benchmarks and data recovery",
        "Exec="+escape_value(cmd), "Icon="+escape_value(str(root/"assets"/(APP_ID+".svg"))),
        "Terminal=false", "Categories=System;Utility;", "Keywords=Workshop;Diagnostics;Recovery;Benchmark;",
        "StartupNotify=true", "StartupWMClass="+APP_ID, MARKER,
        "X-LWT-InstallRoot="+escape_value(str(root)), ""))


def registration_path():
    base=Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    if not base.is_absolute():
        raise ValueError("XDG_DATA_HOME must be absolute.")
    return base/"applications"/(APP_ID+".desktop")


def owned(path,root):
    try:
        st=path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size>65536:
        return False
    lines=path.read_text(encoding="utf-8").splitlines()
    return MARKER in lines and "X-LWT-InstallRoot="+escape_value(str(root)) in lines


def install(root,path=None):
    root=Path(root)
    path=registration_path() if path is None else Path(path)
    data=entry(root)
    if (path.exists() or path.is_symlink()) and not owned(path,root):
        raise ValueError("An unrelated desktop entry already exists: "+str(path))
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix=".lwt-desktop-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as handle:
            handle.write(data)
        os.chmod(name,0o644)
        if path.exists() or path.is_symlink():
            if not owned(path,root):
                raise ValueError("Desktop entry changed during installation.")
            os.replace(name,path)
        else:
            # Atomic create without replacing an unexpected new entry.
            os.link(name,path)
    finally:
        Path(name).unlink(missing_ok=True)
    return path


def remove(root,path=None):
    path=registration_path() if path is None else Path(path)
    if owned(path,Path(root)):
        path.unlink()
        return True
    return False


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("install","remove"))
    parser.add_argument("root",type=Path)
    args=parser.parse_args()
    try:
        if args.action=="install":
            print("Application menu entry: "+str(install(args.root)))
        else:
            remove(args.root)
        return 0
    except (OSError,ValueError,UnicodeError) as error:
        print("Desktop registration: "+str(error),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
