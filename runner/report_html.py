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


def report_fields(roi_start, ksim=False):
    if not roi_start:
        return FIELDS
    fields = dict(FIELDS)
    fields.update({
        "smt2_cycles": ("SMT2 参考", "ROI 周期 · 2 进程",
            "两个硬件线程只运行队列前两个进程的 ROI。相同负载共用这项参考，计算收益时用同批 FIFO 作基线。"),
        "fifo_cycles": ("FIFO 基线 N", "ROI 周期 · N 进程",
            "两个槽按队列顺序运行 N 段 ROI，进程提交 END 才让下一个进程补位。O3 核内指令仍可乱序执行。"),
        "vmt_cycles": ("VMT N", "ROI 周期 · N 进程",
            "相同的 N 段 ROI。符合条件的读请求阻塞提交、已等待至少 32 周期且有候补时，VMT 可主动换出。计入切换和寄存器搬运开销。"),
        "switches": ("主动换出", "ROI 内 · 次",
            "整批测量区间内 VMT 因长延迟读取主动换出的总次数。每个进程可以被换出多次。提交 END 后的补位单独统计。"),
        "roi_insts": ("ROI 指令", "条 · N 进程",
            "N 个进程从 START 之后到 END 之前提交的架构指令之和。预热、两个标记和末尾循环均不计入。FIFO 和 VMT 逐进程核对通过才显示。"),
    })
    if ksim:
        fields.update({
            "smt2_cycles": ("SMT2 参考", "窗口周期 · 2 进程",
                "只运行队列前两个进程的测量窗口。计算收益时使用同批 FIFO 周期。"),
            "fifo_cycles": ("FIFO 基线 N", "窗口周期 · N 进程",
                "两个执行槽按顺序运行 N 个切片。进程完成指定窗口，清理流水线后再补位。核内仍为 O3 乱序执行。"),
            "vmt_cycles": ("VMT N", "窗口周期 · N 进程",
                "VMT 运行同一批 N 个窗口。读请求阻塞提交、已等待至少 32 周期且有就绪候补进程时，可以主动换出。计入状态搬运和切换开销。"),
            "switches": ("主动换出", "测量窗口内 · 次",
                "VMT 因长延迟读取而主动换出的总次数。完成指定窗口后正常补位另计。"),
            "roi_insts": ("窗口指令", "条 · N 进程",
                "各进程在窗口里提交的架构指令数之和。按数量或 PC 停止时计入最后一条指令，标记指令不计入。"),
        })
    return fields


def headings(fields):
    return "".join(
        f'<th scope="col" title="{escape(note)}"><a href="#field-{key}">'
        f'{label}<small>{unit}</small></a></th>'
        for key, (label, unit, note) in fields.items())


def glossary(fields):
    return "".join(
        f'<div id="field-{key}"><dt>{label}<code>{key}</code></dt><dd>{escape(note)}</dd></div>'
        for key, (label, _, note) in fields.items())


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


def ksim_boundaries(row):
    """Show a representative validated trace for each distinct process rule."""
    traces = []
    seen = set()
    for run in sorted(row["runs"].values(), key=lambda run: -run["n"]):
        for p in run["processes"]:
            kind = p["stop_kind"]
            last = p["roi_end_pc"]
            if kind == "insts":
                rule = f'提交第 {show(p["insts"])} 条指令（{last}）时停止'
            elif kind == "pc":
                rule = f'第 {show(p["stop_hits"])} 次提交 {last} 时停止'
            else:
                rule = f'在 {last} 提交 0xff400110 后停止'
            entry = p.get("elf_entry_pc", p["roi_start_pc"])
            if p.get("start_kind") == "entry":
                launch = "从入口首条指令开始计数"
            else:
                launch = (f'先执行 {show(p["pre_insts"])} 条启动指令，' if p["pre_insts"] else "")
                launch += f'在 {p["roi_start_pc"]} 提交 START，从 {p["resume_pc"]} 开始计数'
            text = (f'{p["program"]}　ELF 入口 {entry}，{launch}，'
                    f'{rule}。共 {show(p["insts"])} 条，路径指纹 {p["path"]}。')
            if text not in seen:
                traces.append(f'<p>{escape(text)}</p>')
                seen.add(text)
    return "".join(traces)


def workload_guide(rows, notes, sizes, ksim=False):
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
        if ksim:
            description += ksim_boundaries(row)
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


def table_row(p, row, index, note, ksim=False):
    name, n = p["workload"], p["n"]
    roi = "roi_insts" in p
    finish = "完成测量窗口" if ksim else "提交 END " if roi else "退出"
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
            ("fifo_cycles", f"fifo{n}", f"FIFO 等进程{finish}后补位，完成全部 {n} 个进程"),
            ("vmt_cycles", f"vmt{n}", f"VMT 允许主动换出，完成相同的 {n} 个进程")):
        value = p[key]
        if value is None:
            cell("—", "本次运行未通过校验。请查看异常记录。")
        else:
            link = f'<a href="{p["raw"]}/{tag}/stats.txt">{show(value)}</a>'
            tip = f"{label}，共 {show(value)} 个整核周期。"
            if roi:
                run = row["runs"][tag]
                boundary = "最后终点" if ksim else "末次 END"
                tip += (f'\n（{boundary} {show(run["final_tick"])} − 屏障 {show(run["barrier_tick"])}）'
                        f' ÷ 500 = {show(value)} 周期。')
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
        f"进程{finish}后另有 {n-2} 次补位，未计入此列。\n原始计数为 system.cpu.vmt.switches。")
    cell(show(swaps), switch_tip)
    if roi:
        total = p["roi_insts"]
        tip = "配对未通过校验，无法确认共同指令数。"
        if total is not None:
            summands = " + ".join(show(proc["insts"]) for proc in row["runs"][f"fifo{n}"]["processes"])
            tip = (f"{summands} = {show(total)} 条。\nFIFO 和 VMT 逐进程一致，均排除预热和标记。"
                   "\n点击查看 processes.csv 中的每个进程。")
            cell(f'<a href="processes.csv">{show(total)}</a>', tip, link=True)
        else:
            cell("—", tip)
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


def render(dest, pairs, errors, results, descriptions, roi_start=0, ksim=False, sandbox=None):
    indexes = {row["workload"]:i for i, row in enumerate(results)}
    sizes = sorted({p["n"] for p in pairs})
    lines = []
    for p in pairs:
        i = indexes[p["workload"]]
        lines.append(table_row(p, results[i], i, descriptions.get(p["workload"], ""), ksim))
    valid = [p for p in pairs if not p["error"]]
    counts = (f'{len(valid)} 组有效，{sum(p["saved_cycles"]>0 for p in valid)} 组加速，'
              f'{sum(p["saved_cycles"]==0 for p in valid)} 组持平，'
              f'{sum(p["saved_cycles"]<0 for p in valid)} 组回退')
    problems = ""
    if errors:
        problems = '<section id="problems" class="problem"><h2>未通过校验的运行</h2>' + "".join(
            f'<p>{escape(e["workload"])}  {escape(e["run"])}</p><pre>{escape(e["message"])}</pre>'
            for e in errors) + '</section>'
    fields = report_fields(roi_start, ksim)
    if ksim:
        scope = ('<p class="roi"><strong>ksim 切片窗口</strong>　默认执行到首个实际提交的 '
                 '<code>0xff410110</code>。显式选用入口计时时，首条普通指令计入工作量。'
                 '所有进程到齐后统一计时，最后一个进程到达终点时停止。'
                 '结果仅适用于指定窗口。<a href="#loads">查看各切片起止位置</a></p>')
        timing = (
            '整批周期 =（最后一个终点的 tick − 共同起点的 tick）÷ 500。'
            '共同起点为 <code>barrier_tick</code>，最后终点为 <code>final_tick</code>。'
            '计入屏障释放后的取指、调度和切换开销。'
            '</p><p>在 <a href="processes.csv">processes.csv</a> 中，<code>elf_entry_pc</code> 是 ELF 入口，'
            '<code>entry_word</code> 是入口编码。<code>start_kind</code> 为 <code>marker</code> 时，'
            '启动阶段的 <code>pre_insts</code> 条指令及标记本身不计入工作量。为 <code>entry</code> 时，'
            '从第一条指令开始测量。<code>roi_start_pc</code> 是实际起点，<code>resume_pc</code> 是第一条计入测量的指令地址。'
            '</p><p><code>stop_kind</code> '
            '为 <code>insts</code> 时按每进程提交指令数停止，为 <code>pc</code> 时按地址和命中次数 '
            '<code>stop_hits</code> 停止，为 <code>marker</code> 时实际提交了 <code>0xff400110</code>。'
            '<code>roi_end_pc</code> 为最后提交的工作指令或结束标记地址。'
            '<code>path</code> 记录提交的 PC 和指令编码的顺序指纹。'
            'FIFO 与 VMT 必须逐进程核对终点、指令数、路径和输出，才计算收益。')
    elif roi_start:
        end = 0xff400110 if roi_start == 0xff410110 else 0xff410110
        scope = (f'<p class="roi"><strong>ROI 计时</strong>　<code>{roi_start:#x}</code> 开始 → '
                 f'<code>{end:#x}</code> 结束。全部进程到达起点后统一计时，最后一个进程提交终点时停止。</p>')
        timing = (
            '预热阶段按 FIFO 执行。每个进程提交 START 后让出执行槽，全部到齐后统一清零统计，'
            '保留缓存、TLB 和寄存器状态，按原队列顺序重新分配两个槽。'
            '整批周期 =（最后一个 END 的 tick − 共同起点的 tick）÷ 500。'
            '两个标记不计为工作指令，计时包含释放后的取指、调度和 END 提交开销。'
            '</p><p>在 <a href="runs.csv">runs.csv</a> 中，<code>barrier_tick</code> 是统一起点，'
            '<code>final_tick</code> 是最后一个终点。<a href="processes.csv">processes.csv</a> 中的 '
            '<code>roi_start_tick</code> 和 <code>roi_end_tick</code> 记录各进程提交标记的时刻，'
            '<code>pre_insts</code> 是预热指令数，<code>insts</code> 是实测指令数。'
            '进程提交 END 即完成，<code>exit_tick</code> 留空。')
    else:
        scope = ""
        timing = "从启动到最后一个进程退出，两个槽同时经历的周期只计一次。"
    analysis = ""
    if sandbox:
        if __package__:
            from .sandbox_html import dashboard
        else:
            from sandbox_html import dashboard
        analysis = dashboard(results, sizes, sandbox, errors)
    parts = {
        "title":"沙箱调度对比与尾延迟" if sandbox else "跨进程 VMT 的周期与收益",
        "analysis":analysis, "scope":scope, "timing":timing, "process_link":"进程与终点" if ksim else "进程与标记" if roi_start else "进程退出",
        "counts":counts, "headings":headings(fields), "rows":"".join(lines), "errors":problems,
        "glossary":glossary(fields), "examples":examples(valid, indexes),
        "workloads":workload_guide(results, descriptions, sizes, ksim),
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
