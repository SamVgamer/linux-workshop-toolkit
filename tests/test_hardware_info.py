"""Hardware inventory parser tests using synthetic read-only fixtures."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import hardware_info as hw


def edid_fixture():
    data = bytearray(128)
    data[:8] = bytes.fromhex("00 ff ff ff ff ff ff 00")
    data[8:10] = ((4 << 10) | (5 << 5) | 12).to_bytes(2, "big")
    data[10:12] = (0x1234).to_bytes(2, "little")
    data[12:16] = (12345).to_bytes(4, "little")
    data[21:23] = bytes([60, 34])
    timing = bytearray(18)
    timing[:2] = (14850).to_bytes(2, "little")
    timing[2:8] = bytes([128, 24, 0x71, 56, 45, 0x40])
    data[54:72] = timing
    name = bytearray(18)
    name[3] = 0xfc
    name[5:18] = b"Test Monitor\n"
    data[72:90] = name
    data[127] = (-sum(data[:127])) % 256
    return data


class HardwareInfoTests(unittest.TestCase):
    def test_memory_devices(self):
        text = """Handle 0x0001, DMI type 16, 23 bytes
Physical Memory Array
	Location: System Board
	Maximum Capacity: 64 GB
	Number Of Devices: 3
Handle 0x0002, DMI type 17, 92 bytes
Memory Device
	Locator: DIMM A
	Size: 16 GB
	Type: DDR5
	Speed: 5600 MT/s
	Configured Memory Speed: 4800 MT/s
	Manufacturer: Test Vendor
	Part Number: TEST123
Handle 0x0003, DMI type 17, 92 bytes
Memory Device
	Locator: DIMM B
	Size: No Module Installed
Handle 0x0004, DMI type 17, 92 bytes
Memory Device
	Locator: DIMM C
	Size: Unknown
"""
        sections = dict(hw.memory_sections(text))
        overview = dict(sections["Memory overview"])
        self.assertEqual(overview["Populated SMBIOS memory devices"], "1")
        self.assertEqual(overview["Empty SMBIOS memory devices"], "1")
        self.assertEqual(overview["Unknown device occupancy"], "1")
        self.assertEqual(overview["Empty device locators"], "DIMM B")
        self.assertEqual(dict(sections["Memory array 1"])["Reported maximum capacity"], "64 GB")
        module = dict(sections["DIMM A"])
        self.assertEqual(module["Rated speed"], "5600 MT/s")
        self.assertEqual(module["Configured speed"], "4800 MT/s")
        self.assertEqual(module["Memory type"], "DDR5")
        self.assertNotIn("DIMM B", sections)

    def test_missing_dmi_not_empty_slots(self):
        sections = dict(hw.memory_sections(""))
        self.assertEqual(dict(sections["Memory overview"])["Empty SMBIOS memory devices"], hw.UNKNOWN)
        self.assertIn("Module information", sections)

    def test_edid_identity_and_detailed_timing(self):
        data = edid_fixture()
        info = hw.edid_identity(data)
        self.assertEqual(info["Manufacturer"], "DEL")
        self.assertEqual(info["Product code"], "0x1234")
        self.assertEqual(info["Model"], "Test Monitor")
        self.assertEqual(info["Serial number"], "12345")
        self.assertIn((1920, 1080, 60.0), info["timings"])
        data[20] ^= 1
        self.assertEqual(hw.edid_identity(data), {})
        self.assertEqual(hw.edid_identity(b""), {})

    def test_gnome_modes(self):
        modes = [
            ("first", 1920, 1080, 59.94, 1.0, [1.0], {"is-current": True}),
            ("second", 1920, 1080, 144.0, 1.0, [1.0],
             {"is-preferred": True, "refresh-rate-mode": "variable"}),
        ]
        result = dict(hw.gnome_sections([(("DP-1", "DEL", "Display", "123"), modes, {})]))
        rows = dict(result["DP-1"])
        self.assertEqual(rows["Current mode"], "1920 × 1080 @ 59.94 Hz")
        self.assertEqual(rows["Preferred mode"], "1920 × 1080 @ 144.00 Hz (variable)")
        self.assertIn("59.94 Hz", rows["Available modes (GNOME)"])
        self.assertIn("144.00 Hz", rows["Available modes (GNOME)"])

    def test_drm_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            connector = root / "card0-DP-1"
            connector.mkdir()
            (connector / "status").write_text("connected\n")
            (connector / "modes").write_text("1920x1080\n1920x1080\n")
            (connector / "edid").write_bytes(edid_fixture())
            result = dict(hw.drm_displays(root))
            rows = dict(result["card0-DP-1"])
            self.assertEqual(rows["Kernel-reported resolutions"], "1920x1080")
            self.assertEqual(rows["EDID detailed timings (partial)"], "1920 × 1080 @ 60.00 Hz")
            self.assertIn("Unavailable", rows["Current mode / complete refresh list"])

    def test_usb_link_speed_and_interface_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            device = root / "1-2"
            device.mkdir()
            for key, value in {
                "busnum": "1", "devnum": "4", "idVendor": "1234",
                "idProduct": "abcd", "product": "Example storage",
                "version": "3.20", "speed": "5000"
            }.items():
                (device / key).write_text(value + "\n")
            (root / "1-2:1.0").mkdir()
            result = hw.usb_sections(root)
            self.assertEqual(len(result), 1)
            rows = dict(result[0][1])
            self.assertEqual(rows["USB descriptor version"], "3.20")
            self.assertEqual(rows["Negotiated link speed"], "5 Gbit/s")
            self.assertEqual(rows["USB ID"], "1234:abcd")
            self.assertEqual(rows["Serial number"], hw.UNKNOWN)
        self.assertEqual(hw.usb_speed("480"), "480 Mbit/s")
        self.assertEqual(hw.usb_speed("1.5"), "1.5 Mbit/s")
        self.assertEqual(hw.usb_speed("0"), hw.UNKNOWN)
        self.assertEqual(hw.usb_speed("nan"), hw.UNKNOWN)

    def test_capacity_units(self):
        self.assertEqual(hw.bytes_text(1024 ** 3, True), "1.00 GiB")
        self.assertEqual(hw.bytes_text(1000 ** 4), "1.00 TB")
        self.assertEqual(hw.bytes_text(None), hw.UNKNOWN)

    def test_system_overview(self):
        def fake_json(args):
            if args[0] == "lscpu":
                return {"lscpu": [{"field": "Model name:", "data": "Test CPU"}]}
            return {"blockdevices": [
                {"path": "/dev/sda", "type": "disk", "size": 10 ** 12, "model": "Test SSD", "tran": "sata"},
                {"path": "/dev/loop0", "type": "loop", "size": 4096},
            ]}
        with patch.object(hw, "run_json", side_effect=fake_json), patch.object(
            hw, "run_text", return_value="0000:03:00.0 VGA compatible controller [0300]: Test GPU [1234:abcd]\n"
        ):
            sections = dict(hw.system_info())
        self.assertEqual(dict(sections["Processor"])["Model"], "Test CPU")
        self.assertIn("Test GPU", dict(sections["Graphics"])["GPU 1"])
        self.assertIn("1.00 TB", dict(sections["Storage"])["/dev/sda"])
        self.assertNotIn("/dev/loop0", dict(sections["Storage"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
