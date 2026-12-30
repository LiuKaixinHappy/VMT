"""Exercise the public launcher and re-audit gem5, CSV and offline HTML."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def run(tmp, name, inputs, *options, fail=False):
    parent = tmp / name
    env = dict(os.environ, VMT_OPEN="0", VMT_OUTPUT_DIR=str(parent))
    cmd = [str(ROOT/"sandbox.command"), str(inputs), *options]
    proc = subprocess.run(cmd, cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != int(fail):
        raise RuntimeError(proc.stdout[-5000:])
    out, = parent.iterdir()
    html = out/"report.html"
    assert str(html) in proc.stdout
    before = html.read_bytes()
    subprocess.run([sys.executable, "-B", str(ROOT/"runner/report.py"), str(out)], check=True)
    assert before == html.read_bytes() and "P99" in before.decode()
    if not fail:
        subprocess.run([sys.executable, "-B", str(ROOT/"scripts/check_run.py"), str(out)], check=True)
        assert not read(out/"errors.csv")
    return out


def test(tmp):
    inputs = tmp/"测试 负载"
    inputs.mkdir()
    for name, elf in [("short","C0"), ("read","M1")]:
        shutil.copyfile(ROOT/"workloads/bin"/elf,inputs/name)
    (inputs/"batches.json").write_text(json.dumps({"workloads":{"mixed":["read","short"]}}))
    (inputs/"sandbox.json").write_text(json.dumps(dict(rr_cycles=[256,2048], arrival="poisson",
                                                     samples=1000, warmup=80, slo_us=1000,
                                                     loads=[.4,.8,1.2], seeds=[9,8])))
    out = run(tmp,"custom",inputs,"4","8")
    metrics = read(out/"sandbox_metrics.csv")
    assert len(metrics) == 10 and len(read(out/"sandbox_trials.csv")) == 60
    assert len(read(out/"sandbox_requests.csv")) == 60
    for m in metrics:
        assert (m["policy"] == "FIFO") == (int(m["switches"]) == 0), m
        if m["policy"] == "IDEAL":
            assert float(m["transfer_pct"]) == 0
        elif m["policy"] != "FIFO":
            assert float(m["transfer_pct"]) > 0
    runs = read(out/"runs.csv")
    assert sum(r["mode"] == "solo" for r in runs) == 2
    assert all(int(p["first_grant_tick"]) > 0 for p in read(out/"processes.csv") if int(p["index"]) > 1)
    data = out/"sandbox_metrics.csv"
    data.write_text(data.read_text(encoding="utf-8-sig").replace("FIFO", "wrong", 1))
    check = subprocess.run([sys.executable, "-B", str(ROOT/"scripts/check_run.py"),str(out)],
                           capture_output=True, text=True)
    assert check.returncode and "sandbox table mismatch" in check.stderr

    roi = tmp/"roi"
    roi.mkdir()
    shutil.copyfile(ROOT/"tests/roi/compute.elf", roi/"task.elf")
    (roi/"sandbox.json").write_text('{"measurement":"roi","rr_cycles":[256],"samples":1000}')
    out = run(tmp, "marked", roi, "4")
    assert any(int(r["switches"]) > 0 for r in read(out/"runs.csv") if r["mode"] == "rr")
    assert all(r["roi_end_tick"] and not r["exit_tick"] for r in read(out/"processes.csv"))

    ksim = tmp/"ksim"
    shutil.copytree(ROOT/"tests/ksim-start", ksim)
    (ksim/"sandbox.json").write_text('{"samples":1000,"rr_cycles":[64]}')
    (ksim/"batches.json").write_text(json.dumps({"workloads":{"window":["unmarked.elf","launcher.elf"]}}))
    out = run(tmp, "auto", ksim, "4")
    assert {p["start_kind"] for p in read(out/"processes.csv")} == {"marker", "entry"}

    broken = tmp/"broken"
    shutil.copytree(ROOT/"tests/io", broken)
    out = run(tmp,"io", broken, "4")
    assert len([r for r in read(out/"runs.csv") if r["mode"]=="solo"]) == 2
    path = broken/"batches.json"
    path.write_text(path.read_text().replace("A:v1a","broken"))
    out = run(tmp,"invalid", broken, "4", fail=True)
    assert not read(out/"sandbox_metrics.csv") and not read(out/"sandbox_sweep.csv")
    assert "对照不完整" in (out/"report.html").read_text()
    assert not read(out/"pairs.csv")[0]["speedup"]
    print("Sandbox integration passed.")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="vmt sandbox ") as folder:
        test(Path(folder).resolve())
