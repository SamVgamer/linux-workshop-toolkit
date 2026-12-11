"""Offline benchmark tests: synthetic sensors and subprocess fixtures, no GPU workload."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import benchmark_tests as bench
import sensor_info as sensors

UUID = "00000000c10000000000000000000000"
GPU_SUMMARY = """Devices:
========
GPU0:
    apiVersion = 1.3.280
    vendorID = 0x1002
    deviceID = 0x15bf
    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
    deviceName = AMD Radeon Graphics (RADV PHOENIX)
    driverInfo = Mesa 25.0
    deviceUUID = 00000000-c100-0000-0000-000000000000
GPU1:
    vendorID = 0x10005
    deviceID = 0x0000
    deviceType = PHYSICAL_DEVICE_TYPE_CPU
    deviceName = llvmpipe
    deviceUUID = 11111111-1111-1111-1111-111111111111
"""
CACHE_UUID = "b7ac19fcd0ff496a8ca1920bca3e108f"
VK_LIST = f"""=== Physical Device 0 ===
    Vendor ID:      0x1002
    Device ID:      0x15BF
    Device Name:    AMD Radeon Graphics
    Driver Version: 104857600
    Device UUID:    {CACHE_UUID}
=== Physical Device 1 ===
    Vendor ID:      0x10005
    Device ID:      0x0
    Device Name:    llvmpipe (LLVM)
    Driver Version: 1
    Device UUID:    11111111111111111111111111111111
"""
VK_RESULT = f"""vkmark 2025.01
    Vendor ID:      0x1002
    Device ID:      0x15BF
    Device Name:    AMD Radeon Graphics
    Driver Version: 104857600
    Device UUID:    {CACHE_UUID}
[vertex] device-local=true: FPS: 1200 FrameTime: 0.833 ms
[texture] anisotropy=16: FPS: 900 FrameTime: 1.111 ms
vkmark Score: 1050
"""


def gpu(path):
    return bench.GPU("AMD Radeon Graphics", UUID, 0x1002, 0x15bf, "Mesa 25.0",
                     "PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU", path)


class BenchmarkTests(unittest.TestCase):
    def test_discover_only_unambiguous_hardware(self):
        rows = bench.parse_vulkan_devices(GPU_SUMMARY)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], UUID)
        pci = [(0x1002, 0x15bf, Path("/sys/bus/pci/devices/0000:c1:00.0"))]
        self.assertEqual(len(bench.match_devices(rows, pci)), 1)
        self.assertEqual(bench.match_devices(rows, pci + pci), [])
        self.assertEqual(bench.match_devices(rows + rows, pci), [])

    def test_pci_device_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, cls, vendor, device in (("0000:c1:00.0", "0x030000", "0x1002", "0x15bf"),
                ("0000:01:00.0", "0x010802", "0x144d", "0xa80a")):
                folder = root / name
                folder.mkdir()
                for key, value in (("class", cls), ("vendor", vendor), ("device", device)):
                    (folder / key).write_text(value)
            self.assertEqual(bench.physical_devices(root), [(0x1002, 0x15bf, root / "0000:c1:00.0")])

    def test_temperature_and_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "0000:c1:00.0"
            chip = path / "hwmon" / "hwmon3"
            chip.mkdir(parents=True)
            for key, value in (("name", "amdgpu"), ("temp1_label", "edge"), ("temp1_input", "65000"),
                               ("temp1_crit", "90000"), ("temp2_label", "junction"),
                               ("temp2_input", "85000"), ("temp2_emergency", "115000"),
                               ("temp2_crit", "110000"), ("fan1_input", "4000"), ("power1_average", "35000000")):
                (chip / key).write_text(value)
            (path / "gpu_busy_percent").write_text("95")
            (path / "mem_info_vram_used").write_text("104857600")
            readings = bench.gpu_readings(gpu(path))
            edge = next(k for k, r in readings.items() if "edge" in r.label)
            junction = next(k for k, r in readings.items() if "junction" in r.label)
            self.assertEqual(readings[edge].value, 65)
            self.assertEqual(readings[str(path / "gpu_busy_percent")].value, 95)
            self.assertEqual(readings[str(path / "mem_info_vram_used")].value, 100)
            limits = bench.gpu_limits(readings, gpu(path))
            self.assertEqual(limits, {edge: 85, junction: 100})
            self.assertEqual(bench.gpu_limits(readings, gpu(path), 110), {edge: 90, junction: 110})
            self.assertIsNone(bench.temperature_stop(readings, limits))
            (chip / "temp2_input").write_text("100000")
            self.assertIn("junction", bench.temperature_stop(bench.gpu_readings(gpu(path)), limits))
            (chip / "temp1_input").unlink()
            self.assertIn("unavailable", bench.temperature_stop(bench.gpu_readings(gpu(path)), limits))
            self.assertIn("No readable", bench.temperature_stop({}, {}))

    def test_vulkan_command_and_results(self):
        device = gpu(Path("/sys/bus/pci/devices/0000:c1:00.0"))
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0", "DRI_PRIME": "1",
                                    "LIBGL_ALWAYS_SOFTWARE": "1"}), \
             patch.object(bench, "probe", return_value=subprocess.CompletedProcess([], 0, VK_LIST, "")) as list_devices:
            args, env, expected = bench.gpu_command(device, "Vulkan", "1920x1080", True)
            self.assertEqual(list_devices.call_args.args[0], ["vkmark", "--list-devices"])
            self.assertIn("--run-forever", args)
            self.assertEqual(args[args.index("--use-device")+1], CACHE_UUID)
            self.assertNotEqual(args[args.index("--use-device")+1], device.uuid)
            self.assertEqual(args[args.index("--winsys")+1], "wayland")
            self.assertNotIn("DRI_PRIME", env)
            self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
        self.assertEqual(expected, CACHE_UUID)
        self.assertEqual(bench.classify_gpu(VK_RESULT, "Vulkan", CACHE_UUID, False, True, 0, None, device),
                         ("COMPLETED", 1050))
        self.assertEqual(bench.classify_gpu(VK_RESULT, "Vulkan", CACHE_UUID, True, True, -15, None, device)[0],
                         "COMPLETED — NO REPORTED RENDER ERRORS")
        for output, code, reason in ((VK_RESULT, 0, "Cancelled"), (VK_RESULT, 1, None),
            (VK_RESULT.replace(CACHE_UUID, UUID), 0, None),
            (VK_RESULT.replace("0x15BF", "0x9999"), 0, None),
            (VK_RESULT.split("vkmark Score:")[0], 0, None)):
            self.assertTrue(bench.classify_gpu(output, "Vulkan", CACHE_UUID, False, True, code, reason,
                                               device)[0].startswith("INCOMPLETE"))
        self.assertEqual(bench.classify_gpu(VK_RESULT + "\nVK_ERROR_DEVICE_LOST", "Vulkan", CACHE_UUID,
                                          False, True, 0, None, device)[0], "FAIL / RENDER ERROR")

    def test_vkmark_list_requires_unique_matching_device(self):
        device = gpu(Path("/sys/bus/pci/devices/0000:c1:00.0"))
        self.assertEqual(bench.parse_vkmark_devices(VK_LIST)[0],
                         (device.vendor, device.device, device.name, CACHE_UUID))
        for result in (
            subprocess.CompletedProcess([], 1, "", "Unknown option"),
            subprocess.CompletedProcess([], 0, VK_LIST.replace("0x15BF", "0x9999"), ""),
            subprocess.CompletedProcess([], 0, VK_LIST + VK_LIST, ""),
            subprocess.CompletedProcess([], 0, VK_LIST.replace("1"*32, CACHE_UUID), ""),
            subprocess.CompletedProcess([], 0, VK_LIST.replace("AMD Radeon Graphics", "Different name"), ""),
        ):
            with self.subTest(result=result), patch.object(bench, "probe", return_value=result):
                with self.assertRaises(RuntimeError):
                    bench.vkmark_uuid(device, {})

    def test_renderer_diagnostic(self):
        error = "Error: Device specified by uuid is not available"
        self.assertEqual(bench.backend_diagnostic(error + "\n"), error)
        self.assertEqual(bench.backend_diagnostic(""), "No renderer output.")
        self.assertLessEqual(len(bench.backend_diagnostic("Error: " + "x"*4000)), 2000)

    def test_glx_identity_and_score(self):
        device = gpu(Path("/sys/bus/pci/devices/0000:c1:00.0"))
        output = """Vendor: AMD (0x1002)
Device: AMD Radeon Graphics (0x15bf)
Accelerated: yes
OpenGL renderer string: AMD Radeon Graphics
"""
        with patch.dict(os.environ, {"DISPLAY": ":0"}), patch.object(bench, "probe",
                return_value=subprocess.CompletedProcess([], 0, output, "")):
            args, env, identity = bench.gpu_command(device, "OpenGL", "1280x720")
            self.assertEqual(env["DRI_PRIME"], "pci-0000_c1_00_0")
            self.assertIn("--off-screen", args)
            self.assertEqual(identity, "AMD Radeon Graphics")
        with patch.dict(os.environ, {"DISPLAY": ":0"}), patch.object(bench, "probe",
                return_value=subprocess.CompletedProcess([], 0, output.replace("0x15bf", "0x9999"), "")):
            with self.assertRaises(RuntimeError):
                bench.gpu_command(device, "OpenGL", "1280x720")
        result = "GL_RENDERER: AMD Radeon Graphics\n[build] FPS: 200\n glmark2 Score: 200"
        self.assertEqual(bench.classify_gpu(result, "OpenGL", identity, False, True, 0, None),
                         ("COMPLETED", 200))
        self.assertFalse(bench.output_identity("GL_RENDERER: llvmpipe", "OpenGL", "llvmpipe"))

    def test_only_supported_gpu_graphs_are_shown(self):
        reading = sensors.Reading
        frames = ((0., {
            "edge": reading("edge", "GPU edge", "gpu_temp", "°C", 55.),
            "busy": reading("busy", "GPU activity", "gpu_usage", "%", 0.),
            "gpu_fan": reading("gpu_fan", "GPU fan", "gpu_fan", "RPM", None),
            "system_fan": reading("system_fan", "cros_ec fan1", "fan", "RPM", 2700.),
            "duty": reading("duty", "GPU fan duty", "gpu_fan_pct", "%", None),
            "cpu": reading("cpu", "CPU activity", "usage", "%", 50.),
        }), (1., {
            "edge": reading("edge", "GPU edge", "gpu_temp", "°C", None),
            "clock": reading("clock", "GPU clock", "gpu_clock", "MHz", 800.),
        }))
        self.assertEqual(bench.available_gpu_charts(frames),
                         ("gpu_temp", "gpu_usage", "usage", "gpu_clock", "fan"))
        self.assertEqual(bench.available_gpu_charts(()), ())

    def test_independent_cpu_cutoff_and_exact_stop_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            device = gpu(path)
            gpu_values = {"edge": sensors.Reading("edge", "GPU edge", "gpu_temp", "°C", 76.)}
            cool_cpu = {"cpu": sensors.Reading("cpu", "k10temp Tctl", "cpu_sensor", "°C", 99.)}
            hot_cpu = {"cpu": sensors.Reading("cpu", "k10temp Tctl", "cpu_sensor", "°C", 102.3)}
            with patch.object(bench, "gpu_readings", return_value=gpu_values), \
                 patch.object(bench, "physical_devices", return_value=[(device.vendor, device.device, path)]), \
                 patch.object(bench.load, "cpu_temperature_readings", side_effect=[cool_cpu, hot_cpu]), \
                 patch.object(bench.subprocess, "Popen") as start, \
                 patch.object(bench.load, "stop_group") as stop:
                run = bench.GraphicsRun(device, ["unused"], {}, UUID, "Vulkan",
                                        {"edge": 85.}, 60, True, path / "log",
                                        cpu_limit=102., cpu_reference=100.)
                with patch.object(run.recorder, "start"), patch.object(run.recorder, "stop"):
                    run.run()
                start.assert_called_once()
                stop.assert_called_once_with(start.return_value)
                self.assertIn("k10temp Tctl reached 102.3°C (limit 102°C)", run.reason)
                self.assertEqual(run.cpu_peak, 102.3)
                self.assertEqual(run.gpu_peak["edge"], 76.)
                self.assertEqual(run.frames[-1][1]["summary:cpu_temp"].value, 102.3)
                self.assertFalse(run.completed)

    def test_cpu_reference_is_not_custom_stop_threshold(self):
        device = gpu(Path("/unused"))
        run = bench.GraphicsRun(device, ["unused"], {}, UUID, "Vulkan",
                                {"edge": 85.}, 60, True, Path("/unused/log"),
                                cpu_limit=105., cpu_reference=100.)
        with patch.object(bench, "gpu_readings", return_value={
                "edge": sensors.Reading("edge", "GPU edge", "gpu_temp", "°C", 76.)}), \
             patch.object(bench.load, "cpu_temperature_readings", return_value={
                "cpu": sensors.Reading("cpu", "Tctl", "cpu_sensor", "°C", 100.5)}):
            self.assertIsNone(run.sample())
            self.assertEqual(run.cpu_peak, 100.5)
        with patch.object(bench, "gpu_readings", return_value={
                "edge": sensors.Reading("edge", "GPU edge", "gpu_temp", "°C", 76.)}), \
             patch.object(bench.load, "cpu_temperature_readings", return_value={}):
            self.assertIn("CPU temperature sensors unavailable", run.sample())

    def test_cpu_score_is_explicit(self):
        self.assertEqual(bench.cpu_score("CPU speed:\n    events per second: 1234.56\n"), 1234.56)
        self.assertIsNone(bench.cpu_score("events per second: 0.00"))
        self.assertIsNone(bench.cpu_score("total number of events: 999"))

    def test_hot_gpu_prevents_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            key = "edge"
            readings = {key: sensors.Reading(key, "edge", "gpu_temp", "°C", 90.)}
            with patch.object(bench, "gpu_readings", return_value=readings), \
                 patch.object(bench.subprocess, "Popen") as start, \
                 patch.object(bench.load, "reported_cpu_limit", return_value=(None, "")), \
                 patch.object(bench.load, "verified_cpu_model_limit", return_value=(None, "")):
                run = bench.GraphicsRun(gpu(path), ["unused"], {}, UUID, "Vulkan",
                                        {key: 85.}, 60, True, path / "log")
                run.run()
                start.assert_not_called()
                self.assertIn("Thermal cutoff", run.reason)
                self.assertTrue(run.finished.is_set())

    def test_sensor_loss_stops_running_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            device = gpu(path)
            readings = {"edge": sensors.Reading("edge", "edge", "gpu_temp", "°C", 60.)}
            with patch.object(bench, "gpu_readings", side_effect=[readings, {}]), \
                 patch.object(bench, "physical_devices", return_value=[(device.vendor, device.device, path)]), \
                 patch.object(bench.load, "cpu_temperature_readings", return_value={"cpu": sensors.Reading("cpu", "Tctl", "cpu_sensor", "°C", 40.)}), \
                 patch.object(bench.load, "reported_cpu_limit", return_value=(None, "")), \
                 patch.object(bench.load, "verified_cpu_model_limit", return_value=(None, "")), \
                 patch.object(bench.subprocess, "Popen") as start, \
                 patch.object(bench.load, "stop_group") as stop:
                run = bench.GraphicsRun(device, ["unused"], {}, UUID, "Vulkan", {"edge": 85.},
                                        60, True, path / "log")
                with patch.object(run.recorder, "start"), patch.object(run.recorder, "stop"):
                    run.run()
                stop.assert_called_once_with(start.return_value)
                self.assertIn("unavailable", run.reason)
                self.assertFalse(run.completed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
