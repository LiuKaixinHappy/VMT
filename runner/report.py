"""Cycle-based output. Failures stay visible but never yield a speedup."""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path
from html import escape

if __package__:
    from .report_html import render, show
    from .sandbox_tables import tables
else:
    from report_html import render, show
    from sandbox_tables import tables


def write_rows(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            # Keep file paths, labels and error messages as text when opened in Excel.
            w.writerow({k:"'"+v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
                        for k,v in r.items()})


def setup_failure(dest, message):
    """Surface input failures even when the launcher was opened from the desktop."""
    write_rows(dest/"errors.csv", ["workload","run","message","raw"],
               [dict(workload="", run="setup", message=message, raw="")])
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>沙箱评测未完成</title><style>
body{{margin:10vh auto;max-width:48em;padding:0 1em;color:#153848;font:16px/1.7 system-ui}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#fff0ea;padding:1em;color:#993619}}
</style><h1>沙箱评测未完成</h1><pre>{escape(message)}</pre>
<p>没有生成有效的沙箱比较。请按上面的错误检查负载目录、静态 AArch64 ELF、
<code>batches.json</code> 和可选的 <code>sandbox.json</code>。
容器中的 <code>/project/workloads</code> 指本次输入目录。</p>
<p>修正后重新启动 <code>sandbox.command</code>。<a href="errors.csv">下载错误记录</a></p></html>"""
    (dest/"report.html").write_text(page, encoding="utf-8")


def compare(row, n, roi_start=0):
    a = row["runs"].get(f"fifo{n}", {})
    b = row["runs"].get(f"vmt{n}", {})
    ref = row["runs"].get("smt2", {})
    pair_error = " | ".join(row["errors"][k] for k in (f"fifo{n}", f"vmt{n}", f"pair{n}")
                            if k in row["errors"])
    f, v = a.get("cycles"), b.get("cycles")
    r = dict(workload=row["workload"], n=n, smt2_cycles=ref.get("cycles"), fifo_cycles=f, vmt_cycles=v,
             saved_cycles=None, speedup=None, throughput_gain_pct=None, time_saved_pct=None,
             switches=b.get("switches"), status="ERROR" if pair_error else "OK",
             error=pair_error, raw=row["raw"])
    if roi_start:
        r["roi_insts"] = None
    if not pair_error:
        if not f or not v:
            raise ValueError("missing or zero cycle count")
        if roi_start:
            if not a.get("insts") or a["insts"] != b.get("insts"):
                raise ValueError("ROI instruction count mismatch")
            r["roi_insts"] = a["insts"]
        r.update(saved_cycles=f-v, speedup=round(f/v, 9), throughput_gain_pct=round((f/v-1)*100, 6),
                 time_saved_pct=round((1-v/f)*100, 6))
    return r


def report(dest: Path, results: list, sizes: list, *, descriptions=None, roi_start=0, ksim=False, sandbox=None):
    runs, processes, summary, pairs, errors = [], [], [], [], []
    columns = ["workload","smt2_cycles"]
    metrics = ["fifo_cycles","vmt_cycles","speedup","throughput_gain_pct","time_saved_pct","switches"]
    if roi_start:
        metrics.append("roi_insts")
    for n in sizes:
        columns.extend(f"{m}_{n}" for m in metrics)
    columns += ["status","raw"]
    scope = "ksim window" if ksim else "ROI" if roi_start else "Total"
    print(f"\n{scope} system.cpu.numCycles  |  speedup = FIFO(N) / VMT(N)")
    print("workload             SMT2   N       FIFO(N)        VMT(N)     speedup   throughput    time saved"
          + ("    window insts" if ksim else "    ROI insts" if roi_start else ""))
    for row in results:
        name = row["workload"]
        ref = row["runs"].get("smt2",{}).get("cycles")
        item = dict(workload=name, smt2_cycles=ref, raw=row["raw"],
                    status="ERROR" if row["errors"] else "OK")
        for k, run in row["runs"].items():
            raw = row["raw"] + "/" + k
            runs.append(dict(workload=name, tag=k, raw=raw, **{a:b for a,b in run.items() if a!="processes"}))
            for proc in run["processes"]:
                processes.append(dict(workload=name, tag=k, raw=raw, **proc))
        for k, message in row["errors"].items():
            errors.append(dict(workload=name, run=k, message=message, raw=row["raw"]))
        for n in sizes:
            p = compare(row,n,roi_start)
            pairs.append(p)
            item.update({f"{m}_{n}":p[m] for m in metrics})
            msg = "   ERROR" if p["status"] != "OK" else (
                f"  {p['speedup']:9.5f}x  {p['throughput_gain_pct']:+9.3f}%  {p['time_saved_pct']:+10.3f}%")
            if roi_start:
                msg += f" {show(p['roi_insts']):>12}"
            print(f"{name:<14} {show(ref):>10} {n:3d} {show(p['fifo_cycles']):>13} {show(p['vmt_cycles']):>13}{msg}")
        summary.append(item)
    write_rows(dest/"summary.csv",columns,summary)
    write_rows(dest/"pairs.csv",list(pairs[0]),pairs)
    run_fields = ["roi_start","roi_end","barrier_tick","final_tick"] if roi_start else []
    proc_fields = ["roi_start_pc","roi_end_pc","roi_start_tick","roi_end_tick","pre_insts"] if roi_start else []
    if sandbox:
        run_fields += ["quantum", "running_slots", "switch_slots", "rms_slots", "drain_slots", "empty_slots"]
        proc_fields += ["first_grant_tick"]
        for name, fields, records in tables(results):
            write_rows(dest/name, fields, records)
    if ksim:
        proc_fields += ["elf_entry_pc","entry_word","start_kind","resume_pc","stop_kind","stop_hits","path"]
    write_rows(dest/"runs.csv",["workload","tag","mode","n","cycles","ticks","insts","switches","exit_refills",
                                "free_regs","l2_misses",*run_fields,"raw"],runs)
    write_rows(dest/"processes.csv",["workload","tag","index","pid","program","insts","exit_tick","swaps",
                                     "running_slot_cycles","elf_sha256","stdout_sha256","stderr_sha256",
                                     *proc_fields,"raw"],processes)
    write_rows(dest/"errors.csv",["workload","run","message","raw"],errors)
    render(dest, pairs, errors, results, descriptions or {}, roi_start, ksim, sandbox)
    end_kind = "ksim windows" if ksim else "completed ROIs" if roi_start else "process exits"
    print(f"\n{len(runs)} validated simulations, {len(processes)} {end_kind}, "
          f"{len(pairs)} planned pairs, {len(errors)} errors. See report.html and summary.csv.")


def legacy_descriptions(results):
    """Only annotate pre-description reports whose actual ELF queues match the suite."""
    path = Path(__file__).resolve().parents[1] / "workloads" / "batches.json"
    if not path.is_file():
        return {}
    suite = json.loads(path.read_text(encoding="utf-8"))
    notes = {}
    for row in results:
        name = row["workload"]
        if name not in suite.get("descriptions", {}):
            continue
        jobs = suite["workloads"][name]
        if not all(isinstance(j, str) for j in jobs):
            continue
        expected = [(j, suite.get("checks", {}).get(j, {}).get("sha256")) for j in jobs]
        actual = [[(p["program"], p["elf_sha256"]) for p in run["processes"]]
                  for run in row["runs"].values()]
        if actual and all(queue and queue == expected[:len(queue)] for queue in actual):
            notes[name] = suite["descriptions"][name]
    return notes


def refresh(dest: Path):
    """Rebuild just report.html from a saved run. No simulation or CSV writes."""
    data = json.loads((dest / "results.json").read_text(encoding="utf-8"))
    results, sizes = data["results"], data["settings"]["sizes"]
    notes = data["descriptions"] if "descriptions" in data else legacy_descriptions(results)
    roi_start = data["settings"].get("roi_start", 0)
    pairs = [compare(row, n, roi_start) for row in results for n in sizes]
    errors = [{"workload":row["workload"], "run":tag, "message":message}
              for row in results for tag, message in row["errors"].items()]
    render(dest, pairs, errors, results, notes, roi_start, data["settings"].get("ksim", False),
           data["settings"].get("sandbox"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=refresh.__doc__)
    parser.add_argument("directory", type=Path, help="result directory containing results.json")
    directory = parser.parse_args().directory
    try:
        refresh(directory)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Updated {directory / 'report.html'}")
