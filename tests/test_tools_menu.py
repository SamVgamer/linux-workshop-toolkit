"""Category menu regression tests with stub tools; no network or hardware access."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        source = Path(__file__).resolve().parents[1] / "tools" / "Tools"
        shutil.copy(source, self.tools / "Tools")
        (self.root / "VERSION").write_text("0.4.0-alpha\n")
        self.stub("BatteryHealth", "Battery Health")
        self.stub("KeyboardTest", "Keyboard Test", "Hardware Testing")
        self.stub("CPUStressTest", "CPU Stress Test", "Stress Testing")
        self.stub("CPUBenchmark", "CPU Benchmark", "Benchmarks")
        alias = Path(__file__).resolve().parents[1] / "tools" / "StressTest"
        shutil.copy(alias, self.tools / "StressTest")
        self.stub("Mount")
        self.stub("ToolsVersion")
        self.stub("ExtraInfo", "Extra Info", "Custom Diagnostics")
        self.stub("Unsorted")

    def stub(self, name, label="", category=""):
        lines = ["#!/usr/bin/env bash", "# Description: Stub " + name]
        if label:
            lines.append("# Menu: " + label)
        if category:
            lines.append("# Category: " + category)
        lines.append("echo RUN:" + name)
        (self.tools / name).write_text("\n".join(lines) + "\n")

    def call(self, *args, answer=""):
        result = subprocess.run(
            ["bash", str(self.tools / "Tools"), *args],
            input=answer, text=True, capture_output=True,
            env={**os.environ, "LC_ALL": "C", "LWT_NO_UPDATE_CHECK": "1"},
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result.stdout

    def test_flat_list_and_version(self):
        result = self.call("--list")
        for name in ("BatteryHealth", "KeyboardTest", "CPUStressTest", "CPUBenchmark", "Mount", "ToolsVersion", "ExtraInfo", "Unsorted"):
            self.assertIn(name, result)
        self.assertNotIn("StressTest", [line.split()[0] for line in result.splitlines()])
        self.assertEqual(self.call("--version").strip(), "0.4.0-alpha")

    def test_legacy_alias_invokes_cpu_tool(self):
        result = subprocess.run(["bash", str(self.tools / "StressTest")],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "RUN:CPUStressTest")

    def test_categories_and_navigation(self):
        answer = "".join(f"{i}\n1\n\n0\n" for i in range(1, 9)) + "0\n"
        output = self.call(answer=answer)
        categories = ("Hardware & Diagnostics", "Hardware Testing", "Stress Testing",
                      "Benchmarks", "Data Recovery & File Management",
                      "Toolkit Management", "Custom Diagnostics", "Other Tools")
        initial = output.split("0. Exit", 1)[0]
        locations = [initial.index(label) for label in categories]
        self.assertEqual(locations, sorted(locations))
        for name in ("BatteryHealth", "KeyboardTest", "CPUStressTest", "CPUBenchmark",
                     "Mount", "ToolsVersion", "ExtraInfo", "Unsorted"):
            self.assertIn("RUN:" + name, output)
        self.assertIn("Battery Health (BatteryHealth)", output)
        self.assertIn("0. Back to categories", output)

    def test_invalid_selection_and_eof(self):
        output = self.call(answer="99\n1\n999\n0\n0\n")
        self.assertEqual(output.count("Invalid selection."), 2)
        self.assertNotIn("RUN:", output)
        self.call(answer="1\n")

    def test_empty_toolkit(self):
        for path in self.tools.iterdir():
            if path.name != "Tools":
                path.unlink()
        output = self.call(answer="1\n0\n")
        self.assertIn("Invalid selection.", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
