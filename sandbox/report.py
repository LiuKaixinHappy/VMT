"""Generate the standalone cross-batch comparison from verified CSVs."""
import csv,json
from pathlib import Path
from calibrate import distance
here=Path(__file__).resolve().parent
docs=here.parent/'docs'
profile=json.loads((here/'profiles.json').read_text())
a,b,h=(profile[k] for k in ('original','balanced','heldout'))
def read(key):
    with (docs/('sandbox-'+key)/'results.csv').open(encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    if len(rows)!=9 or len({r['checksum'] for r in rows})!=1:
        raise ValueError('unmatched '+key)
    return {r['variant']:r for r in rows}
local,balanced=read('local'),read('balanced')
if not (local.keys()==balanced.keys() and len(local)==9):
    raise ValueError('unmatched variants')
def table(head,rows):
    return ('<div class="scroll"><table><thead><tr>'+''.join('<th>'+x+'</th>' for x in head)+
            '</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+x+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table></div>')
def bar(x):
    return f'<span class="bar" style="--w:{100*x:.2f}%">{100*x:.2f}%</span>'
def cycles(r):
    return f"{int(r['cycles']):,}"
def speed(r):
    v=float(r['speedup'])
    return f'<strong class="{"up" if v>1 else "down" if v<1 else ""}">{v:.4f}×</strong>'
def stats(x):
    return [cycles(x),speed(x),x['osSwitches'],x['osTickSwitches']]
def counts(r):
    return [f"{int(r[k]):,}" for k in ('osBlocked','hwSwaps','kccForwarded','dtlbMisses','committed')]
content="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SWE-bench 沙箱实验 · 两组通信样本</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f8;color:#172c40;font:16px/1.7 system-ui,sans-serif}
main,header div{width:min(1100px,93%);margin:auto}header{background:#132b3e;color:white;padding:35px 0}h1{line-height:1.25;font-size:clamp(24px,4vw,41px);margin:15px 0}header small{color:#8ae4cf;letter-spacing:1px}header p{color:#d7e5ee;max-width:860px}h2{margin-top:36px;font-size:23px}p{max-width:960px}
.scroll{overflow:auto;background:white;border:1px solid #d6dee6;border-radius:12px}table{border-collapse:collapse;width:100%;font:14px/1.5 system-ui;font-variant-numeric:tabular-nums}td,th{text-align:right;white-space:nowrap;padding:10px 12px;border-bottom:1px solid #e5ebef}th{background:#e9eef2}td:first-child,th:first-child{text-align:left;font-weight:600}tr:hover{background:#edf9f6}.bar{display:block;min-width:95px;background:linear-gradient(to right,#bce6dc var(--w),transparent var(--w));padding:3px 7px}.up,a{color:#00664f}.down{color:#a44423}.note{border-left:4px solid #16745d;padding:12px 18px;background:#e5f3ee}footer{margin:34px 0 60px}code{word-break:break-word}a{font-weight:bold} @media print{.scroll{overflow:visible}td,th{font-size:10px;padding:4px}}</style>
<header><div><small>ARM O3 · 2 GHz · 单核单槽 · Linux 6.12</small><h1>SWE-bench 沙箱中的计算、工具与调度</h1>
<p>每批 16 个工作进程、16 个工具进程。统一运行 1,550 万条真实 pytest 计算指令和 16 次工具调用。两批改变通信轮次和内容，每批九种配置使用同一份只读镜像。</p></div></header><main>
<h2>01　两种通信样本下的总周期与加速比</h2>
<p>A 保留原先测试附近的 183 轮通信。B 使用分层抽取的 16 条轨迹，共 1,038 轮。每列加速比仅用本批 B0 周期除以当前周期。换人和时钟两列均以次数计。</p>"""
content+=table(['配置','A 周期','A 加速比','A 换人','A 时钟','B 周期','B 加速比','B 换人','B 时钟'],
               [[v,*stats(r),*stats(balanced[v])] for v,r in local.items()])
content+='''<p class="note">换人统计 Linux 实际更换任务的次数。时钟列记录公平调度器 task_tick 新置重调度标志后发生的非阻塞换人。它不能精确计数时间片耗尽。每项只运行一次，微小差异不宜解读为稳定收益。</p>
<h2>02　通信样本与独立验证集的距离</h2>
<p>固定 500 条 SWE-bench Verified 轨迹，按任务 ID 哈希保留 100 条用于验证。用其余 400 条按仓库配额抽取 B，按命令类别、会话长度与消息字节分布选样。下表按每轮命令开头分类，忽略前导注释和常见 cd。类别是近似标签，查看类包含 sed 和 cat 等可能修改文件的命令。</p>'''
categories=dict(view='浏览与文本处理',search='搜索',python='Python',test='测试入口',git='Git',build='编译入口',other='其他')
content+=table(['命令类别','A · 原样本','B · 分层样本','独立验证集'],[[name]+[bar(x['categories'].get(k,0)/x['actions']) for x in (a,b,h)] for k,name in categories.items()])
content+=f'''<p>类别占比的总变差距离从 <b>{distance(a,h):.3f}</b> 降至 <b>{distance(b,h):.3f}</b>。定义为各类别占比绝对差之和的一半，0 表示两组比例完全一致。该指标仅评价通信内容。</p>'''
content+=table(['分布 · P10 / P50 / P90','A','B','独立验证集'],[[name]+[' / '.join(map(str,x[k])) for x in (a,b,h)] for k,name in [('turns','每任务有效轮数'),('commandBytes','请求字节'),('responseBytes','返回字节')]])
content+='''<h2>03　分层样本的硬件和内核计数</h2>'''
content+=table(['配置','阻塞换出','VMT 交接','KCC 提前返回读包','DTLB 未命中','全部提交指令'],[[v,*counts(r)] for v,r in balanced.items()])
content+='''<p>VMT 在受控的用户态计算窗口内切换，KCC 在 Linux 上下文恢复时生效。全部提交指令还包括内核、进程通信和真实工具，允许随调度变化。硬件交接和读包均不能直接换算成节省周期。</p>
<h2>04　测到了什么</h2>
<p>16 个进程运行 CPython 解析和断言改写快照，窗口长 25 万至 400 万条。工具进程在 tmpfs 中写入修改后的测试文件，分别执行 8 次 sed、4 次 grep、2 次 Git 差异检查和 2 次 TinyCC 对独立 C 源文件的编译。输出由 ARM64 原生结果核对。6 对使用管道，5 对使用本机 TCP，5 对使用共享内存和 futex。</p>
<p>历史命令与观察内容作为通信数据重放。B 的通信轨迹与计算任务独立配对。工具比例、通道和计算长度是实验设计。尚未校准真实机器上的运行队列、长访存、调度原因或等待时间分布，未覆盖外网、LLM 推理、物理盘延迟及 Go 和 TypeScript 编译。</p>
<footer><a href="sandbox-local/report.html">A 九组详情</a>　<a href="sandbox-balanced/report.html">B 九组详情</a>　<a href="../sandbox/README.md">构建与复测</a></footer></main></html>'''
(docs/'sandbox.html').write_text(content)
