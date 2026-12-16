"""Trusted application recipes and release-stream compatibility."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Application:
    name: str
    commands: tuple
    entry: str
    packages: tuple
    modules: tuple = ()
    extra: tuple = ()
    stream: str = "general"
    since: tuple = (1, 3, 0)
    available: bool = True


GTK = ("python3-gi", "gir1.2-gtk-4.0")
FILES = ("python3-nautilus", "zenity")
WORKSHOP = (
    "Tools", "Sort", "Rescue", "Recover", "Mount", "Unmount", "DriveHealth",
    "BatteryHealth", "SystemInfo", "MemoryInfo", "DisplayInfo", "USBInfo",
    "SensorInfo", "Clone", "DataTransfer", "Verify", "DriveTest", "StressTest",
    "CPUStressTest", "GPUStressTest", "CPUBenchmark", "GPUBenchmark",
    "StorageBenchmark", "MemoryBenchmark", "MemoryTest", "KeyboardTest",
    "ScreenTest", "AudioTest",
)
RECOVERY_PACKAGES = ("gddrescue", "testdisk", "udisks2", "zenity", "util-linux")
GUI_ASSETS = tuple(f"assets/gui-bin/{name}" for name in ("zenity", "sudo", "askpass"))
APPLICATIONS = {
    "manager": Application(
        "Linux Toolkit Manager", ("ToolkitManager", "ToolsUpdate", "ToolsRepair", "ToolsVersion"),
        "ToolkitManager", GTK + ("git", "pkexec"),
        ("manager_core", "manager_cli", "manager_ui", "manager_catalog", "suite_layout",
         "desktop_context", "desktop_settings", "super_archive"),
        ("assets/lwt_nautilus.py",), since=(1, 4, 0)),
    "storage-manager": Application(
        "Linux Toolkit Manager · Storage", ("ToolkitStorageManager",), "ToolkitStorageManager",
        GTK + ("git", "pkexec"), ("manager_core", "manager_cli", "manager_ui", "manager_catalog", "suite_layout"),
        stream="storage", since=(0, 1, 0)),
    "workshop": Application(
        "Linux Workshop Toolkit", WORKSHOP, "Tools",
        GTK + RECOVERY_PACKAGES + (
            "gir1.2-vte-3.91", "smartmontools", "pciutils", "dmidecode", "usbutils",
            "rsync", "stress-ng", "memtester", "pulseaudio-utils", "python3-gi-cairo",
            "vkmark", "vulkan-tools", "glmark2-x11", "mesa-utils", "sysbench", "fio",
            "gcc", "libc6-dev", "python3-venv", "nano",
        ),
        ("launcher", "drive_health", "battery_health", "hardware_info", "file_transfer",
         "disk_clone", "image_unmount", "load_tests", "drive_test", "interactive_tests",
         "audio_test", "sensor_info", "benchmark_tests", "storage_benchmark",
         "memory_benchmark", "image_recover", "gui_bridge"),
        GUI_ASSETS + ("config/organize.yaml",)),
    "super-copy": Application("Super Copy", ("SuperCopy",), "SuperCopy", GTK + FILES,
                              ("super_copy",)),
    "super-sort": Application("Super Sort", ("SuperSort",), "SuperSort", GTK + FILES,
                              ("super_sort",)),
    "super-compress": Application("Super Compress", ("SuperCompress",), "SuperCompress",
                                  GTK + FILES + ("libarchive13t64", "gvfs-backends", "nautilus"),
                                  ("super_compress",)),
    "super-recovery": Application("Super Recovery", ("SuperRecovery",), "SuperRecovery",
                                   GTK + RECOVERY_PACKAGES, ("super_recovery_ui",),
                                   ("tools/Rescue", "assets/gui-bin/askpass")),
    "super-magnet": Application("Super Magnet", ("SuperMagnet",), "SuperMagnet", GTK,
                                ("super_magnet",), since=(1, 5, 0)),
    "super-storage": Application("Super Storage", ("SuperStorage",), "SuperStorage",
                                 GTK + ("util-linux",), ("suite_layout",),
                                 ("super-storage/inventory.py", "super-storage/backends.py",
                                  "super-storage/dashboard.py", "super-storage/VERSION"),
                                 stream="storage", since=(0, 1, 0)),
}
CONTEXT_APPS = frozenset(("super-copy", "super-sort", "super-compress"))
DEFAULT_APPS = tuple(key for key, app in APPLICATIONS.items() if key != "manager" and app.available and app.stream == "general")
LEGACY_APPS = tuple(key for key in DEFAULT_APPS if APPLICATIONS[key].since <= (1, 3, 0))
CHANNELS = {
    "stable": ("general", "main", "Stable", ""),
    "beta": ("general", "beta", "Beta", "-beta"),
    "development": ("general", "alpha", "Development", "-alpha"),
    "storage-development": ("storage", "storage-alpha", "Storage Development", "-alpha"),
    "storage-beta": ("storage", "storage-beta", "Storage Beta", "-beta"),
}


def version_key(version):
    match = re.fullmatch(r"(\d{1,8})\.(\d{1,8})\.(\d{1,8})(-alpha|-beta)?", version)
    if not match:
        raise ValueError("Invalid Toolkit version.")
    return tuple(map(int, match.groups()[:3])) + ({"-alpha": 0, "-beta": 1, None: 2}[match[4]],)


def channel_for(version):
    return ("development", "beta", "stable")[version_key(version)[3]]


def validate_release(key, channel, version):
    app = APPLICATIONS[key]
    stream, _, _, suffix = CHANNELS[channel]
    if not app.available or stream != app.stream:
        raise ValueError(f"{app.name} is unavailable on this channel.")
    if channel_for(version) != {"": "stable", "-beta": "beta", "-alpha": "development"}[suffix]:
        raise ValueError("The release version does not match the selected channel.")
    if version_key(version)[:3] < app.since:
        raise ValueError(f"{app.name} is unavailable in Toolkit {version}.")

