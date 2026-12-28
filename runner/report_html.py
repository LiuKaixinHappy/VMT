"""Static, self-contained HTML for the cycle report. All calculations use the CSV pairs."""
from __future__ import annotations

from html import escape
from pathlib import Path
import re
from tempfile import TemporaryDirectory


# Single source of truth for table headings, field links, hover text and glossary.
# Each key is also the real column name in pairs.csv.
FIELDS = {
    "workload": ("负载", "任务组合",
        "本行测试的程序或程序组合。同名负载使用同一队列，每行取队列的前 N 个任务。点名称可查看程序顺序。"),
    "n": ("进程 N", "个",
        "这一批要完成的逻辑进程总数。单核始终只有两个执行槽，4 个进程对应 2 倍超分，8 个进程对应 4 倍超分。"),
    "smt2_cycles": ("SMT2 参考", "周期 · 2 进程",
        "SMT2 表示一个核心同时运行两个硬件线程。这里只跑队列前两个进程。同一负载的 4、8 进程行共用这次结果，计算收益时不使用这一列。"),
    "fifo_cycles": ("FIFO 基线 N", "周期 · N 进程",
        "用两个槽跑完 N 个进程的总周期。先到先服务（FIFO）只规定进程补位顺序，进程退出后才补位。核内指令仍由 O3 乱序执行。"),
    "vmt_cycles": ("VMT N", "周期 · N 进程",
        "多个进程轮流使用两个执行槽，跑完同一批任务的总周期。符合条件的读请求阻塞提交、已等待至少 32 周期且有就绪候补进程时，VMT 可主动换出当前进程。总周期已计入切换和寄存器搬运开销。"),
    "saved_cycles": ("节省周期", "周期",
        "FIFO 周期 − VMT 周期。正数是少用的周期，负数的绝对值是多用的周期，0 表示两者用时相同。"),
    "speedup": ("加速比", "倍",
        "FIFO 周期 ÷ VMT 周期。大于 1× 表示加速，等于 1× 表示持平，小于 1× 表示回退。1.5× 代表吞吐提升 50%。"),
    "throughput_gain_pct": ("吞吐变化", "%",
        "（加速比 − 1）× 100%，也等于节省周期 ÷ VMT 周期 × 100%。衡量单位模拟时间能多完成或少完成多少工作。"),
    "time_saved_pct": ("时间节省", "%",
        "节省周期 ÷ FIFO 周期 × 100%。衡量完成同一批任务少用的时间比例。负数表示耗时增加，低于 −100% 说明耗时超过基线的两倍。"),
    "switches": ("主动换出", "次",
        "VMT 在整批运行中主动暂停进程、让出执行槽的总次数。一个进程可被多次换出。自然退出后的补位另计，换出越多并不保证越快。"),
}


def show(x):
    return f"{x:,}" if x is not None else "—"


def outcome(pair):
    if pair["error"]:
        return "bad"
    delta = pair["saved_cycles"]
    return "win" if delta > 0 else "lose" if delta < 0 else "same"


def headings():
    return "".join(
        f'<th scope="col" title="{escape(note)}"><a href="#field-{key}">'
        f'{label}<small>{unit}</small></a></th>'
        for key, (label, unit, note) in FIELDS.items())


def glossary():
    return "".join(
        f'<div id="field-{key}"><dt>{label}<code>{key}</code></dt><dd>{escape(note)}</dd></div>'
        for key, (label, _, note) in FIELDS.items())


def queue(row, n):
    for tag in (f"fifo{n}", f"vmt{n}"):
        run = row["runs"].get(tag, {})
        if run.get("processes"):
            return [p["program"] for p in run["processes"]]
    return []


def program_names(programs):
    if not programs:
        return "没有可核对的程序队列"
    if len(set(programs)) == 1:
        return f"{programs[0]} × {len(programs)} 个独立进程"
    return " → ".join(programs)


def workload_guide(rows, notes, sizes):
    items = []
    for i, row in enumerate(rows):
        name = row["workload"]
        sequences = [(n, queue(row, n)) for n in sizes]
        sequences = [(n, seq) for n, seq in sequences if seq]
        if sequences:
            n, seq = sequences[-1]
            order = f"{n} 进程顺序为 {program_names(seq)}"
            if len(sequences) > 1:
                order += f"。{sizes[0]} 进程行取前 {sizes[0]} 个"
        else:
            order = "本负载没有通过校验的完整队列，请查看异常记录。"
        description = f'<p>{escape(notes[name])}</p>' if notes.get(name) else ""
        items.append(f'<div id="load-{i}"><dt>{escape(name)}</dt>'
                     f'<dd>{description}<span>{escape(order)}</span></dd></div>')
    return "".join(items)


def metrics(p):
    """Display the substitution as well as the result, including negative savings."""
    f, v, delta = (show(p[k]) for k in ("fifo_cycles", "vmt_cycles", "saved_cycles"))
    return {
        "saved_cycles": (delta, f"{f} − {v}"),
        "speedup": (f'{p["speedup"]:.5f}×', f"{f} ÷ {v}"),
        "throughput_gain_pct": (f'{p["throughput_gain_pct"]:+.3f}%', f"{delta} ÷ {v} × 100%"),
        "time_saved_pct": (f'{p["time_saved_pct"]:+.3f}%', f"{delta} ÷ {f} × 100%"),
    }


def interpretation(p):
    """Explain a value in the context of this batch, with a direction and unit."""
    delta = p["saved_cycles"]
    if delta == 0:
        return dict.fromkeys(metrics(p), "两种调度耗时相同，吞吐量也相同。")
    cycles, gain, duration = ("少用", "提升", "缩短") if delta > 0 else ("多用", "下降", "增加")
    return {
        "saved_cycles": f"完成同一批任务，VMT 比 FIFO {cycles} {show(abs(delta))} 个整核周期。",
        "speedup": f'VMT 的吞吐量是同批 FIFO 的 {p["speedup"]:.5f} 倍。',
        "throughput_gain_pct": f'相对 FIFO，VMT 单位模拟时间完成的工作量{gain} '
                               f'{abs(p["throughput_gain_pct"]):.3f}%。',
        "time_saved_pct": f'相对 FIFO，VMT 完成同一批任务的时间{duration} '
                          f'{abs(p["time_saved_pct"]):.3f}%。',
    }


def table_row(p, row, index, note):
    name, n = p["workload"], p["n"]
    if not re.fullmatch(r"raw/[0-9]+", p["raw"]):
        raise ValueError("unexpected result directory")
    cells = []

    def cell(content, tip, *, css="", header=False, link=False):
        tag = "th" if header else "td"
        attrs = f' scope="row" data-count="{n} 进程"' if header else ""
        if css:
            attrs += f' class="{css}"'
        if not link:
            attrs += ' tabindex="0"'
        cells.append(f'<{tag}{attrs} title="{escape(tip)}">{content}</{tag}>')

    description = (note + "\n" if note else "") + program_names(queue(row, n))
    cell(f'<a href="#load-{index}">{escape(name)}</a>', description, header=True, link=True)
    cell(str(n), f"整批共 {n} 个进程，最多同时占用 2 个槽。超分倍数为 {n} ÷ 2 = {n//2} 倍。")

    for key, tag, label in (
            ("smt2_cycles", "smt2", "普通 SMT2 只执行前两个进程"),
            ("fifo_cycles", f"fifo{n}", f"FIFO 等进程退出后补位，完成全部 {n} 个进程"),
            ("vmt_cycles", f"vmt{n}", f"VMT 允许主动换出，完成相同的 {n} 个进程")):
        value = p[key]
        if value is None:
            cell("—", "本次运行未通过校验。请查看异常记录。")
        else:
            link = f'<a href="{p["raw"]}/{tag}/stats.txt">{show(value)}</a>'
            tip = f"{label}，共 {show(value)} 个整核周期。"
            if tag == "smt2":
                tip += "这项参考不参与收益计算。"
            cell(link, tip + "\n点击查看 stats.txt 中的 system.cpu.numCycles。", link=True)

    if p["error"]:
        for key in ("saved_cycles", "speedup", "throughput_gain_pct", "time_saved_pct"):
            cell("未通过" if key == "speedup" else "—", "这一对未通过校验，收益不计算。",
                 css="bad" if key == "speedup" else "")
    else:
        meanings = interpretation(p)
        for key, (value, expression) in metrics(p).items():
            tip = f"{expression} = {value}\n{meanings[key]}"
            cell(value, tip, css=outcome(p) if key == "speedup" else "")

    swaps = p["switches"]
    switch_tip = "没有可用的换出计数。" if swaps is None else (
        f"{n} 个进程合计主动换出 {show(swaps)} 次。"
        f"进程自然退出后另有 {n-2} 次补位，未计入此列。\n原始计数为 system.cpu.vmt.switches。")
    cell(show(swaps), switch_tip)
    return f'<tr id="row-{index}-{n}">' + "".join(cells) + "</tr>"


def examples(valid, indexes):
    if not valid:
        return '<p>本次没有通过核验的配对，暂时无法用实测值演算。</p>'
    # Prefer one gain and one loss from the current report, never canned numbers.
    candidates = [max(valid, key=lambda p: p["speedup"]), min(valid, key=lambda p: p["speedup"])]
    if outcome(candidates[0]) == outcome(candidates[1]):
        candidates.pop()
    cards = []
    for p in candidates:
        cls = outcome(p)
        label = {"win":"加速", "lose":"回退", "same":"持平"}[cls]
        name, n = p["workload"], p["n"]
        items = "".join(
            f"<dt>{FIELDS[key][0]}</dt><dd>{expr} = <strong>{value}</strong></dd>"
            for key, (value, expr) in metrics(p).items())
        if cls == "same":
            text = "总周期相同，因此吞吐和用时均未变化。"
        else:
            gain = "提升" if cls == "win" else "下降"
            duration = "缩短" if cls == "win" else "增加"
            text = (f'单位时间完成的工作量{gain} {abs(p["throughput_gain_pct"]):.3f}%，'
                    f'同一批任务的用时{duration} {abs(p["time_saved_pct"]):.3f}%。')
        cards.append(
            f'<div class="example {cls}"><h3><a href="#row-{indexes[name]}-{n}">'
            f'{escape(name)} · {n} 进程</a><span>{label}</span></h3>'
            f'<dl>{items}</dl><p>{text}</p></div>')
    return "".join(cards)


def render(dest, pairs, errors, results, descriptions):
    indexes = {row["workload"]:i for i, row in enumerate(results)}
    sizes = sorted({p["n"] for p in pairs})
    lines = []
    for p in pairs:
        i = indexes[p["workload"]]
        lines.append(table_row(p, results[i], i, descriptions.get(p["workload"], "")))
    valid = [p for p in pairs if not p["error"]]
    counts = (f'{len(valid)} 组有效，{sum(p["saved_cycles"]>0 for p in valid)} 组加速，'
              f'{sum(p["saved_cycles"]==0 for p in valid)} 组持平，'
              f'{sum(p["saved_cycles"]<0 for p in valid)} 组回退')
    problems = ""
    if errors:
        problems = '<section class="problem"><h2>未通过校验的运行</h2>' + "".join(
            f'<p>{escape(e["workload"])}  {escape(e["run"])}</p><pre>{escape(e["message"])}</pre>'
            for e in errors) + '</section>'
    parts = {
        "counts":counts, "headings":headings(), "rows":"".join(lines), "errors":problems,
        "glossary":glossary(), "examples":examples(valid, indexes),
        "workloads":workload_guide(results, descriptions, sizes),
    }
    template = Path(__file__).with_name("report.html.in").read_text(encoding="utf-8")
    # Substitute once so workload names containing template markers remain literal.
    page = re.sub(r"{{([a-z_]+)}}", lambda match: parts[match[1]], template)
    target = dest / "report.html"
    with TemporaryDirectory(dir=dest) as tmp:
        pending = Path(tmp) / target.name
        pending.write_text(page, encoding="utf-8")
        if target.is_file():
            pending.chmod(target.stat().st_mode & 0o666)
        pending.replace(target)
