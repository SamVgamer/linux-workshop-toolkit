"""Image-only recovery and memory benchmark regression/integration tests."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
import image_recover as recover
import memory_benchmark as memory
import sensor_info as sensors


class RecoverTests(unittest.TestCase):
    def test_regular_image_only_and_no_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            image=folder/"image with spaces.dd"
            image.write_bytes(b"\0"*4096)
            path,fd,expected=recover.open_image(image)
            try:
                self.assertEqual(path,image)
                self.assertEqual(expected[2],4096)
                self.assertEqual(os.read(fd,4),b"\0"*4)
                with self.assertRaises(OSError):
                    os.write(fd,b"bad")
                args=recover.command(fd)
                self.assertEqual(args[-2],f"/proc/self/fd/{fd}")
                self.assertIn("partition_none",args[-1])
                self.assertIn("wholespace",args[-1])
                self.assertNotIn(str(image),args)
                output, _free = recover.RecoveryOutput.inspect(folder)
                run=recover.Recovery(path,fd,expected,output)
                run.verify_source()
                run.request_cancel()
                run.run()
                self.assertIsNone(run.job)
                self.assertEqual(image.read_bytes(),b"\0"*4096)
                image.write_bytes(b"x"*4096)
                with self.assertRaises(ValueError):
                    run.verify_source()
            finally:
                os.close(fd)
            with self.assertRaises(ValueError):
                recover.open_image(folder)
            with self.assertRaises(ValueError):
                recover.open_image("/dev/null")
            image.write_bytes(b"QFI\xfb"+b"\0"*4096)
            with self.assertRaises(ValueError):
                recover.open_image(image)

    def test_output_replacement_after_review_stops_before_photo_rec(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            image = folder / "source.dd"
            image.write_bytes(b"\0" * 4096)
            destination = folder / "output"
            destination.mkdir()
            output, _free = recover.RecoveryOutput.inspect(destination)
            moved = destination.rename(folder / "original output")
            destination.mkdir()

            path, fd, expected = recover.open_image(image)
            try:
                run = recover.Recovery(path, fd, expected, output)
                with patch.object(recover.subprocess, "Popen") as start:
                    run.run()
                start.assert_not_called()
                self.assertIn("output directory changed", run.reason)
                self.assertIsNone(run.job)
                self.assertEqual(list(destination.iterdir()), [])
                self.assertEqual(list(moved.iterdir()), [])
            finally:
                os.close(fd)

    def test_output_space_is_rechecked_after_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            output, _free = recover.RecoveryOutput.inspect(tmp)
            with patch.object(recover, "available", return_value=recover.RESERVE - 1):
                with self.assertRaisesRegex(ValueError, "Insufficient output space"):
                    with output.open():
                        self.fail("Preflight yielded a destination with insufficient space.")

    def test_counts_only_recovered_regular_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            (folder/"photorec.log").write_text("ignored")
            sub=folder/"recup_dir.1"
            sub.mkdir()
            (sub/"recovered.txt").write_text("hello")
            (sub/"link").symlink_to(folder/"photorec.log")
            self.assertEqual(recover.recovered_count(folder),(1,5))

    def test_completion_marker(self):
        self.assertTrue(recover.completed_marker(b"\x1b[4;2HRecovery completed.\x1b[0m"))
        self.assertFalse(recover.completed_marker(b"Pass 1 - Reading sector 12/200"))

    @unittest.skipUnless(os.environ.get("LWT_RECOVER_INTEGRATION")=="1","Real PhotoRec test explicitly enabled")
    def test_real_photorec_image_is_unchanged(self):
        # A synthetic, unpartitioned raw image containing one valid PNG.
        def chunk(kind,data):
            return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
        rows=b"".join(b"\0"+bytes((x*13+y*7)%256 for x in range(512)) for y in range(256))
        png=(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",512,256,8,0,0,0,0))+
             chunk(b"IDAT",zlib.compress(rows,0))+chunk(b"IEND",b""))
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            image=folder/"source with spaces.dd"
            image.write_bytes(b"\0"*1048576+png+b"\0"*(8*1048576-1048576-len(png)))
            original=hashlib.sha256(image.read_bytes()).hexdigest()
            path,fd,expected=recover.open_image(image)
            try:
                output, _free = recover.RecoveryOutput.inspect(folder)
                run=recover.Recovery(path,fd,expected,output)
                run.start()
                if not run.finished.wait(45):
                    run.request_cancel()
                    run.thread.join(10)
                    self.fail("PhotoRec did not finish the small scripted scan.")
                run.thread.join()
                detail=(run.job/"photorec.log").read_text(errors="replace")[-4000:] if run.job and (run.job/"photorec.log").exists() else ""
                self.assertIsNone(run.reason,detail)
                self.assertEqual(run.code,0,detail)
                self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(),original)
                recovered=list(run.job.glob("recup_dir.*/*.png"))
                self.assertTrue(any(p.read_bytes()==png for p in recovered),detail)
                self.assertGreaterEqual(run.files,1)
                self.assertGreaterEqual(run.bytes,len(png))
            finally:
                os.close(fd)


class MemoryBenchmarkTests(unittest.TestCase):
    def test_budget_and_commands(self):
        with patch.object(memory.load,"available_cpus",return_value=(0,2)), \
             patch.object(memory.load,"available_mib",return_value=4096):
            self.assertEqual(memory.check_budget((0,2)),256)
            with self.assertRaises(ValueError):
                memory.check_budget((0,0))
            with self.assertRaises(ValueError):
                memory.check_budget((1,))
            cmd=memory.bandwidth_command((0,2),"read")
            self.assertIn("--memory-block-size=64M",cmd)
            self.assertIn("--memory-scope=local",cmd)
            self.assertIn("--memory-total-size=0",cmd)
            self.assertIn("--time=10",cmd)
        with patch.object(memory.load,"available_cpus",return_value=(0,)), \
             patch.object(memory.load,"available_mib",return_value=500):
            with self.assertRaises(ValueError):
                memory.check_budget((0,))

    def test_scores(self):
        self.assertEqual(memory.bandwidth_score("128.00 MiB transferred (256.51 MiB/sec)\n"),256.51)
        self.assertIsNone(memory.bandwidth_score("[ 1s ] 1000.00 MiB/sec"))
        self.assertEqual(memory.latency_score("LWT latency_ns 93.521000 checksum 7\n"),93.521)
        self.assertIsNone(memory.latency_score("LWT latency_ns 0 checksum 7"))
        self.assertIsNone(memory.latency_score("unavailable"))

    def test_thermal_and_memory_reserve(self):
        run=memory.MemoryRun((0,),95.,100.,Path("/unused"))
        r=sensors.Reading("cpu","Tctl","cpu_sensor","°C",96.)
        with patch.object(memory.load,"cpu_temperature_readings",return_value={"cpu":r}):
            self.assertIn("96°C",run.safety())
        with patch.object(memory.load,"cpu_temperature_readings",return_value={}):
            self.assertIn("unavailable",run.safety())
        r=sensors.Reading("cpu","Tctl","cpu_sensor","°C",45.)
        with patch.object(memory.load,"cpu_temperature_readings",return_value={"cpu":r}), \
             patch.object(memory.load,"available_mib",return_value=100):
            self.assertIn("reserve",run.safety())

    @unittest.skipUnless(os.environ.get("LWT_MEMORY_INTEGRATION")=="1","Real native memory test explicitly enabled")
    def test_actual_backends(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary=memory.build_latency(Path(tmp))
            result=subprocess.run([str(binary),"1"],capture_output=True,text=True,timeout=10,check=True)
            self.assertGreater(memory.latency_score(result.stdout),0)
        cpu=memory.load.available_cpus()[0]
        for operation in ("read","write"):
            result=subprocess.run(memory.bandwidth_command((cpu,),operation,seconds=1,block=1),
                                  capture_output=True,text=True,timeout=15,check=True)
            self.assertGreater(memory.bandwidth_score(result.stdout),0,result.stdout)


if __name__=="__main__":
    unittest.main(verbosity=2)
