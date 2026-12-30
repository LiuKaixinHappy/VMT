"""Reference selection, acceptance and fail-closed reporting without gem5 or Docker."""
import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"runner"))
from reproduction import overview, read, verify_metrics
from sandbox import configuration
from workloads import load_suite


class ReferenceTests(unittest.TestCase):
    def test_order_inputs(self):
        root = ROOT/"workloads"
        normal, _ = load_suite(root, 8)
        queues, _ = load_suite(root, 8, order=True)
        self.assertEqual(len(queues), 4)
        for n in (4, 8):
            expected = sorted(job["sha256"] for job in normal["bigmix"][:n])
            self.assertEqual(len({tuple(task["label"] for task in queue[:n])
                                  for queue in queues.values()}), 4)
            for tasks in queues.values():
                self.assertEqual(sorted(job["sha256"] for job in tasks[:n]), expected)
                self.assertTrue(all("expected_insts" in job and "expected_stdout" in job for job in tasks))
        cfg = configuration(root, order=True)
        self.assertEqual((cfg["slo_us"], cfg["rates_qps"]), (9000, list(range(250, 4001, 250))))

    def test_summary_tracks_partial_and_failed_runs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            states = {"standard": {"state": "running"}}
            overview(root, states)
            self.assertFalse(json.loads((root/"verification.json").read_text())["verified"])
            states["standard"] = {"state":"failed", "detail":"<script>bad()</script>"}
            overview(root, states)
            page = (root/"report.html").read_text()
            self.assertIn("&lt;script&gt;", page)
            self.assertNotIn("两套实验均通过复核", page)
            for name in ("standard", "order"):
                (root/name).mkdir()
                (root/name/"report.html").touch()
                states[name] = {"state":"ok"}
            overview(root, states)
            page = (root/"report.html").read_text()
            self.assertIn('href="order/report.html"', page)
            self.assertIn('href="standard/report.html"', page)
            self.assertTrue(json.loads((root/"verification.json").read_text())["verified"])

    def test_detect_reference_regression(self):
        expected = read(ROOT/"reference/sandbox.csv")
        self.assertEqual(len(expected), 120)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def write(name, rows):
                with (root/name).open("w", newline="", encoding="utf-8") as dest:
                    writer = csv.DictWriter(dest, fieldnames=list(rows[0]))
                    writer.writeheader()
                    writer.writerows(rows)

            for name, count, levels in (("order", 40, 16), ("standard", 80, 30)):
                metrics = [row.copy() for row in expected if row["suite"] == name]
                sweep = [dict(r, offered_qps=str(float(r["offered_qps"])+i))
                         for r in metrics for i in range(levels)]
                write("sandbox_metrics.csv", metrics)
                write("sandbox_sweep.csv", sweep)
                self.assertEqual(verify_metrics(root, name), count)
                sweep[0]["p99_us"] = "0"
                write("sandbox_sweep.csv", sweep)
                with self.assertRaisesRegex(ValueError, "p99_us"):
                    verify_metrics(root, name)
                metrics[0]["cycles"] = "1"
                write("sandbox_metrics.csv", metrics)
                with self.assertRaisesRegex(ValueError, "cycles"):
                    verify_metrics(root, name)
