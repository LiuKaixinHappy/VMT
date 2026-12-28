"""Independent checks of ROI forensic data, apart from the full simulator run."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runner"))
from validate import matched, roi_window
from workloads import load_suite


LOG = """src/cpu/o3/vmt_roi.cc:98: info: VMT_ROI START tid=1 tick=500 pc=0x110 word=0xff410110 insts=5
VMT_ROI START tid=0 tick=8000 pc=0x200 word=0xff410110 insts=300
ROI_BARRIER 9500
VMT_ROI END tid=0 tick=12500 pc=0x210 word=0xff400110 insts=3
VMT_ROI END tid=1 tick=14000 pc=0x130 word=0xff400110 insts=7
END 14000 VMT ROI complete 0
"""


def parse(log=LOG):
    return roi_window(log, 2, 0xff410110, 14000, 4500, 500)


class MarkerTests(unittest.TestCase):
    def test_independent_arrivals_and_common_start(self):
        window, (first, second) = parse()
        self.assertEqual(window["barrier_tick"], 9500)
        self.assertEqual(window["final_tick"], 14000)
        self.assertEqual(first["insts"], 3)
        self.assertEqual(second["pre_insts"], 5)
        self.assertEqual(second["roi_start_tick"], 500)
        self.assertEqual(second["roi_end_pc"], "0x130")

    def test_untrustworthy_log(self):
        for original, changed in (
            ("ROI_BARRIER 9500", "ROI_BARRIER 500"),
            ("END 14000 VMT ROI complete 0", "END 14000 simulate() limit reached 0"),
            ("END tid=0", "END tid=1"),
            ("START tid=1", "START tid=0"),
            ("tick=12500", "tick=9000"),
            ("tick=14000", "tick=13500"),
            ("word=0xff400110", "word=0xff410110"),
            ("pc=0x110", "pc=0x111"),
            ("insts=7", "insts=0"),
            ("VMT_ROI END", "lost END"),
        ):
            with self.subTest(change=changed), self.assertRaises(ValueError):
                parse(LOG.replace(original, changed, 1))
        with self.assertRaises(ValueError):
            parse("7500: system.cpu: T0 : syscall Calling exit(0)\n" + LOG)

    def test_matching_total_is_not_sufficient(self):
        window, tasks = parse()
        for index, task in enumerate(tasks):
            task.update(index=index, pid=101+index, program="test", elf_sha256="a",
                        stdout_sha256="b", stderr_sha256="c")
        fifo = dict(window, mode="fifo", n=2, free_regs="equal", processes=tasks)
        vmt = dict(fifo, mode="vmt", processes=[dict(p) for p in tasks])
        vmt["processes"][0]["roi_end_tick"] += 500
        matched(fifo, vmt)
        for key, value in (("roi_end_pc","0x21c"), ("roi_start_pc","0x88"),
                           ("roi_start_tick",7500), ("pre_insts",299)):
            vmt["processes"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                matched(fifo, vmt)
            vmt["processes"][0][key] = tasks[0][key]
        vmt["processes"][0]["insts"] += 1
        vmt["processes"][1]["insts"] -= 1
        with self.assertRaisesRegex(ValueError, "insts"):
            matched(fifo, vmt)

    def test_input_includes_pure_bss_and_no_exit_elf(self):
        plan, _ = load_suite(ROOT / "tests/roi", 8)
        self.assertEqual([p["expected_insts"] for p in plan["mixed"]], [3080,24583] * 4)
