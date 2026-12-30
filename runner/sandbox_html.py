"""Self-contained dashboard. Keep numeric results available without a local HTTP server."""
from html import escape
import json
from pathlib import Path
import re


def number(value):
    if value is None:
        return "未达标"
    if value < .01:
        return f"{value:.4g}"
    return f"{value:,.3f}".rstrip("0").rstrip(".")


def change(a, b):
    if a is None or b is None:
        return "<td>—</td>"
    pct = 100 * (b/a - 1)
    tone = "win" if pct > 0 else "lose" if pct < 0 else "same"
    return f'<td class="{tone}">{pct:+.1f}%</td>'


def dashboard(results, sizes, cfg, errors):
    groups, rows, options = [], [], []
    for row in results:
        name = escape(row["workload"])
        for n in sizes:
            group = row.get("sandbox", {}).get(str(n))
            if not group:
                rows.append(f'<tr><th>{name}</th><td>{n}</td><td colspan="8" class="bad">'
                            '<a href="#problems">对照不完整，未计算沙箱指标</a></td></tr>')
                continue
            idx = len(groups)
            groups.append(dict(workload=row["workload"], n=n, raw=row["raw"],
                               **{k: v for k, v in group.items() if k != "trials"}))
            options.append(f'<option value="{idx}">{name} · {n} 进程</option>')
            fifo, vmt, *others = group["metrics"]
            rr = max((m for m in others if m["policy"].startswith("RR ")),
                     key=lambda m: m["slo_qps"] or 0)
            f, v, r = [m["slo_qps"] for m in (fifo, vmt, rr)]
            label = escape(rr["policy"]) if r else "—"
            rows.append(f'<tr><th><a href="#sandbox-detail" data-group="{idx}">{name}</a></th>'
                        f'<td>{n}</td><td>{number(group["slo_us"])}</td><td>{number(f)}</td>'
                        f'<td>{number(r)}<small> {label}</small></td><td><b>{number(v)}</b></td>'
                        f'{change(f, v)}{change(r, v)}<td>{vmt["speedup"]:.3f}×</td>'
                        f'<td>{vmt["earlier"]} / {vmt["later"]}</td></tr>')
    target = (f'业务目标 P99 ≤ {number(cfg["slo_us"])} µs' if "slo_us" in cfg else
              '示例目标为该行 FIFO 整批时间的 4 倍，各行门槛不同。可在 sandbox.json 填写 slo_us')
    arrivals = {"burst":"整批泊松到达", "poisson":"逐请求泊松到达，按顺序集齐 N 个",
                "trace":"按输入时间戳缩放间隔，按顺序集齐 N 个"}[cfg["arrival"]]
    runs = ("一条时间序列" if cfg["arrival"] == "trace" else
            f'{len(cfg["seeds"])} 组种子（{", ".join(map(str, cfg["seeds"]))}）')
    params = dict(rows="".join(rows), options="".join(options), target=target, arrivals=arrivals,
                  samples=f'{cfg["samples"]:,}', warmup=f'{cfg["warmup"]:,}', runs=runs,
                  disabled="" if groups else "hidden",
                  warning=(f'<a class="problem" href="#problems">有 {len(errors)} 项异常，查看详情</a>'
                           if errors else ""),
                  payload=json.dumps(groups, ensure_ascii=True, separators=(",", ":"),
                                     allow_nan=False).replace("<", r"\u003c"))
    template = Path(__file__).with_name("sandbox.html.in").read_text(encoding="utf-8")
    return re.sub(r"{{([a-z_]+)}}", lambda m: params[m[1]], template)
