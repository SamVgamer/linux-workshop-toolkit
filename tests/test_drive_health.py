"""Synthetic SMART reports; no physical disks, sudo or GTK required."""
import json
import stat
import subprocess
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
from drive_health import classify, collect


def nvme(**overrides):
    log = {"critical_warning": 0, "available_spare": 100,
           "available_spare_threshold": 10, "percentage_used": 2,
           "media_errors": 0}
    log.update(overrides)
    return {"device": {"protocol": "NVMe"}, "smart_status": {"passed": True},
            "nvme_smart_health_information_log": log}


def ata(*attrs):
    return {"device": {"protocol": "ATA"}, "smart_status": {"passed": True},
            "ata_smart_attributes": {"table": list(attrs)}}


def attr(name, raw, ident=5, failed=""):
    return {"name": name, "id": ident, "raw": {"value": raw}, "when_failed": failed}


class ClassifierTests(unittest.TestCase):
    def test_good_nvme(self):
        rating, _, rows = classify(nvme(), 0)
        self.assertEqual(rating, "Good")
        self.assertEqual(rows["Estimated endurance remaining"], "98%")

    def test_nvme_critical_warning(self):
        self.assertEqual(classify(nvme(critical_warning=4), 8)[0], "Bad")

    def test_spare_below_threshold(self):
        self.assertEqual(classify(nvme(available_spare=5), 0)[0], "Bad")

    def test_media_errors(self):
        self.assertEqual(classify(nvme(media_errors=1), 0)[0], "Caution")

    def test_worn_ssd(self):
        self.assertEqual(classify(nvme(percentage_used=80), 0)[0], "Caution")
        rating, _, rows = classify(nvme(percentage_used=130), 0)
        self.assertEqual(rating, "Caution")
        self.assertEqual(rows["Estimated endurance remaining"], "0%")

    def test_missing_endurance(self):
        _, _, rows = classify(nvme(percentage_used=None), 0)
        self.assertNotIn("Estimated endurance remaining", rows)

    def test_unknown_not_good(self):
        self.assertEqual(classify({}, 2)[0], "Unknown")
        self.assertEqual(classify({}, 0)[0], "Unknown")
        self.assertEqual(classify(nvme(), 4)[0], "Unknown")
        self.assertEqual(classify(nvme(critical_warning=None), 0)[0], "Unknown")

    def test_bad_overrides_incomplete(self):
        self.assertEqual(classify(nvme(critical_warning=1), 12)[0], "Bad")

    def test_sata_good(self):
        rating, _, rows = classify(ata(attr("Reallocated_Sector_Ct", 0)), 0)
        self.assertEqual(rating, "Good")
        self.assertNotIn("Estimated endurance remaining", rows)

    def test_sata_degraded(self):
        self.assertEqual(classify(ata(attr("Current_Pending_Sector", 4, 197)), 0)[0], "Caution")

    def test_vendor_specific_attribute_not_interpreted_by_id_alone(self):
        rating, _, rows = classify(ata(attr("Vendor_Specific", 8000)), 0)
        self.assertEqual(rating, "Good")
        self.assertNotIn("Reallocated sectors", rows)

    def test_threshold_failure(self):
        self.assertEqual(classify(ata(attr("Reallocated_Sector_Ct", 1, failed="now")), 0)[0], "Bad")
        self.assertEqual(classify(ata(attr("Reallocated_Sector_Ct", 0)), 16)[0], "Bad")

    def test_historical_failure(self):
        self.assertEqual(classify(ata(attr("Reallocated_Sector_Ct", 0)), 32)[0], "Caution")

    def test_sas_uncorrected_error(self):
        data = {"device": {"protocol": "SCSI"}, "smart_status": {"passed": True},
                "scsi_error_counter_log": {"read": {"total_uncorrected_errors": 3}}}
        self.assertEqual(classify(data, 0)[0], "Caution")

    def test_failed_verdict(self):
        self.assertEqual(classify({"smart_status": {"passed": False}}, 0)[0], "Bad")


class CollectionTests(unittest.TestCase):
    @patch("drive_health.os.stat")
    @patch("drive_health.subprocess.run")
    def test_valid_json_option_and_report(self, run, os_stat):
        os_stat.return_value.st_mode = stat.S_IFBLK
        report = nvme()
        report["smartctl"] = {"output": ["SMART overall-health self-assessment: PASSED"]}
        run.side_effect = [
            subprocess.CompletedProcess(["sudo", "-v"], 0),
            subprocess.CompletedProcess(["smartctl"], 0, json.dumps(report), ""),
        ]
        data, status, raw = collect("/dev/nvme0n1", "nvme")
        self.assertEqual(run.call_args_list[1].args[0],
                         ["sudo", "-n", "--", "smartctl", "-a", "--json=o", "/dev/nvme0n1"])
        self.assertEqual(classify(data, status)[0], "Good")
        self.assertIn("PASSED", raw)

    @patch("drive_health.os.stat")
    @patch("drive_health.subprocess.run")
    def test_failed_command_preserves_error_and_unknown_status(self, run, os_stat):
        os_stat.return_value.st_mode = stat.S_IFBLK
        run.side_effect = [
            subprocess.CompletedProcess(["sudo", "-v"], 0),
            subprocess.CompletedProcess(["smartctl"], 255, "", "sudo: authentication failed"),
        ]
        data, status, raw = collect("/dev/nvme0n1", "nvme")
        self.assertEqual(classify(data, status)[0], "Unknown")
        self.assertIn("authentication failed", raw)
        self.assertIn("255", raw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
