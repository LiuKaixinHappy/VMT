"""Cycle-based output. Failures stay visible but never yield a speedup."""
from __future__ import annotations
import csv
from html import escape
from pathlib import Path


def write_rows(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            # Keep file paths, labels and error messages as text when opened in Excel.
            w.writerow({k:"'"+v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
                        for k,v in r.items()})


def compare(row, n):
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
    if not pair_error:
        if not f or not v:
            raise ValueError("missing or zero cycle count")
        r.update(saved_cycles=f-v, speedup=round(f/v, 9), throughput_gain_pct=round((f/v-1)*100, 6),
                 time_saved_pct=round((1-v/f)*100, 6))
    return r


def show(x):
    return f"{x:,}" if x is not None else "—"


def report(dest: Path, results: list, sizes: list):
    runs, processes, summary, pairs, errors = [], [], [], [], []
    columns = ["workload","smt2_cycles"]
    metrics = ["fifo_cycles","vmt_cycles","speedup","throughput_gain_pct","time_saved_pct","switches"]
    for n in sizes:
        columns.extend(f"{m}_{n}" for m in metrics)
    columns += ["status","raw"]
    print("\nTotal system.cpu.numCycles  |  speedup = FIFO(N) / VMT(N)")
    print("workload             SMT2   N       FIFO(N)        VMT(N)     speedup   throughput    time saved")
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
            p = compare(row,n)
            pairs.append(p)
            item.update({f"{m}_{n}":p[m] for m in metrics})
            msg = "   ERROR" if p["status"] != "OK" else (
                f"  {p['speedup']:9.5f}x  {p['throughput_gain_pct']:+9.3f}%  {p['time_saved_pct']:+10.3f}%")
            print(f"{name:<14} {show(ref):>10} {n:3d} {show(p['fifo_cycles']):>13} {show(p['vmt_cycles']):>13}{msg}")
        summary.append(item)
    write_rows(dest/"summary.csv",columns,summary)
    write_rows(dest/"pairs.csv",list(pairs[0]),pairs)
    write_rows(dest/"runs.csv",["workload","tag","mode","n","cycles","ticks","insts","switches","exit_refills",
                                "free_regs","l2_misses","raw"],runs)
    write_rows(dest/"processes.csv",["workload","tag","index","pid","program","insts","exit_tick","swaps",
                                     "running_slot_cycles","elf_sha256","stdout_sha256","stderr_sha256","raw"],processes)
    write_rows(dest/"errors.csv",["workload","run","message","raw"],errors)
    render(dest, pairs, errors)
    print(f"\n{len(runs)} validated simulations, {len(processes)} process exits, "
          f"{len(pairs)} planned pairs, {len(errors)} errors. See report.html and summary.csv.")


def render(dest, pairs, errors):
    lines = []
    for p in pairs:
        n = p["n"]
        cls = "bad" if p["error"] else ("win" if p["saved_cycles"]>0 else "lose" if p["saved_cycles"]<0 else "same")
        def stat(tag,value):
            if value is None:
                return "—"
            return f'<a href="{p["raw"]}/{tag}/stats.txt">{show(value)}</a>'
        def percent(field):
            return "—" if p[field] is None else f'{p[field]:+.3f}%'
        rate = "未通过" if p["error"] else f'{p["speedup"]:.5f}×'
        lines.append(f"""<tr><th>{escape(p['workload'])}</th><td>{n}</td>
          <td>{stat('smt2',p['smt2_cycles'])}</td><td>{stat(f'fifo{n}',p['fifo_cycles'])}</td>
          <td>{stat(f'vmt{n}',p['vmt_cycles'])}</td><td>{show(p['saved_cycles'])}</td>
          <td class="{cls}">{rate}</td><td>{percent('throughput_gain_pct')}</td>
          <td>{percent('time_saved_pct')}</td><td>{show(p['switches'])}</td></tr>""")
    template = Path(__file__).with_name("report.html.in").read_text(encoding="utf-8")
    problems = ""
    if errors:
        problems = '<section class="problem"><h2>有未通过的运行</h2>' + "".join(
            f'<p>{escape(e["workload"])}  {escape(e["run"])}</p><pre>{escape(e["message"])}</pre>'
            for e in errors) + '</section>'
    valid = [p for p in pairs if not p["error"]]
    counts = f'{len(valid)} 组有效，{sum(p["saved_cycles"]>0 for p in valid)} 组加速，' \
             f'{sum(p["saved_cycles"]==0 for p in valid)} 组持平，{sum(p["saved_cycles"]<0 for p in valid)} 组回退'
    page = template.replace("{{counts}}",counts).replace("{{rows}}","".join(lines)).replace("{{errors}}",problems)
    (dest/"report.html").write_text(page,encoding="utf-8")
