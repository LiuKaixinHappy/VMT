"""Run the committed project from a shallow Git clone. Docker must be running."""
import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def check_clone(repository, both):
    # Use committed files only, with no dependence on build/ or cached input paths.
    with TemporaryDirectory(prefix="VMT 异机 ") as tmp:
        base = Path(tmp).resolve()
        root = base / "VMT"
        subprocess.run(["git", "clone", "--quiet", "--no-local", "--depth", "1",
                        "--single-branch", "--branch", "main", "--", repository, str(root)], check=True)
        assert not (root/"results").exists()
        assert not list((root/"runtime").glob("*.tar.gz"))
        for name in ("sandbox.command", "run.sh"):
            assert os.access(root/name, os.X_OK), name
        inputs = root / "inputs"
        assert [f.name for f in inputs.iterdir()] == ["README.txt"]
        # Use distinct tasks and fixed arrivals. Both VMT and RR should switch.
        for src, name in [("M0", "read.elf"), ("C1", "short.elf")]:
            shutil.copyfile(root / "workloads/bin" / src, inputs / name)
        (inputs / "batches.json").write_text(json.dumps({
            "workloads": {"mixed": ["read.elf", "short.elf"]}}), encoding="utf-8")
        (inputs / "sandbox.json").write_text(json.dumps({
            "samples": 1000, "warmup": 80, "seeds": [11], "slo_us": 500,
            "loads": [.4, .8, 1.2]}), encoding="utf-8")
        env = {k:v for k,v in os.environ.items() if not k.startswith("VMT_")}
        env["VMT_OPEN"] = "0"
        previous = None
        for arch in (["arm64", "amd64"] if both else [None]):
            if arch:
                env["VMT_RUNTIME_ARCH"] = arch
            before = set((root / "results").glob("*"))
            subprocess.run(["bash", str(root / "sandbox.command")], cwd=base,
                           env=env, check=True)
            out, = set((root / "results").glob("*")) - before
            subprocess.run([sys.executable, "-B", str(root / "scripts/check_run.py"), str(out)],
                           cwd=base, check=True)
            info = json.loads((out / "settings.json").read_text(encoding="utf-8"))
            if arch:
                assert info["architecture"] in (("aarch64", "arm64") if arch == "arm64"
                                                else ("x86_64", "amd64")), info["architecture"]
            assert info["sizes"] == [4, 8]
            assert 'id="sb-tail"' in (out / "report.html").read_text(encoding="utf-8")
            assert len(rows(out / "sandbox_sweep.csv")) == 30
            runs = rows(out / "runs.csv")
            assert len(runs) == 13 and {r["workload"] for r in runs} == {"mixed"}
            assert all(int(r["switches"]) > 0 for r in runs if r["mode"] in ("vmt", "rr"))
            values = {table: rows(out / table) for table in
                      ("pairs.csv", "runs.csv", "processes.csv", "sandbox_requests.csv")}
            if previous:
                for table, records in values.items():
                    assert previous[table] == records, f"cross-platform difference in {table}"
                print("ARM64 and AMD64 simulated counts, job timings and outputs match.")
            previous = values
        assert not subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"])
        print("Fresh Git clone passed.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repository", default=str(ROOT), help="trusted local repo or remote Git URL")
    cli.add_argument("--both", action="store_true", help="requires Docker support for both architectures")
    args = cli.parse_args()
    check_clone(args.repository, args.both)
