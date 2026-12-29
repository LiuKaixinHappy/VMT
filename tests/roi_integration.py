"""End-to-end checks using real gem5, marked slices and deliberate failures."""
from pathlib import Path
import csv
import json
import os
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "roi"


def simulate(parent, inputs, *flags, fail=False, ticks=50_000_000_000):
    env = dict(os.environ, VMT_OUTPUT_DIR=str(parent), VMT_MAX_TICKS=str(ticks))
    proc = subprocess.run([str(ROOT / "run.sh"), str(inputs), *flags], cwd=ROOT, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != int(fail):
        raise RuntimeError(proc.stdout[-3000:])
    output, = parent.iterdir()
    with (output / "pairs.csv").open(encoding="utf-8-sig") as f:
        pairs = list(csv.DictReader(f))
    if not fail:
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/check_run.py"), str(output)],
                       check=True)
        html = (output / "report.html").read_bytes()
        subprocess.run([sys.executable, "-B", str(ROOT / "runner/report.py"), str(output)], check=True)
        assert html == (output / "report.html").read_bytes()
        label = "窗口指令" if "--ksim" in flags else "ROI 指令"
        assert label in html.decode() and "进程自然退出" not in html.decode()
    return output, pairs


def main(tmp):
    out, pairs = simulate(tmp / "positive", FIXTURES, "4", "8", "--roi")
    expected = {"compute": 3080, "chase": 24583}
    assert len(pairs) == 6
    for pair in pairs:
        n, name = int(pair["n"]), pair["workload"]
        work = n * expected[name] if name != "mixed" else n // 2 * sum(expected.values())
        assert int(pair["roi_insts"]) == work and pair["status"] == "OK"
        if name == "chase":
            assert int(pair["switches"]) > 0
        if name == "compute":
            assert pair["fifo_cycles"] == pair["vmt_cycles"]
    with (out / "processes.csv").open(encoding="utf-8-sig") as f:
        tasks = list(csv.DictReader(f))
    assert len(tasks) == 78
    for task in tasks:
        name = Path(task["program"]).stem
        assert int(task["insts"]) == expected[name]
        assert int(task["pre_insts"]) == {"compute": 133, "chase": 49160}[name]
        assert not task["exit_tick"]
        assert int(task["roi_start_tick"]) < int(task["roi_end_tick"])

    def word(value):
        return struct.pack("<I", value)

    # This ELF has a skipped END on a predicted path, then the real pair.
    start, end, nop = map(word, (0xff410110, 0xff400110, 0xd503201f))
    binary = (FIXTURES / "compute.elf").read_bytes()
    assert binary.count(start) == 1 and binary.count(end) == 2
    begin, finish = binary.index(start), binary.rindex(end)

    def change(pos, value):
        return binary[:pos] + value + binary[pos + 4:]

    reverse = tmp / "reverse"
    reverse.mkdir()
    (reverse / "reverse.elf").write_bytes(binary[:begin] + end + binary[begin+4:finish] +
                                          start + binary[finish+4:])
    _, pairs = simulate(tmp / "reversed", reverse, "4", "--roi=reset-dump")
    assert int(pairs[0]["roi_insts"]) == 4 * 3080

    broken = tmp / "invalid"
    broken.mkdir()
    cases = {
        "wrong": (change(begin, end), "unexpected END"),
        "duplicate": (change(finish, start), "unexpected START"),
        "empty": (change(begin+4, end), "empty region"),
        "no-end": (change(finish, nop), "Missing ROI END"),
        "no-start": (change(begin, word(0x14000000)), "Missing ROI START"),
        "linux": ((ROOT / "workloads/bin/C0").read_bytes(), "Linux exit"),
    }
    for label, (code, _) in cases.items():
        (broken / f"{label}.elf").write_bytes(code)
    failed, pairs = simulate(tmp / "failures", broken, "4", "--roi", fail=True, ticks=30_000_000)
    assert len(pairs) == len(cases)
    results = json.loads((failed / "results.json").read_text())["results"]
    for row, pair in zip(results, pairs):
        diagnostic = cases[Path(row["workload"]).stem][1]
        assert set(row["errors"]) == {"smt2", "fifo4", "vmt4"}, row
        assert all(diagnostic in msg for msg in row["errors"].values()), row
        assert pair["status"] == "ERROR"
        assert not any(pair[k] for k in ("speedup", "saved_cycles", "roi_insts",
                                         "throughput_gain_pct", "time_saved_pct"))
    print("ROI integration passed: both marker orders, 2/4/8 processes, 6 failure cases.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="vmt-roi-tests-") as work:
        main(Path(work))
