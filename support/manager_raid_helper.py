"""Build and hand off the system-installed Super Storage RAID helper."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


PACKAGE = "super-storage-raid-helper"
DEPENDENCIES = ("python3", "util-linux", "libblkid1", "mdadm")
PAYLOAD = (("raid-create", "create-array", 0o755),
           ("backends.py", "backends.py", 0o644),
           ("inventory.py", "inventory.py", 0o644))
# Linux ABI values for Python builds that omit the GNU fcntl constants.
ADD_SEALS = getattr(fcntl, "F_ADD_SEALS", 1033)
ARCHIVE_SEALS = (getattr(fcntl, "F_SEAL_WRITE", 8) | getattr(fcntl, "F_SEAL_GROW", 4)
                 | getattr(fcntl, "F_SEAL_SHRINK", 2) | getattr(fcntl, "F_SEAL_SEAL", 1))


def debian_version(version):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-(?:alpha|beta)", version):
        raise ValueError("The RAID helper requires a Storage alpha or beta release version.")
    return version.replace("-", "~")


def helper_status():
    result = subprocess.run(
        ["/usr/bin/dpkg-query", "--show", "--showformat=${db:Status-Status}\t${Version}", PACKAGE],
        capture_output=True, text=True,
    )
    if result.returncode == 1:
        return "", ""
    result.check_returncode()
    return tuple(result.stdout.strip().split("\t", 1))


def compare_versions(left, operator, right):
    result = subprocess.run(["/usr/bin/dpkg", "--compare-versions", left, operator, right],
                            capture_output=True, text=True)
    if result.returncode not in (0, 1):
        raise ValueError("Could not compare RAID helper package versions.")
    return result.returncode == 0


def package_dependencies(version):
    dependencies = DEPENDENCIES
    if compare_versions(version, "ge", "0.4.0~alpha"):
        dependencies += ("e2fsprogs",)
    if compare_versions(version, "ge", "0.4.3~alpha"):
        dependencies += ("python3-gi", "udisks2")
    return dependencies


def build_package(source, version, destination):
    from manager_core import checked_file

    package_version = debian_version(version)
    source = source.resolve(strict=True)
    destination.mkdir(parents=True, exist_ok=True)
    output = destination.resolve() / f"{PACKAGE}_{package_version}_all.deb"
    with tempfile.TemporaryDirectory(prefix="lwt-raid-helper-") as directory:
        stage = Path(directory)
        stage.chmod(0o755)
        control = stage / "DEBIAN"
        control.mkdir(mode=0o755)
        system_path = stage / "usr/lib/super-storage"
        system_path.mkdir(parents=True, mode=0o755)
        for path in (control, system_path, system_path.parent, system_path.parent.parent):
            path.chmod(0o755)
        for original, name, mode in PAYLOAD:
            target = system_path / name
            shutil.copyfile(checked_file(source, f"super-storage/{original}"), target)
            target.chmod(mode)
        metadata = control / "control"
        dependencies = package_dependencies(package_version)
        metadata.write_text(
            f"Package: {PACKAGE}\nVersion: {package_version}\nArchitecture: all\n"
            "Maintainer: Linux Workshop Toolkit contributors\n"
            f"Depends: {', '.join(dependencies)}\n"
            "Description: Super Storage privileged RAID creation helper\n"
            " Checks a confirmed drive selection before creating an mdraid array.\n"
        )
        metadata.chmod(0o644)
        subprocess.run(["/usr/bin/dpkg-deb", "--root-owner-group", "--build", str(stage), str(output)],
                       env={"PATH": "/usr/bin:/usr/sbin", "LC_ALL": "C", "SOURCE_DATE_EPOCH": "0"},
                       check=True, capture_output=True, text=True, timeout=30)
    return output


@contextmanager
def sealed_package(package):
    # Give dpkg an immutable archive, rather than an elevated read of a
    # replaceable filename in the user's checkout or Downloads folder.
    descriptor = os.memfd_create(PACKAGE, os.MFD_ALLOW_SEALING | os.MFD_CLOEXEC)
    with os.fdopen(descriptor, "w+b") as buffer:
        with package.open("rb") as source:
            shutil.copyfileobj(source, buffer)
        buffer.flush()
        buffer.seek(0)
        fcntl.fcntl(descriptor, ADD_SEALS, ARCHIVE_SEALS)
        yield f"/proc/{os.getpid()}/fd/{descriptor}"


def install_package(package, graphical):
    privilege = ["/usr/bin/pkexec", "--disable-internal-agent"] if graphical else ["/usr/bin/sudo", "--"]
    with sealed_package(package) as archive:
        result = subprocess.run([*privilege, "/usr/bin/dpkg", "--refuse-downgrade", "--install", archive],
                                cwd="/", capture_output=True, text=True)
    if graphical and result.returncode in (126, 127):
        raise PermissionError("RAID helper installation authorization was cancelled or unavailable.")
    if result.returncode:
        raise OSError(result.stderr.strip() or "The system package manager could not install the RAID helper.")


if __name__ == "__main__":
    source = Path(__file__).resolve().parent.parent
    print(build_package(source, (source / "super-storage/VERSION").read_text().strip(),
                        Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")))
