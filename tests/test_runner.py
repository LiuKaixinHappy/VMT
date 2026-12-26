"""Fast unit tests. The high-level smoke test also invokes real gem5."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runner"))
from workloads import resolve
from report import compare
from validate import EXIT, matched


class ExitTests(unittest.TestCase):
    def test_right_aligned_ticks_and_short_exits(self):
        trace = (" 281500: system.cpu: T0 : syscall Calling exit(0)...\n"
                 " 999999: system.cpu: T1 : syscall Calling exit_group(0)...\n"
                 "1000000: system.cpu: T2 : syscall Calling exitGroup(23)...\n")
        self.assertEqual(EXIT.findall(trace),[("281500","0","0"),("999999","1","0"),
                                             ("1000000","2","23")])


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.exe = self.root/"test name.elf"
        shutil.copyfile(ROOT/"workloads/bin/C0", self.exe)

    def setup_json(self, tasks):
        (self.root/"batches.json").write_text(json.dumps({"workloads":{"example":tasks}}))

    def test_published_queues(self):
        suite = resolve(ROOT/"workloads",8)
        self.assertEqual(len(suite),8)
        self.assertEqual([x["label"] for x in suite["bigmix"][:4]],
                         ["bin/L0","bin/C1","bin/L2","bin/C3"])
        self.assertEqual(suite["mem"][0]["expected_stdout"],"M0 56c07706\n")

    def test_raw_elf(self):
        row = resolve(self.root, 4)[self.exe.name]
        self.assertEqual(len(row),4)
        self.assertEqual(len(set(p["sha256"] for p in row)),1)

    def test_pattern(self):
        self.setup_json([self.exe.name, {"elf":self.exe.name,"args":["two words","--flag"]}])
        row = resolve(self.root,8)["example"]
        self.assertEqual([i["args"] for i in row],[[],["two words","--flag"]]*4)

    def test_duplicate_names(self):
        (self.root/"batches.json").write_text('{"workloads":{"a":[],"a":[]}}')
        with self.assertRaisesRegex(ValueError,"duplicate key"):
            resolve(self.root,8)

    def test_reject_host_and_dynamic_elf(self):
        original=self.exe.read_bytes()
        for offset, fragment in [(18,b"\x3e\x00"),(64,b"\x03\x00\x00\x00")]:
            corrupt=bytearray(original)
            corrupt[offset:offset+len(fragment)] = fragment
            self.exe.write_bytes(corrupt)
            with self.assertRaisesRegex(ValueError,"ELF|PT_INTERP"):
                resolve(self.root,4)

    def test_reject_escaped_path(self):
        for path in ("/etc/passwd","../../secret"):
            self.setup_json([path])
            with self.assertRaises(ValueError):
                resolve(self.root,4)

    def test_reject_wrong_hash(self):
        self.setup_json([{"elf":self.exe.name,"sha256":"0"*64}])
        with self.assertRaisesRegex(ValueError,"checksum mismatch"):
            resolve(self.root,4)

    def test_bad_args(self):
        self.setup_json([{"elf":self.exe.name,"args":"not a list"}])
        with self.assertRaisesRegex(ValueError,"array"):
            resolve(self.root,4)


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.work={"workload":"unit","raw":"raw/001","errors":{},
                   "runs":{"smt2":{"cycles":7},"fifo4":{"cycles":150},"vmt4":{"cycles":100}}}

    def test_same_queue_baseline(self):
        item = compare(self.work,4)
        self.assertEqual(item["speedup"],1.5)
        self.assertEqual(item["throughput_gain_pct"],50)
        self.assertEqual(item["saved_cycles"],50)
        self.assertAlmostEqual(item["time_saved_pct"],33.333333)
        self.assertEqual(item["smt2_cycles"],7)

    def test_negative_and_zero(self):
        self.work["runs"]["vmt4"]["cycles"]=300
        self.assertEqual(compare(self.work,4)["time_saved_pct"],-100)
        self.work["runs"]["vmt4"]["cycles"]=150
        self.assertEqual(compare(self.work,4)["throughput_gain_pct"],0)

    def test_do_not_report_partial_gain(self):
        self.work["errors"]["pair4"]="mismatched program output"
        self.assertIsNone(compare(self.work,4)["speedup"])
        self.assertEqual(compare(self.work,4)["status"],"ERROR")

    def test_detect_different_work(self):
        task = dict(index=0,pid=101,program='a',elf_sha256='sha',stdout_sha256='123',stderr_sha256='456',insts=10)
        a = dict(n=4,mode="fifo",free_regs="same",processes=[task]*4)
        b = dict(a,mode="vmt",processes=[task]*3+[dict(task,insts=9)])
        with self.assertRaisesRegex(ValueError,"insts"):
            matched(a,b)


if __name__ == "__main__":
    unittest.main()
