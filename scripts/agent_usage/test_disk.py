"""No lookups of real files, running agents or volumes."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import disk
import install_widget


class DiskTests(unittest.TestCase):
    def test_used_is_not_allocated(self):
        df = "Filesystem Size Used Free Capacity Mounted on\n/dev/test 200 130 40 77% /System/Volumes/Data"
        swap = "total = 2048.00M  used = 512.50M  free = 1535.50M  (encrypted)"
        with mock.patch.object(disk, "run", side_effect=[df, swap]), \
             mock.patch.object(disk, "swap_files", return_value=2**31), \
             mock.patch.object(disk, "readonly", side_effect=disk.sqlite3.Error):
            self.assertEqual(disk.sample(), {"free": 40 * 1024, "data": 130 * 1024,
                                             "swap": 2**31, "used": int(512.5 * 2**20)})
        self.assertEqual(disk.swap_used("used = 0.00M"), 0)
        with self.assertRaises(ValueError):
            disk.swap_used("unknown")

    def test_incomplete_measurement_is_not_zero(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            swap = root / "swapfile0"
            swap.write_bytes(b"test")
            (root / "swapfile1").symlink_to(swap)
            (root / "sleepimage").write_bytes(b"other")
            self.assertEqual(disk.swap_files(root), swap.stat().st_blocks * 512)
            (root / "linked").symlink_to(root)
            with mock.patch.object(disk, "HOME", root), mock.patch.object(
                disk, "run", side_effect=["314\tprivate\n", subprocess.TimeoutExpired("du", 15),
                                          subprocess.CalledProcessError(1, "du", output="3\tpartial")]
            ) as run:
                result = disk.folders({"link": root / "linked", "ok": root, "slow": root, "broken": root})
                self.assertEqual(result, {"ok": 314 * 1024})
                self.assertEqual(run.call_count, 3)

    def test_history_includes_worst_instant_and_separate_windows(self):
        def row(ts, free, swap, runs):
            return {"ts": ts, "values": {"free": free, "swap": swap, "runs": runs}}
        points = [row(100, 8, 7, 4), row(8000, 40, 4, 1),
                  row(9000, 21, 20, 6), row(9200, 35, 7, 2)]
        report = disk.summary(points)
        self.assertEqual(report["hour"]["delta"], {"free": -5, "swap": 3})
        self.assertEqual(report["hour"]["lowest"], points[2])
        self.assertEqual(report["day"]["lowest"], points[0])
        self.assertEqual(report["day"]["delta"]["free"], 27)
        self.assertFalse(disk.summary(points[:1])["hour"]["delta"])

    def test_scans_throttled_missing_data_and_bounded_log(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(
            disk, "sample", return_value={"free": 30, "data": 70}
        ), mock.patch.object(disk, "folders", side_effect=[{"t3": 3, "tmp": 5}, {"t3": 9}]) as scan:
            directory = Path(d)
            history = directory / "disk-history.jsonl"
            history.write_bytes(b"invalid" * 80000 + b'\n{"ts":10,"values":{"free":6}}\n')
            for offset in (0, 60, 900):
                with mock.patch.object(disk.time, "time", return_value=3 * disk.DAY + offset):
                    disk.collect(directory)
                report = json.loads((directory / "disk.json").read_text())
                self.assertEqual(report["system"]["day"]["since"], 3 * disk.DAY)
                if offset < 900:
                    self.assertFalse(report["folders"]["hour"]["delta"])
            self.assertEqual(scan.call_count, 2)
            self.assertEqual(report["folders"]["hour"]["delta"], {"t3": 6})
            self.assertLess(history.stat().st_size, 1024)
            self.assertNotIn(str(directory), history.read_text())

    def test_independent_background_job(self):
        job = install_widget.jobs()[install_widget.DISK]
        self.assertEqual(job["StartInterval"], 60)
        self.assertTrue(job["LowPriorityIO"])
        self.assertEqual(job["ProcessType"], "Standard")
        self.assertTrue(job["StandardErrorPath"].endswith("/disk.err"))
        self.assertEqual(list(install_widget.jobs())[-1], install_widget.DISK)
        self.assertTrue(job["ProgramArguments"][-1].endswith("/disk.py"))
