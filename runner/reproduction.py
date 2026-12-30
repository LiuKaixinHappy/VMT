"""Replay the two published sandbox suites and check them against saved reference rows."""
from copy import copy
import csv
from html import escape
import json
import math
from pathlib import Path
import sys

from workloads import require

ROOT = Path(__file__).resolve().parents[1]
SUITES = {"standard": "标准负载", "order": "入队顺序"}


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def verify_metrics(out, suite, reference=ROOT/"reference/sandbox.csv"):
    """Check simulated counts exactly, allowing insignificant float rounding in replay."""
    def key(row):
        return row["workload"], row["n"], row["policy"]

    actual = read(out/"sandbox_metrics.csv")
    lookup = {key(m): m for m in actual}
    expected = [r for r in read(reference) if r["suite"] == suite]
    count = 80 if suite == "standard" else 40
    require(len(actual) == len(lookup) == len(expected) == count and
            set(lookup) == {key(r) for r in expected}, f"{suite}: strategy coverage mismatch")
    sweep = read(out/"sandbox_sweep.csv")
    require(len(sweep) == count * (30 if suite == "standard" else 16),
            f"{suite}: unexpected number of load points")
    points = {(key(p), float(p["offered_qps"])): p for p in sweep}
    for row in expected:
        identity = key(row)
        measured = lookup[identity]
        point = points.get((identity, float(row["offered_qps"])))
        require(point is not None, f"{suite} {identity}: missing reference rate")
        for field in ("cycles", "switches", "max_slowdown", "slo_us", "slo_qps", "p99_us"):
            observed = (point if field == "p99_us" else measured)[field]
            wanted = row[field]
            same = observed == wanted
            if observed and wanted and field not in ("cycles", "switches"):
                same = math.isclose(float(observed), float(wanted), rel_tol=1e-9, abs_tol=1e-9)
            require(same, f"{suite} {identity} {field}: expected {wanted!r}, got {observed!r}")
    print(f"{suite}: {count} sandbox reference rows verified.")
    return count


def overview(parent, results):
    """Keep the entry page usable even if one suite fails or verification is interrupted."""
    cards = []
    for name, title in SUITES.items():
        entry = results.get(name, {})
        state = entry.get("state", "pending")
        label = {"ok": "复核通过", "failed": "未通过", "running": "正在运行", "pending": "等待运行"}[state]
        desc = ("8 组负载，每组 4 和 8 进程。每种策略扫描 30 档输入速率。"
                if name == "standard" else
                "相同的长短任务按四种顺序入队。统一使用 9 ms 的示例 P99 目标。")
        report = parent/name/"report.html"
        link = f'<a href="{name}/report.html">打开{title}报告 →</a>' if report.is_file() else ""
        detail = escape(entry.get("detail", ""))
        cards.append(f'<section class="{state}"><b>{label}</b><h2>{title}</h2>'
                     f'<p>{desc}</p><p class="detail">{detail}</p>{link}</section>')
    verified = all(results.get(k, {}).get("state") == "ok" for k in SUITES)
    title = ("两套实验均通过复核" if verified else
             "实验未通过复核" if any(v["state"] == "failed" for v in results.values()) else "实验进行中")
    template = Path(__file__).with_name("reproduction.html.in").read_text(encoding="utf-8")
    (parent/"report.html").write_text(template.replace("{{title}}", title).replace("{{cards}}", "".join(cards)),
                                      encoding="utf-8")
    (parent/"verification.json").write_text(
        json.dumps({"verified": verified, "suites": results}, ensure_ascii=False, indent=2)+"\n",
        encoding="utf-8")


def reproduce(options, run):
    sys.path.insert(0, str(ROOT/"scripts"))
    from check_run import check

    require(options.sandbox and options.sizes == "4,8" and not options.ksim and not options.roi_start,
            "use bash sandbox.command --reproduce")
    root = options.output.resolve()
    require(not any(root.iterdir()), "choose an empty output directory")
    results = {}
    for name in SUITES:
        print(f"\n=== Sandbox reproduction: {name} ===", flush=True)
        opt = copy(options)
        opt.output, opt.order = root/name, name == "order"
        opt.output.mkdir()
        results[name] = {"state": "running"}
        overview(root, results)
        try:
            require(run(opt) == 0, "有仿真未通过，详见该套报告和 errors.csv。")
            check(opt.output, reference=not opt.order)
            count = verify_metrics(opt.output, name)
            runs = len(read(opt.output/"runs.csv"))
            jobs = len(read(opt.output/"processes.csv"))
            results[name] = dict(state="ok", simulations=runs, processes=jobs, reference_rows=count,
                                 detail=f"{runs} 次仿真 · {jobs} 个进程 · {count} 条沙箱参考记录匹配")
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            results[name] = dict(state="failed", detail=str(exc))
            print(f"FAIL {name}: {exc}", file=sys.stderr, flush=True)
            overview(root, results)
            return 1
        overview(root, results)
    print("PASS: both sandbox suites verified.", flush=True)
    return 0
