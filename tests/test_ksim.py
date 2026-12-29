"""ksim ELF inspection, explicit state checks and per-thread retirement audit."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runner"))
from ksim import DUMP, RESET, configure, inspect, prepare
from workloads import load_suite
from validate import matched, roi_window

FIX = ROOT / "tests/ksim"
ELF = FIX / "count.elf"
SAVED = json.loads((FIX / "ksim.json").read_text())["slices"]["saved.elf"]
LOG = """VMT_ROI START tid=1 tick=500 pc=0x401270 word=0xff410110 insts=0
VMT_ROI START tid=0 tick=1000 pc=0x401270 word=0xff410110 insts=0
ROI_BARRIER 2000
VMT_KSIM FIRST tid=0 tick=2500 pc=0x401274
VMT_KSIM FIRST tid=1 tick=2500 pc=0x401274
VMT_KSIM STOP tid=0 tick=3000 pc=0x401280 by=pc hits=97 insts=292 path=0x2345
VMT_KSIM STOP tid=1 tick=4000 pc=0x401280 by=insts hits=0 insts=385 path=0x1234
END 4000 VMT ROI complete 0
"""
WINDOWS = [[0x401270, 0, 0x401280, 97, 0], [0x401270, 385, 0, 0, 0]]


def read(log=LOG, windows=WINDOWS, launches=None):
    return roi_window(log, 2, DUMP, 4000, 2000, 500, windows, launches)


class KsimInputs(unittest.TestCase):
    def test_ordinary_entry_is_never_a_synthetic_dump(self):
        fixtures = ROOT / "tests/ksim-start"
        launcher = fixtures / "launcher.elf"
        ks = prepare(launcher, {"instructions":389})
        self.assertEqual(ks["entry_word"], 0xd2a00817)
        self.assertFalse(ks["start_at_entry"])
        self.assertEqual(inspect(launcher)["markers"][hex(DUMP)]["executable_matches"], 2)
        unmarked = fixtures / "unmarked.elf"
        self.assertFalse(prepare(unmarked, {"instructions":1})["start_at_entry"])
        self.assertTrue(prepare(unmarked, {"start_at_entry":True, "instructions":1})["start_at_entry"])
        self.assertFalse(prepare(ELF, {"start_at_entry":True, "instructions":1})["start_at_entry"])
        with self.assertRaisesRegex(ValueError, "cannot redirect"):
            prepare(unmarked, {"start_at_entry":True, "instructions":1, "resume_pc":0x401274})
        with self.assertRaisesRegex(ValueError, "true or false"):
            prepare(unmarked, {"start_at_entry":"false", "instructions":1})

    def test_nonload_is_informational(self):
        info = inspect(ELF)
        self.assertTrue(info["entry_dump"])
        self.assertEqual(info["entry"], "0x401270")
        self.assertEqual(info["markers"][hex(DUMP)]["executable_matches"], 1)
        reset = info["markers"][hex(RESET)]
        self.assertEqual((reset["matches"], reset["executable_matches"]), (1, 0))
        self.assertFalse(reset["examples"][0]["in_pt_load"])
        self.assertEqual(reset["examples"][0]["section_va"], "0x7f12345004")
        with self.assertRaisesRegex(ValueError, "File bytes"):
            prepare(ELF, {})
        with self.assertRaisesRegex(ValueError, "outside executable"):
            prepare(ELF, {"end_pc":"0x7f12345004"})

    def test_no_section_table_or_wrong_entry(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "stripped.elf"
            binary = bytearray(ELF.read_bytes())
            binary[40:48] = bytes(8)
            binary[58:64] = bytes(6)
            path.write_bytes(binary)
            self.assertEqual(inspect(path)["markers"][hex(RESET)]["executable_matches"], 0)
            self.assertEqual(prepare(path, {"instructions":5})["window"], [0x401270,5,0,0,0])
            binary[0x1270:0x1274] = RESET.to_bytes(4, "little")
            path.write_bytes(binary)
            with self.assertRaisesRegex(ValueError, "entry 0x401270"):
                prepare(path, {"instructions":5})

    def test_per_input_window_and_registers(self):
        plan, _ = load_suite(FIX, 8)
        configure(FIX, plan)
        self.assertEqual([job["ksim"]["window"][1] for job in plan["mixed"]],
                         [771, 0, 385, 0] * 2)
        saved = plan["saved"][1]["ksim"]
        self.assertEqual(saved["maps"], [0x5000, 0x7f12345000, 80])
        self.assertEqual(saved["regs"], [0,85,1,86,16,0x7f12345000,30,0xabc,
                                         31,0x600,32,0x40000000,33,0x321])
        with self.assertRaisesRegex(ValueError, "not both"):
            configure(FIX, plan, "1")
        with self.assertRaisesRegex(ValueError, "requires"):
            configure(FIX, plan, end_hits="3")

    def test_invalid_boundaries(self):
        for bad in (0, -1, 0.2, "aaa", True, "0x10000000000000000"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                prepare(ELF, {"instructions":bad})
        for rule in ({"instructions":1, "end_pc":"0x401278"}, {"end_marker":False},
                     {"end_pc":"0x401271"}, {"instructions":2,"end_hits":2},
                     {"end_pc":"0x401270"}, {"end_pc":"0x401280","end_hits":0},
                     {"instructions":1, "resume_pc":"0x7f12345000"},
                     {"instructions":1, "unrecognized":0}):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                prepare(ELF, rule)

    def test_mapping_conflicts_and_registers(self):
        item, = SAVED["maps"]
        for maps in ([dict(item, offset=10**9)], [dict(item, vaddr="0x401888")],
                     [dict(item, vaddr=2**48-4)], [dict(item, size=0)], [item, item]):
            with self.subTest(maps=maps), self.assertRaises(ValueError):
                prepare(FIX/"saved.elf", dict(SAVED, maps=maps))
        for regs in ({"x31":0}, {"v1":2}, {"sp":-8}, {"nzcv":1}, {"x0":True}):
            with self.subTest(regs=regs), self.assertRaises(ValueError):
                prepare(FIX/"saved.elf", dict(SAVED, registers=regs))
        state = prepare(FIX/"saved.elf", dict(SAVED, resume_pc="0x7f12345000"))
        self.assertEqual(state["window"][-1], 0x7f12345000)


class KsimAudit(unittest.TestCase):
    def test_launcher_start_is_committed_and_resume_follows_it(self):
        meta = [{"entry_word":0xd2a00817}, {"entry_word":DUMP}]
        log = LOG.replace("VMT_ROI START tid=0 tick=1000 pc=0x401270 word=0xff410110 insts=0",
                          "VMT_KSIM PRE tid=0 tick=500 pc=0x401270\n"
                          "VMT_ROI START tid=0 tick=1000 pc=0x401288 word=0xff410110 insts=4")
        log = log.replace("tid=0 tick=2500 pc=0x401274", "tid=0 tick=2500 pc=0x40128c")
        run, (proc, _) = read(log, launches=meta)
        self.assertEqual(run["roi_start"], "0xff410110")
        self.assertEqual(proc["elf_entry_pc"], "0x401270")
        self.assertEqual(proc["roi_start_pc"], "0x401288")
        self.assertEqual(proc["pre_insts"], 4)
        for old, new in (("pc=0x40128c", "pc=0x401274"), ("insts=4","insts=0"),
                         ("VMT_KSIM PRE","absent"), ("PRE tid=0 tick=500","PRE tid=0 tick=1500"),
                         ("PRE tid=0 tick=500 pc=0x401270", "PRE tid=0 tick=500 pc=0x401274")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                read(log.replace(old,new,1), launches=meta)

    def test_markerless_first_instruction_is_included(self):
        meta = [{"entry_word":DUMP}, {"entry_word":0xd2a00817, "start_at_entry":True}]
        log = LOG.replace("VMT_ROI START tid=1 tick=500 pc=0x401270 word=0xff410110 insts=0",
                          "VMT_KSIM ENTRY tid=1 tick=0 pc=0x401270")
        log = log.replace("tid=1 tick=2500 pc=0x401274", "tid=1 tick=2500 pc=0x401270")
        run, (_, proc) = read(log, launches=meta)
        self.assertIsNone(run["roi_start"])
        self.assertEqual(proc["start_kind"], "entry")
        self.assertEqual(proc["resume_pc"], "0x401270")
        for bad in (log.replace("ENTRY tid=1 tick=0","ENTRY tid=1 tick=500"),
                    log.replace("tid=1 tick=2500 pc=0x401270","tid=1 tick=2500 pc=0x401274"), LOG):
            with self.assertRaises(ValueError):
                read(bad, launches=meta)
        with self.assertRaises(ValueError):
            read(log)

    def test_mixed_stop_rules(self):
        run, procs = read()
        self.assertIsNone(run["roi_end"])
        self.assertEqual(procs[0]["stop_hits"], 97)
        self.assertEqual(procs[1]["path"], "0x1234")
        self.assertEqual(procs[1]["resume_pc"], "0x401274")
        with self.assertRaisesRegex(ValueError, "unexpected .*ksim"):
            read(windows=None)

    def test_false_success(self):
        for old, new in (("hits=97","hits=96"), ("insts=385","insts=386"),
                         ("pc=0x401274","pc=0x401278"), ("tick=2500","tick=3500"),
                         ("insts=0","insts=1"), ("pc=0x401270","pc=0x401274"),
                         ("pc=0x401280","pc=0x401284"), ("path=0x1234", ""),
                         ("by=pc","by=insts"), ("tid=0 tick=3000","tid=1 tick=3000"),
                         ("VMT ROI complete","simulate() limit reached")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                read(LOG.replace(old, new, 1))

    def test_marker_requires_actual_commit(self):
        marker = LOG.replace("VMT_KSIM STOP tid=1 tick=4000 pc=0x401280 by=insts hits=0 insts=385 path=0x1234",
                             "VMT_ROI END tid=1 tick=4000 pc=0x7f12345044 word=0xff400110 insts=207\n"
                             "VMT_KSIM PATH tid=1 path=0x1234")
        _, tasks = read(marker, [WINDOWS[0], [0x401270,0,0,0,0]])
        self.assertEqual(tasks[1]["stop_kind"], "marker")
        with self.assertRaisesRegex(ValueError, "unexpected ksim END"):
            read(marker)

    def test_different_path_rejects_equal_count(self):
        window, procs = read()
        for i, p in enumerate(procs):
            p.update(index=i, pid=101+i, program="sample", elf_sha256="a",
                     stdout_sha256="b", stderr_sha256="c")
        fifo = dict(window, mode="fifo", n=2, free_regs="f", processes=procs)
        vmt = dict(fifo, mode="vmt", processes=copy.deepcopy(procs))
        matched(fifo, vmt)
        vmt["processes"][1]["path"] = "0xfeed"
        with self.assertRaisesRegex(ValueError, "path"):
            matched(fifo, vmt)
