#!/usr/bin/env python3
"""One CPU per invocation. A worker pool runs independent gem5 invocations."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import gzip
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from workloads import require, digest, load_suite
from ksim import DUMP, configure
from validate import ROI_WORDS, audit, matched
from report import report

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "experiment.py"
RELEASE = "37a3a76f294ab373e2871f650d06eb787960b0a0b92af98d89cb885564f1497c"
COMMON = ["--tlb", "tagged", "--l2", "256", "--latency", "50", "--dtlb", "64",
          "--walk", "40", "--miss", "32", "--switch", "0", "--asid", "2",
          "--rms", "cache", "--lanes", "2"]


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@contextmanager
def binary(opt):
    if opt.gem5:
        exe = opt.gem5.resolve()
        require(exe.is_file() and os.access(exe, os.X_OK), f"missing executable {exe}")
        yield exe
    else:
        with TemporaryDirectory(prefix="vmt-") as tmp:
            exe = Path(tmp) / "gem5.opt"
            with gzip.open(opt.runtime, "rb") as src, exe.open("wb") as dest:
                shutil.copyfileobj(src, dest)
            require(digest(exe) == RELEASE, "gem5.opt checksum mismatch")
            exe.chmod(0o700)
            yield exe


def execute(sim, out, mode, batch, max_ticks, timeout, roi_start=0):
    out.mkdir()
    write_json(out / "batch.json", batch)
    cmd = [str(sim), "--debug-flags=SyscallBase", "-d", str(out), str(SCRIPT),
           "--batch", str(out / "batch.json"), "--mode", mode, "--max-ticks", str(max_ticks), *COMMON]
    if roi_start:
        cmd.extend(["--roi-start", hex(roi_start)])
    write_json(out / "command.json", {"argv":cmd, "VMT_RMS_STRIDE_LINES":7})
    log_path = out / "gem5.log"
    with log_path.open("wb") as log:
        result = subprocess.run(cmd, env=dict(os.environ, VMT_RMS_STRIDE_LINES="7"),
                                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, timeout=timeout)
    if result.returncode:
        with log_path.open("rb") as log:
            log.seek(max(0, log_path.stat().st_size-16384))
            tail = log.read().decode(errors="replace").split("--- BEGIN LIBC BACKTRACE ---")[0]
            snippet = tail.strip()[-1000:]
        raise RuntimeError(f"gem5 returned {result.returncode}. {snippet}")
    data = audit(out, batch, mode, roi_start)
    write_json(out / "observed.json", data)
    return data


def measure(name, tasks, folder, sim, opt):
    folder.mkdir()
    write_json(folder / "workload.json", {"workload":name,"jobs":tasks})
    row = {"workload":name, "raw":str(folder.relative_to(opt.output)), "runs":{}, "errors":{}}
    for tag, n, mode in [("smt2",2,"smt")] + [
            (m+str(n),n,m) for n in opt.sizes for m in ("fifo","vmt")]:
        try:
            run = execute(sim, folder / tag, mode, tasks[:n], opt.max_ticks, opt.timeout, opt.roi_start)
            row["runs"][tag] = run
            print(f"{name}  {tag:>6}  {run['cycles']:>12,} cycles  "
                  f"{run['switches']:>8,} swaps" +
                  (f"  {run['insts']:,} window instructions" if opt.ksim else
                   f"  {run['insts']:,} ROI instructions" if opt.roi_start else ""), flush=True)
        except (ValueError, RuntimeError, OSError, KeyError, subprocess.TimeoutExpired) as error:
            message = str(error)
            row["errors"][tag] = message
            print(f"FAIL {name} {tag}: {message}", file=sys.stderr, flush=True)
    for n in opt.sizes:
        a = row["runs"].get(f"fifo{n}")
        b = row["runs"].get(f"vmt{n}")
        if a and b:
            try:
                matched(a, b)
            except ValueError as error:
                row["errors"][f"pair{n}"] = str(error)
                print(f"FAIL {name} N={n}: {error}", file=sys.stderr, flush=True)
    write_json(folder / "result.json", row)
    return row


def run(opt):
    require(opt.workers > 0 and opt.timeout > 0 and opt.max_ticks > 0, "limits must be positive")
    opt.sizes = [int(n) for n in opt.sizes.split(',')]
    opt.inputs, opt.output = opt.inputs.resolve(), opt.output.resolve()
    require(not any(opt.output.iterdir()), "choose an empty output directory")
    plan, descriptions = load_suite(opt.inputs, max(opt.sizes))
    if opt.ksim:
        require(opt.roi_start in (0, DUMP), "--ksim uses 0xff410110 as START")
        opt.roi_start = DUMP
        configure(opt.inputs, plan, opt.insts, opt.end_pc, opt.end_hits, opt.start_at_entry)
    else:
        require(not opt.start_at_entry and all(v is None for v in (opt.insts, opt.end_pc, opt.end_hits)),
                "slice options require --ksim")
    print(f"Loaded {len(plan)} workloads, N={opt.sizes}, each using 1 ArmO3CPU / 2 slots.")
    if opt.ksim:
        print("ksim: first committed 0xff410110 or explicitly selected ELF entry, common barrier. "
              "See raw/*/workload.json for exact rules.")
    elif opt.roi_start:
        print(f"ROI {opt.roi_start:#x} -> {ROI_WORDS[opt.roi_start]:#x}. "
              "Common start barrier, last committed end, no Linux exit required.")
    raw = opt.output / "raw"
    raw.mkdir()
    with binary(opt) as sim:
        meta = dict(architecture=platform.machine(), gem5_sha256=digest(sim),
                    config_sha256=digest(SCRIPT), sizes=opt.sizes, clock_ghz=2, slots=2,
                    workers=opt.workers, max_ticks=opt.max_ticks, timeout_s=opt.timeout,
                    common_flags=COMMON, stride_lines=7)
        if opt.ksim:
            meta.update(ksim=True, roi_start=DUMP, roi_end=None,
                        measurement="ksim_barrier_to_last_boundary")
        elif opt.roi_start:
            meta.update(roi_start=opt.roi_start, roi_end=ROI_WORDS[opt.roi_start],
                        measurement="roi_barrier_to_last_end")
        write_json(opt.output / "settings.json", meta)
        indexed = {}
        with ThreadPoolExecutor(max_workers=opt.workers) as pool:
            futures = {pool.submit(measure,name,tasks,raw/f"{index:03d}",sim,opt):index
                       for index,(name,tasks) in enumerate(plan.items(),1)}
            for future in as_completed(futures):
                indexed[futures[future]] = future.result()
        rows = [indexed[k] for k in sorted(indexed)]
    write_json(opt.output/"results.json", dict(settings=meta, results=rows, descriptions=descriptions))
    report(opt.output, rows, opt.sizes, descriptions=descriptions, roi_start=opt.roi_start, ksim=opt.ksim)
    return 1 if any(r["errors"] for r in rows) else 0


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inputs", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    binary_group = p.add_mutually_exclusive_group(required=True)
    binary_group.add_argument("--gem5", type=Path)
    binary_group.add_argument("--runtime", type=Path)
    p.add_argument("--sizes", choices=["4","8","4,8"], default="4,8")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--timeout", type=int, default=3600)
    p.add_argument("--max-ticks", type=int, default=50_000_000_000)
    p.add_argument("--roi-start", type=lambda word: int(word, 0), default=0,
                   choices=(0, *ROI_WORDS))
    p.add_argument("--ksim", action="store_true")
    p.add_argument("--start-at-entry", action="store_true")
    stop = p.add_mutually_exclusive_group()
    stop.add_argument("--insts")
    stop.add_argument("--end-pc")
    p.add_argument("--end-hits")
    return p.parse_args()


if __name__ == "__main__":
    try:
        sys.exit(run(parse()))
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"Input or runtime error: {exc}")
