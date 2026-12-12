"""Install or remove only the toolkit's own per-user desktop registration."""
import argparse
import os
from pathlib import Path
import stat
import sys
import tempfile

APP_ID="io.github.samvgamer.WorkshopToolkit"
COPY_ID="io.github.samvgamer.SuperCopy"
SORT_ID="io.github.samvgamer.SuperSort"
COMPRESS_ID="io.github.samvgamer.SuperCompress"
RECOVERY_ID="io.github.samvgamer.SuperRecovery"
APPS={RECOVERY_ID:("Super Recovery","Recover files from raw disk images","SuperRecovery","","Recovery;Image;PhotoRec;DDrescue;"),
      COMPRESS_ID:("Super Compress","Create, browse and extract archives","SuperCompress","","Archives;ZIP;Extract;Compress;"),
      APP_ID:("Linux Workshop Toolkit","Hardware diagnostics, benchmarks and data recovery","Tools"," --gui","Workshop;Diagnostics;Recovery;Benchmark;"),
      COPY_ID:("Super Copy","Verified file transfers and conflict management","SuperCopy","","Copy;Transfer;Verify;Files;"),
      SORT_ID:("Super Sort","Rule-based file organisation","SuperSort","","Sort;Organize;Files;Rules;")}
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


def entry(root,app_id=APP_ID):
    root=Path(root)
    if not root.is_absolute():
        raise ValueError("Installation root must be absolute.")
    name,comment,command,arguments,keywords=APPS[app_id]
    cmd="/usr/bin/bash "+exec_arg(str(root/"tools"/command))+arguments
    # The cached payload is replaced on downgrade, so this app stops being
    # advertised even when the older installer predates this entry.
    availability=("TryExec="+escape_value(str(root/"source"/"tools"/command)),) if app_id==RECOVERY_ID else ()
    return "\n".join((
        "[Desktop Entry]", "Type=Application", "Name="+name,
        "Comment="+comment,
        "Exec="+escape_value(cmd), "Icon="+escape_value(str(root/"assets"/(app_id+".svg"))),
        "Terminal=false", "Categories=System;Utility;", "Keywords="+keywords,
        "StartupNotify=true", "StartupWMClass="+app_id, MARKER,
        "X-LWT-InstallRoot="+escape_value(str(root)), *availability, ""))


def registration_path(app_id=APP_ID):
    base=Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    if not base.is_absolute():
        raise ValueError("XDG_DATA_HOME must be absolute.")
    return base/"applications"/(app_id+".desktop")


def owned(path,root):
    try:
        st=path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size>65536:
        return False
    lines=path.read_text(encoding="utf-8").splitlines()
    return MARKER in lines and "X-LWT-InstallRoot="+escape_value(str(root)) in lines


def install(root,path=None,app_id=APP_ID):
    root=Path(root)
    path=registration_path(app_id) if path is None else Path(path)
    data=entry(root,app_id)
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


def remove(root,path=None,app_id=APP_ID):
    path=registration_path(app_id) if path is None else Path(path)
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
        failed=False
        for app_id in APPS:
            try:
                if args.action=="install":
                    print("Application menu entry: "+str(install(args.root,app_id=app_id)))
                else:
                    remove(args.root,app_id=app_id)
            except (OSError,ValueError,UnicodeError) as error:
                print("Desktop registration: "+str(error),file=sys.stderr)
                failed=True
        return int(failed)
    except (OSError,ValueError,UnicodeError) as error:
        print("Desktop registration: "+str(error),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
