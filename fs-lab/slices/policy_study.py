"""Matched, fixed-input ablations for the RMS hardware scheduler."""
import csv
from html import escape
import json
import shlex
from statistics import median

NAMES={'round':'原轮转','pace':'间隔限制','reuse':'优先复用','hybrid':'组合'}


def experiments():
    return [('B0','round')]+[(v,p) for v in ('V8','V16') for p in NAMES]


def counters(log, policy):
    """Use only committed RMS streams. Held counts windows, not misses."""
    starts={}
    completed={}
    held=set()
    reused=set()
    durations=[]
    for line in log.splitlines():
        if not line.startswith(('RMS_BEGIN ','RMS_END ','RMS_ABORT ','VMT_REUSE ','VMT_HELD ')):
            continue
        event,s,*values=line.split()
        seq=int(s)
        if event=='RMS_BEGIN':
            starts[seq]=tuple(map(int,values))
        elif event=='RMS_ABORT':
            starts.pop(seq)
        elif event=='RMS_END':
            src,dst,stores,loads,start=starts.pop(seq)
            end=int(values[-1])
            if src:
                completed[seq]=(src,dst,stores+loads,end)
                durations.append((end-start)/500)
        elif event=='VMT_REUSE':
            if (policy not in ('reuse','hybrid') or seq in reused or seq not in completed or
                completed[seq][3]!=int(values[0])):
                raise ValueError(line)
            reused.add(seq)
        elif event=='VMT_HELD':
            if policy not in ('pace','hybrid') or seq in held or seq not in completed:
                raise ValueError(line)
            _,_,ops,end=completed[seq]
            if ops<32 or not 0<=int(values[0])-end<512*500:
                raise ValueError(line)
            held.add(seq)
    prev=None
    streak=0
    for seq,current in completed.items():
        if seq in reused:
            streak+=1
            if not prev or prev[2]<32 or current[:2]!=prev[1::-1] or streak>7:
                raise ValueError(f'invalid reuse {seq}')
        else:
            streak=0
        prev=current
    return dict(held=len(held),reused=len(reused),rmsCycles=sum(durations),
                rmsMedian=median(durations or [0]))


def save_csv(path,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        for row in rows:
            w.writerow({k:"'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v
                        for k,v in row.items()})


def evaluate(out,meta,measured):
    if len(meta['cases'])!=meta['planned']:
        raise ValueError('missing batches')
    rows=[]
    details=[]
    for key,item in meta['cases'].items():
        for v,policy in experiments():
            path=out/key/(v+'-'+policy)
            if 'dialogue' in item['jobs'][0] and (path/'input.sha256').read_text().strip()!=item['initrd']:
                raise ValueError('input mismatch')
            row,proc=measured(path,v,item['jobs'])
            log=(path/'run.log').read_text()
            if v.startswith('V') and ('VMT_POLICY '+policy+'\n') not in log:
                raise ValueError(path)
            if v=='B0':base=row
            if policy=='round':old=row
            if row['checksum']!=base['checksum'] or row['requests'] or 'rmsStreams' not in row:
                raise ValueError(path)
            row.update(name=key,policy=policy,speedup=base['cycles']/row['cycles'],
                       vsRound=old['cycles']/row['cycles'],**counters(log,policy))
            rows.append(row)
            details.extend(dict(name=key,variant=v,policy=policy,**p) for p in proc)
    save_csv(out/'results.csv',rows)
    save_csv(out/'processes.csv',details)
    (out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
    render(out,meta,rows)
    print('PASS',len(rows),'matched policy windows',out)


def render(out,meta,rows):
    html="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>跨进程 VMT 调度策略对照</title>
<style>
body{margin:0;background:#f6f7f9;color:#183246;font:16px/1.7 system-ui,sans-serif}
header{background:#122e40;color:white;padding:36px 0}
main,article{width:min(1230px,93%);margin:auto}
h1{margin:5px 0;font-size:clamp(25px,4vw,40px)}
h2{margin-top:32px;font-size:22px}header small{color:#92dfd3;letter-spacing:2px}
p{max-width:970px}section{overflow:auto;border:1px solid #dde3e9;border-radius:12px;background:white}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums;white-space:nowrap}
th,td{text-align:right;padding:10px;border-bottom:1px solid #e2e6ea}th{background:#e6ecf1}th:first-child,td:first-child{text-align:left}
tr:hover{background:#edf8f5}b,a{color:#00604c}em{color:#98411b;font-style:normal}
pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:14px;background:#e8eef1}
footer{margin:28px 0 60px}.note{background:#e3f3ef;padding:14px;border-left:3px solid #148471}
</style><header><article><small>ARM O3 · 2 GHz · 单核单槽 · LINUX 6.12</small>
<h1>跨进程 VMT 调度策略对照</h1>同一镜像、同一内核，按完成整批工作的模拟周期比较。</article></header><main>"""
    for key,item in meta['cases'].items():
        batch=[r for r in rows if r['name']==key]
        ref=batch[0]
        text=f"{len(item['jobs'])} 个计算窗口，共 {ref['units']:,} 条切片指令。"
        if 'liveCalls' in ref:
            text+=f"另有 {ref['liveCalls']} 次真实工具调用和 {ref['toolCalls']:,} 轮通信重放。"
        html+=f"<h2>{escape(key)}　{escape(item['label'])}</h2><p>{text} 各组路径及工作量一致。每项只运行一次，小幅差异需要重复验证。</p>"
        html+='<section><table><tr>'+''.join('<th>'+x+'</th>' for x in ['组别','总周期','比 EEVDF','比同容量轮转','Linux 换人','硬件交接','间隔拦截窗口','复用交接','DTLB 未命中','L2 需求未命中'])+'</tr>'
        for r in batch:
            label='B0 · EEVDF' if r['variant']=='B0' else r['variant']+' · '+NAMES[r['policy']]
            ratios=[]
            for k in ('speedup','vsRound'):
                tag='b' if r[k]>=1 else 'em'
                ratios.append(f"<{tag}>{r[k]:.5f}×</{tag}>")
            fields=[label,f"{r['cycles']:,}",*ratios]+[f'{r[k]:,}' for k in ('osSwitches','hwSwaps','held','reused','dtlbMisses','l2DemandMisses')]
            html+='<tr>'+''.join('<td>'+v+'</td>' for v in fields)+'</tr>'
        html+='</table></section>'
        html+='<p>加速比为参照周期除以本行周期。间隔拦截窗口指发生过至少一次抑制的交接后窗口，未保证当时一定有可选同伴。复用交接只统计已提交的优先交接。</p>'
        html+='<pre>initrd SHA-256  '+escape(item['initrd'])+'</pre>'
    html+='''<h2>策略如何工作</h2>
<p>保留原版 L2 未命中通知、就绪资格、EEVDF 额度及回滚。完成一次至少 32 个内部保存与恢复操作的交接后，间隔限制让当前进程先运行 512 周期再考虑下一次访存换出。优先复用尝试选取刚换出的进程，最多连续七次，随后按轮转队列选人。组合同时开启两项。小现场不启用这些提示。</p>
<p class="note">间隔限制不阻挡中断、Linux 调度、完成归还或额度到期归还。调度提示按零额外选择延迟建模，未进行电路综合。总周期包含内核和等待。DTLB 和 L2 计数覆盖完整窗口，不能据此单独做因果归因。</p>
<h2>复测</h2>'''
    html+='<pre>'+escape(shlex.join(['./run-fs.sh',*meta['argv']]))+'</pre>'
    html+='<footer><a href="results.csv">全部计数</a>　<a href="processes.csv">逐进程证据</a></footer></main></html>'
    (out/'report.html').write_text(html,encoding='utf8')
