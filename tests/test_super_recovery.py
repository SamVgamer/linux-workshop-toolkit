"""Exercise Super Recovery preflight without starting a recovery job."""

import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import super_recovery as recovery


class RecoveryOutputTests(unittest.TestCase):
    def test_creates_private_job_folders_in_the_reviewed_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "Recovery output"
            destination.mkdir()
            output, free = recovery.RecoveryOutput.inspect(destination)
            self.assertGreaterEqual(free, recovery.RESERVE)
            first = output.create_job()
            second = output.create_job()
            self.assertNotEqual(first, second)
            for job in (first, second):
                self.assertEqual(job.parent, destination)
                self.assertEqual(stat.S_IMODE(job.stat().st_mode), 0o700)

    def test_replacement_after_review_leaves_both_directories_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "output"
            destination.mkdir()
            output, _ = recovery.RecoveryOutput.inspect(destination)
            moved = destination.rename(Path(tmp) / "original")
            destination.mkdir()

            with self.assertRaisesRegex(ValueError, "output directory changed"):
                output.create_job()
            self.assertEqual(list(destination.iterdir()), [])
            self.assertEqual(list(moved.iterdir()), [])

    def test_free_space_is_rechecked_after_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            output, _ = recovery.RecoveryOutput.inspect(tmp)

            with patch.object(recovery, "available", return_value=recovery.RESERVE - 1):
                with self.assertRaisesRegex(ValueError, "Insufficient output space"):
                    output.create_job()
            self.assertEqual(os.listdir(tmp), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
