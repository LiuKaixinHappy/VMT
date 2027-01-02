"""Generate the paired A/B overview from verified run-fs.sh exports."""
import csv
from pathlib import Path

DOC=Path(__file__).resolve().parents[2]/'docs'


def read(suite):
    with (DOC/f'vmt-wake-cost-{suite}/results.csv').open(encoding='utf-8-sig') as f:
        data=list(csv.DictReader(f))
    assert len({r['checksum'] for r in data})==1
    rows={(r['variant'],r['policy'],r['wakeMode']):r for r in data}
    assert len(rows)==len(data)==8
    return rows


def panel(suite):
    rows=read(suite)
    base=rows['B0','round','0']
    software=rows['B0','round','1']
    target=rows['V8','predict','2']
    gate=rows['V8','inactive','2']
    b,s,t,g=[int(r['cycles']) for r in (base,software,target,gate)]
    out=f"""<article><h2>{suite.upper()} 组 · {int(base['toolCalls']):,} 轮通信</h2>
    <div class="numbers"><div>V8 组合比 EEVDF<b>{b/t:.5f}×</b></div>
    <div>比纯软件提示<b>{s/t:.5f}×</b></div>
    <div>比仅驻留提示<b>{g/t:.5f}×</b></div></div>
    <p>总周期变化 {(t/b-1)*100:+.2f}%，基线与组合相差 {abs(b-t):,} 周期。1.10× 对应最多 {b*10//11:,} 周期。组合发生 {target['hwSwaps']} 次硬件交接，Linux 换人 {int(target['osSwitches']):,} 次。</p>
    <section><table><tr><th>方案</th><th>总周期</th><th>比 EEVDF</th><th>比软件</th><th>Linux 换人</th><th>硬件交接</th><th>L2 未命中</th><th>DTLB 未命中</th></tr>"""
    for (v,p,m),r in rows.items():
        name=({'0':'EEVDF','1':'纯软件唤醒'}[m] if v=='B0' else v+' · '+{
              'predict':'驻留＋预测','inactive':'仅驻留提示','pair':'驻留＋成对搬运'}[p])
        c=int(r['cycles'])
        cls=' class="target"' if r is target else ''
        out+=f'<tr{cls}><td>{name}</td><td>{c:,}</td><td>{b/c:.5f}×</td><td>{s/c:.5f}×</td>'
        out+=''.join(f"<td>{int(r[k]):,}</td>" for k in ('osSwitches','hwSwaps','l2DemandMisses','dtlbMisses'))+'</tr>'
    return out+f"""</table></section><p><a href="vmt-wake-cost-{suite}/report.html">逐项说明与复测</a> · <a href="vmt-wake-cost-{suite}/results.csv">完整计数</a> · <a href="vmt-wake-cost-{suite}/raw.tar.gz">复核归档</a></p></article>"""


def main():
    page="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>跨进程 VMT 的收益来源</title><style>
body{margin:0;background:#f4f7fa;color:#173849;font:16px/1.7 system-ui}
header{background:#102f42;color:white;padding:2em 0}main,header div{width:min(1150px,92%);margin:auto}
h1{font-size:clamp(26px,4vw,40px);margin:.3em 0}h2{margin-top:1.6em}small{letter-spacing:2px;color:#7ae5d2}
p{max-width:950px}.numbers{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px}
.numbers div,section{background:white;border:1px solid #d7e3ea;border-radius:12px;padding:16px}
b{display:block;color:#086855;font-size:28px}section,pre{overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px}
td,th{padding:9px;text-align:right;border-bottom:1px solid #d7e5ea;font-variant-numeric:tabular-nums}
th:first-child,td:first-child{text-align:left}th{background:#e2eff4}.target{background:#daf5ed}a{color:#086855}
pre{background:#dfebf0;padding:16px}footer{padding:24px 0 60px}</style>
<header><div><small>ARM O3 · 2 GHz · 单核单槽 · LINUX 6.12</small>
<h1>跨进程 VMT 的收益来自哪里</h1>固定 16 个进程，分开衡量唤醒顺序、上下文驻留与访存换出。</div></header>
<main><h2>如何读这份报告</h2>
<p>绿色行是同一套 V8 驻留唤醒与访存预测策略。比值为参照组总周期除以本行周期，大于 1 表示加速。对 EEVDF 的比值衡量整套方案，对纯软件提示的比值衡量额外增量，对仅驻留提示的比值衡量开启访存预测换出的变化。不同策略会改变后续调度、缓存与中断，无法按比例直接拆分因果贡献。</p>"""
    page+=panel('b')+panel('a')
    page+="""<h2>OS 和硬件各自做了什么</h2>
<p>EEVDF 基线照常选人。软件提示在涉及已注册任务的跨地址空间唤醒时优先提名对端。驻留方案先查 VMT 的任务表，任一方命中才给出该提示。两种提示模式均启用 Linux 的 next buddy 路径并检查候选资格，仍按实际运行时间记账。硬件不接管系统调用。V8 和 V16 表示虚拟上下文容量，只有一个执行槽。</p>
<p>预测器使用已返回请求的历史延迟，扣除已经等待的周期，与预计交接成本比较。预测版采用普通寄存器操作。成对搬运版沿用 Hybrid 调度和双寄存器访存。仅驻留提示版禁止访存换出。Linux 换人计内核调度事件，硬件交接计组内换出与归还。两级未命中列均为整个窗口计数。</p>
<h2>验证范围</h2><p>每组同一内核和输入，关闭通用指令预取。每批执行 1,550 万条计算窗口指令和 16 次真实工具调用，另外重放通信。校验输入摘要、指令路径、输出、寄存器和记账。这是固定输入单次仿真，不能直接推断线上加速。A、B 两批共享计算窗口。硬件驻留查询通过两条 ISB 包夹的 EL1 读建模，未另计查表端口与电路开销。</p>
<pre>./run-fs.sh results/balanced --roi --sandbox --workers 16 --jobs 8 --wake-cost
./run-fs.sh results/workbench --roi --sandbox --workers 16 --jobs 8 --wake-cost</pre>
<footer><a href="vmt-wake-b/report.html">B 组唤醒消融</a> · <a href="vmt-fetch-b/report.html">B 组独立取指对照</a> · <a href="vmt-fetch-a/report.html">A 组独立取指对照</a></footer></main></html>"""
    (DOC/'vmt-wake.html').write_text(page,encoding='utf8')


if __name__=='__main__':
    main()
