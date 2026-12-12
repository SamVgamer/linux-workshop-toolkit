"""Isolated update-check tests with fake Git; no network or installer changes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest


@unittest.skipIf(os.geteuid() == 0, "Updater intentionally refuses root")
class UpdateCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tools = self.root / "toolkit" / "tools"
        self.tools.mkdir(parents=True)
        source = Path(__file__).resolve().parents[1] / "tools" / "ToolsUpdate"
        shutil.copy(source, self.tools / "ToolsUpdate")
        (self.tools.parent / "VERSION").write_text("1.0.0\n")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state = self.root / "state" / "linux-workshop-toolkit"
        self.state.mkdir(parents=True)
        self.log = self.root / "git.log"
        self.installed = self.root / "installed"
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "XDG_STATE_HOME": str(self.state.parent),
            "PATH": str(self.bin) + ":" + os.environ["PATH"],
            "LWT_TEST_LOG": str(self.log),
            "LWT_TEST_INSTALLED": str(self.installed),
            "LWT_TEST_VERSION": "1.0.1",
            "LWT_NO_UPDATE_CHECK": "0",
        }
        fake = self.bin / "git"
        fake.write_text(
            '#!/bin/bash\n'
            'set -eu\n'
            'if [[ $1 == -C ]]; then printf "%040d\\n" 1; exit 0; fi\n'
            'printf "clone:%s\\n" "${GIT_TERMINAL_PROMPT:-unset}" >> "$LWT_TEST_LOG"\n'
            '[[ ${LWT_TEST_FAIL:-0} == 0 ]] || exit 1\n'
            'dest=${!#}\n'
            'mkdir -p "$dest"\n'
            'printf "%s\\n" "$LWT_TEST_VERSION" > "$dest/VERSION"\n'
            'echo \'touch "$LWT_TEST_INSTALLED"\' > "$dest/install.sh"\n'
            'if [[ -n ${LWT_TEST_TARGET_ROOT:-} ]]; then\n'
            '  echo \'printf "%s\\n" "$LWT_TEST_VERSION" > "$LWT_TEST_TARGET_ROOT/VERSION"\' >> "$dest/install.sh"\n'
            'fi\n'
        )
        fake.chmod(0o755)

    def call(self, *args, answer="\n"):
        result = subprocess.run(
            ["bash", str(self.tools / "ToolsUpdate"), *args],
            input=answer, text=True, capture_output=True, env=self.env,
            timeout=25,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def stamp(self, name, age):
        (self.state / name).write_text(str(int(time.time()) - age) + "\n")

    def test_first_check_and_skip_update(self):
        result = self.call("--auto-check")
        self.assertIn("1.0.1", result)
        self.assertIn("new toolkit version", result)
        self.assertEqual(self.log.read_text(), "clone:0\n")
        self.assertFalse(self.installed.exists())
        self.assertTrue((self.state / "last-update-check").exists())
        self.call("--auto-check")
        self.assertEqual(self.log.read_text().count("clone"), 1)

    def test_seven_day_interval(self):
        self.stamp("last-update-check", 6 * 86400)
        self.call("--auto-check")
        self.assertFalse(self.log.exists())
        self.stamp("last-update-check", 7 * 86400 + 1)
        self.call("--auto-check")
        self.assertTrue(self.log.exists())

    def test_failure_retries_after_one_day(self):
        self.env["LWT_TEST_FAIL"] = "1"
        result = self.call("--auto-check")
        self.assertIn("unavailable", result)
        self.assertFalse((self.state / "last-update-check").exists())
        self.call("--auto-check")
        self.assertEqual(self.log.read_text().count("clone"), 1)
        self.stamp("last-update-attempt", 86401)
        self.env["LWT_TEST_FAIL"] = "0"
        self.call("--auto-check")
        self.assertEqual(self.log.read_text().count("clone"), 2)
        self.assertTrue((self.state / "last-update-check").exists())

    def test_manual_check_ignores_interval(self):
        self.stamp("last-update-check", 0)
        self.call()
        self.assertTrue(self.log.exists())

    def test_equal_and_older_versions_do_not_install(self):
        for version in ("1.0.0", "0.16.0"):
            self.env["LWT_TEST_VERSION"] = version
            result = self.call(answer="UPDATE\n")
            self.assertNotIn("new toolkit version", result)
            self.assertFalse(self.installed.exists())

    def test_reject_prerelease_payload(self):
        self.env["LWT_TEST_VERSION"] = "1.1.0-alpha"
        result = subprocess.run(
            ["bash", str(self.tools / "ToolsUpdate")],
            input="UPDATE\n", text=True, capture_output=True, env=self.env, timeout=25,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unrecognised stable version", result.stderr)
        self.assertFalse(self.installed.exists())

    def test_explicit_confirmation(self):
        self.call("--auto-check", answer="UPDATE\n")
        self.assertTrue(self.installed.exists())

    def test_explicit_channel_switch_requires_confirmation(self):
        self.env["LWT_TEST_VERSION"]="1.1.0-alpha"
        self.call("--channel","development")
        self.assertFalse(self.installed.exists())
        self.call("--channel","development",answer="UPDATE\n")
        self.assertTrue(self.installed.exists())

    def test_switch_back_to_stable_allows_downgrade(self):
        (self.tools.parent/"VERSION").write_text("1.1.0-alpha\n")
        self.env["LWT_TEST_VERSION"]="1.0.1"
        self.call("--channel","stable",answer="UPDATE\n")
        self.assertTrue(self.installed.exists())

    def test_downgrade_cleans_owned_integration_after_confirmed_install(self):
        root = self.tools.parent
        (root/"VERSION").write_text("1.2.0-alpha\n")
        self.env["LWT_TEST_VERSION"] = "1.1.0"
        self.env["LWT_TEST_TARGET_ROOT"] = str(root)
        self.env["XDG_DATA_HOME"] = str(self.root/"desktop")
        support = root/"support"
        support.mkdir()
        original = Path(__file__).resolve().parents[1]/"support"
        for name in ("desktop_entry.py", "desktop_integration.py"):
            shutil.copy(original/name, support/name)
        extension = Path(self.env["XDG_DATA_HOME"])/"nautilus-python/extensions/lwt_nautilus.py"
        extension.parent.mkdir(parents=True)
        extension.write_text("# X-LWT-Managed: " + ascii(str(root)) + "\n")
        other = extension.with_name("foreign.py")
        other.touch()
        launcher = self.tools/"SuperCompress"
        launcher.touch()
        bin_dir = self.root/".local/bin"
        bin_dir.mkdir(parents=True)
        link = bin_dir/"SuperCompress"
        link.symlink_to(launcher)
        self.call("--channel", "stable")
        self.assertTrue(extension.exists())
        self.assertTrue(link.exists())
        self.assertEqual((root/"VERSION").read_text().strip(), "1.2.0-alpha")
        self.call("--channel", "stable", answer="UPDATE\n")
        self.assertEqual((root/"VERSION").read_text().strip(), "1.1.0")
        self.assertFalse(extension.exists())
        self.assertFalse(link.is_symlink())
        self.assertTrue(other.exists())

    def test_development_auto_uses_separate_timer(self):
        (self.tools.parent/"VERSION").write_text("1.1.0-alpha\n")
        self.env["LWT_TEST_VERSION"]="1.1.1-alpha"
        self.stamp("last-update-check",0)
        self.call("--auto-check")
        self.assertTrue((self.state/"last-update-check-alpha").exists())

    def test_development_success_timer_exceeds_attempt_timer(self):
        (self.tools.parent/"VERSION").write_text("1.2.0-alpha\n")
        self.env["LWT_TEST_VERSION"]="1.2.0-alpha"
        self.stamp("last-update-check-alpha", 2 * 86400)
        self.stamp("last-update-attempt-alpha", 2 * 86400)
        self.call("--auto-check")
        self.assertFalse(self.log.exists())

    def test_opt_out(self):
        self.env["LWT_NO_UPDATE_CHECK"] = "1"
        self.call("--auto-check")
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
