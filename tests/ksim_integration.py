"""Exercise the packaged simulator on non-PT_LOAD markers, including failed replays."""
import csv
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from roi_integration import ROOT, simulate

FIX = ROOT / "tests/ksim"
SAVED = json.loads((FIX / "ksim.json").read_text())["slices"]["saved.elf"]


def word(elf, offset, opcode):
    return elf[:offset] + struct.pack("<I", opcode) + elf[offset+4:]


def diagnostics(path):
    return json.loads(subprocess.check_output([sys.executable, "-B", str(ROOT/"scripts/inspect_ksim.py"),
                                              "--json", "--logs", str(path)]))


def check_starts(tmp):
    """An executed launcher, an unmarked job and a direct dump share one barrier."""
    fixtures = ROOT / "tests/ksim-start"
    out, pairs = simulate(tmp / "starts", fixtures, "4", "8", "--ksim", ticks=12_000_000)
    assert len(pairs) == 8 and all(pair["status"] == "OK" for pair in pairs)
    with (out / "processes.csv").open(encoding="utf-8-sig") as stream:
        procs = list(csv.DictReader(stream))
    assert len(procs) == 104
    for proc in procs:
        name = Path(proc["program"]).stem
        assert proc["elf_entry_pc"] == "0x401270"
        if name == "launcher":
            assert proc["entry_word"] == "0xd2a00817" and proc["pre_insts"] == "4"
            assert proc["roi_start_pc"] == "0x401288" and proc["resume_pc"] == "0x40128c"
            assert proc["start_kind"] == "marker" and proc["insts"] == "389"
        elif name == "unmarked":
            assert proc["entry_word"] == "0xd2a00817" and proc["start_kind"] == "entry"
            assert proc["resume_pc"] == "0x401270" and proc["insts"] == "392"
        else:
            assert proc["start_kind"] == proc["stop_kind"] == "marker"
            assert proc["pre_insts"] == "0" and proc["resume_pc"] == "0x401274"
    assert "先执行 4 条启动指令" in (out / "report.html").read_text()
    mixed, = diagnostics(out / "raw/004/vmt4")
    assert mixed["entries"] == {"0":"0x401270"} and mixed["starts"]["1"] == "0x401288"
    assert mixed["pre_insts"]["1"] == 4 and mixed["first"]["1"] == "0x40128c"

    cli = tmp / "startup-cli"
    cli.mkdir()
    shutil.copyfile(fixtures / "launcher.elf", cli / "slice.elf")
    _, pairs = simulate(tmp / "startup-pc", cli, "4", "--ksim", "--end-pc", "0x4012a8",
                        "--end-hits", "97", ticks=4_000_000)
    assert int(pairs[0]["roi_insts"]) == 4 * (5 + 97 * 3)
    shutil.copyfile(fixtures / "unmarked.elf", cli / "slice.elf")
    _, pairs = simulate(tmp / "missing-start", cli, "4", "--ksim", "--insts", "1",
                        ticks=4_000_000, fail=True)
    assert "before START" in pairs[0]["error"] and not pairs[0]["speedup"]
    _, pairs = simulate(tmp / "entry-only", cli, "4", "--ksim", "--start-at-entry", "--insts", "1")
    assert int(pairs[0]["roi_insts"]) == 4

    # Move START to an explicitly restored page. There is no file-backed
    # START in executable PT_LOAD, and the low launcher jumps via x16.
    high = word((FIX / "saved.elf").read_bytes(), 0x1270, 0xd2a00817)
    (cli / "slice.elf").write_bytes(word(high, 0x5000, 0xff410110))
    (cli / "ksim.json").write_text(json.dumps({"slices":{"slice.elf":SAVED}}))
    high_out, pairs = simulate(tmp / "high-start", cli, "4", "--ksim", ticks=8_000_000)
    assert int(pairs[0]["roi_insts"]) == 4 * 205
    record, = diagnostics(high_out / "raw/001/fifo4")
    assert set(record["starts"].values()) == {"0x7f12345000"}
    assert set(record["pre_insts"].values()) == {2}
    assert set(record["first"].values()) == {"0x7f12345004"}
    assert set(record["ends"].values()) == {"0x7f12345044"}


def run(tmp):
    check_starts(tmp)
    out, pairs = simulate(tmp / "positive", FIX, "4", "8", "--ksim", ticks=150_000_000)
    expected = {"count":385, "pc":292, "chase":771, "saved":207}
    assert len(pairs) == 10
    for pair in pairs:
        n, name = int(pair["n"]), pair["workload"]
        work = n * expected[name] if name != "mixed" else n // 4 * sum(expected.values())
        assert pair["status"] == "OK" and int(pair["roi_insts"]) == work
        if name == "chase":
            assert int(pair["switches"]) > 0
        elif name != "mixed":
            assert pair["fifo_cycles"] == pair["vmt_cycles"]
    with (out / "processes.csv").open(encoding="utf-8-sig") as f:
        tasks = list(csv.DictReader(f))
    assert len(tasks) == 130
    for task in tasks:
        name = Path(task["program"]).stem
        assert int(task["insts"]) == expected[name] and int(task["pre_insts"]) == 0
        assert not task["exit_tick"] and task["path"]
        assert int(task["resume_pc"], 16) == int(task["roi_start_pc"], 16) + 4
        if name == "saved":
            assert task["stop_kind"] == "marker" and task["roi_end_pc"] == "0x7f12345044"
        elif name == "pc":
            assert task["stop_kind"] == "pc" and task["roi_end_pc"] == "0x401280"
            assert task["stop_hits"] == "97"
        else:
            assert task["stop_kind"] == "insts"
    html = (out / "report.html").read_text()
    assert "ksim 切片窗口" in html and "0x7f12345044" in html and "第 97 次" in html
    logs = diagnostics(out)
    assert len(logs) == 25 and all(row["stats_blocks"] == 1 and row["vmtKsim"] and
                                    len(row["starts"]) == len(row["first"]) == row["threads"] and
                                    len(row["ends"]) + len(row["stops"]) == row["threads"]
                                    for row in logs)

    # Both CLI rules also work without a sidecar. The count ends in the
    # same commit group as younger instructions, including a faulting BRK.
    sample = (FIX / "count.elf").read_bytes()
    cli = tmp / "cli"
    cli.mkdir()
    (cli / "a.elf").write_bytes(sample)
    _, pairs = simulate(tmp / "pc", cli, "4", "--ksim", "--end-pc", "0x40127c", "--end-hits", "77")
    assert int(pairs[0]["roi_insts"]) == 4 * 231
    strict, pairs = simulate(tmp / "strict", cli, "4", "--roi", ticks=3_000_000, fail=True)
    assert "Missing ROI END" in pairs[0]["error"] and not pairs[0]["speedup"]
    assert all("START retired, missing END/STOP" in row["message"] for row in diagnostics(strict))
    for name, code in (("int",0xd2800002), ("ldp",0xa9401be5), ("stp",0xa9bf1be5)):
        (cli / f"{name}.elf").write_bytes(word(word(sample, 0x1274, code), 0x1278, 0xd4200020))
    _, pairs = simulate(tmp / "one", cli, "4", "--ksim", "--insts=1", ticks=8_000_000)
    assert len(pairs) == 4 and all(int(p["roi_insts"]) == 4 for p in pairs)

    # A genuine snapshot may specify a resume PC instead of branching from the stub.
    resumed = tmp / "resume"
    resumed.mkdir()
    shutil.copyfile(FIX/"saved.elf", resumed/"entry.elf")
    state = dict(SAVED, resume_pc="0x7f12345000", registers=dict(SAVED["registers"], x16=0))
    (resumed/"ksim.json").write_text(json.dumps({"slices":{"entry.elf":state}}))
    _, pairs = simulate(tmp / "restored", resumed, "4", "--ksim", ticks=8_000_000)
    assert int(pairs[0]["roi_insts"]) == 4 * 206

    broken = tmp / "bad"
    broken.mkdir()
    snapshot = (FIX / "saved.elf").read_bytes()
    cases = {
        "spin": (sample, {"instructions":9999}, "self-branch"),
        "early": (word(sample, 0x1278, 0xff400110), {"instructions":32}, "reached a reset"),
        "duplicate": (word(sample, 0x1278, 0xff410110), {"instructions":32}, "unexpected START"),
        "missing-page": (snapshot, dict(SAVED, maps=[]), "Page table fault"),
        "unreachable": (word(sample, 0x1288, 0x17ffffff),
                        {"end_pc":"0x401280","end_hits":129}, "Missing ksim STOP/END"),
    }
    manifest = {}
    for name, (elf, spec, _) in cases.items():
        (broken / f"{name}.elf").write_bytes(elf)
        manifest[f"{name}.elf"] = spec
    (broken / "ksim.json").write_text(json.dumps({"slices":manifest}))
    _, pairs = simulate(tmp / "negative", broken, "4", "--ksim", fail=True, ticks=4_000_000)
    assert len(pairs) == len(cases)
    for pair in pairs:
        label = Path(pair["workload"]).stem
        assert pair["status"] == "ERROR" and cases[label][2] in pair["error"], pair
        assert not any(pair[k] for k in ("saved_cycles", "speedup", "roi_insts", "time_saved_pct",
                                         "throughput_gain_pct"))
    print("ksim integration passed: entry, count, PC/hits, state, high END, mixed windows and failures.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="vmt-ksim-tests-") as work:
        run(Path(work))
