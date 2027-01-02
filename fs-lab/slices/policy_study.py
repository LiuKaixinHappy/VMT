"""Matched, fixed-input ablations for the RMS hardware scheduler."""
import csv
from html import escape
import json
import shlex
from statistics import median

NAMES={'round':'原轮转','pace':'间隔限制','reuse':'优先复用','hybrid':'组合'}


EXTRA={'predict':'等待预测','tlb':'DTLB 保留','regs':'寄存器复用','combined':'三项全开'}
CONTROL={'inactive':'禁止访存换出','bounded':'成本封顶'}
NAMES.update(EXTRA)
NAMES.update(CONTROL)


def experiments(research=False,control=False):
    policies=('hybrid',*EXTRA) if research else ('round','pace','reuse','hybrid')
    if control:policies=('inactive','predict','bounded')
    return [('B0','round')]+[(v,p) for v in ('V8','V16') for p in policies]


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
            if (policy not in ('reuse','hybrid',*EXTRA,'bounded') or seq in reused or seq not in completed or
                completed[seq][3]!=int(values[0])):
                raise ValueError(line)
            reused.add(seq)
        elif event=='VMT_HELD':
            if policy not in ('pace','hybrid',*EXTRA,'bounded') or seq in held or seq not in completed:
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


def diagnostics(log,policy):
    remaining=0
    decisions={}
    feedback=set()
    loads={}
    complete=set()
    copies=set()
    errors=[]
    rejected=correct=touches=hits=0
    for line in log.splitlines():
        # measured() has already paired the sequence numbers and checked timing.
        if line.startswith('HW_MISS '):
            remaining-=int(line.split()[-1])
        elif line.startswith('HW_RETURN '):
            remaining+=int(line.split()[-1])
        if not line.startswith(('RMS_BEGIN ','RMS_END ','VMT_DECIDE ','VMT_FEEDBACK ',
                                'VMT_TOUCH ','VMT_COPIES ')):
            continue
        event,*data=line.split()
        seq,*args=map(int,data)
        if event=='RMS_BEGIN':
            loads[seq]=args[3]
        elif event=='RMS_END':
            complete.add(seq)
        elif event=='VMT_TOUCH':
            if policy not in ('combined','tlb') or not 1<=seq<=4:
                raise ValueError(line)
            touches+=seq
        elif event=='VMT_COPIES':
            n,=args
            if (policy not in ('combined','regs') or seq not in complete or
                    seq in copies or not 1<=n<=min(31,loads[seq])):
                raise ValueError(line)
            copies.add(seq)
            hits+=n
        elif event=='VMT_DECIDE':
            admit,left,cost,ops=args
            if (policy not in ('combined','predict','bounded') or seq in decisions or
                    admit!=int(ops<32 or left>cost) or min(left,cost,ops)<0):
                raise ValueError(line)
            decisions[seq]=args
            rejected+=1-admit
        else:
            admit,left,cost,actual=args
            if (seq in feedback or seq not in decisions or
                    decisions[seq][:3]!=args[:3] or actual<0):
                raise ValueError(line)
            feedback.add(seq)
            errors.append(abs(left-actual))
            correct+=int(admit==int(actual>cost or decisions[seq][3]<32))
    return dict(proposals=len(decisions),denied=rejected,feedback=len(feedback),
                matched=correct,absErrorMedian=median(errors) if errors else '',
                tlbTouches=touches,copyHits=hits,remainingSum=remaining/500)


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
    research=meta.get('research',False)
    control=meta.get('control',False)
    reference='inactive' if control else 'hybrid'
    ratio='vsInactive' if control else 'vsHybrid' if research else 'vsRound'
    rows=[]
    details=[]
    for key,item in meta['cases'].items():
        for v,policy in experiments(research,control):
            path=out/key/(v+'-'+policy)
            if 'dialogue' in item['jobs'][0] and (path/'input.sha256').read_text().strip()!=item['initrd']:
                raise ValueError('input mismatch')
            row,proc=measured(path,v,item['jobs'])
            log=(path/'run.log').read_text()
            if v.startswith('V') and ('VMT_POLICY '+policy+'\n') not in log:
                raise ValueError(path)
            if v=='B0':base=row
            if policy==(reference if research and v!='B0' else 'round'):old=row
            if row['checksum']!=base['checksum'] or row['requests'] or 'rmsStreams' not in row:
                raise ValueError(path)
            row.update(name=key,policy=policy,speedup=base['cycles']/row['cycles'],
                       **{ratio:old['cycles']/row['cycles']},**counters(log,policy))
            if policy=='inactive' and row['hwMisses']:
                raise ValueError('disabled hardware exchange triggered')
            if research:row.update(diagnostics(log,policy))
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
        if meta.get('research'):
            html+='<div class="note">'
            for variant in ('V8','V16'):
                choices=[r for r in batch if r['variant']==variant]
                best=min(choices,key=lambda r:r['cycles'])
                delta=ref['cycles']-best['cycles']
                change='少用' if delta>0 else '多用' if delta<0 else '相差'
                html+=f"<p>{variant} 本轮最快为{NAMES[best['policy']]}，比 EEVDF {change} {abs(delta):,} 周期，实际硬件交接 {best['hwSwaps']:,} 次。</p>"
            html+='</div>'
        html+='<section><table><tr>'+''.join('<th>'+x+'</th>' for x in ['组别','总周期','比 EEVDF','比同容量禁用换出' if meta.get('control') else '比同容量 Hybrid' if meta.get('research') else '比同容量轮转','Linux 换人','硬件交接','间隔拦截窗口','复用交接','DTLB 未命中','L2 需求未命中'])+'</tr>'
        for r in batch:
            label='B0 · EEVDF' if r['variant']=='B0' else r['variant']+' · '+NAMES[r['policy']]
            ratios=[]
            for k in ('speedup','vsInactive' if meta.get('control') else 'vsHybrid' if meta.get('research') else 'vsRound'):
                tag='b' if r[k]>=1 else 'em'
                ratios.append(f"<{tag}>{r[k]:.5f}×</{tag}>")
            fields=[label,f"{r['cycles']:,}",*ratios]+[f'{r[k]:,}' for k in ('osSwitches','hwSwaps','held','reused','dtlbMisses','l2DemandMisses')]
            html+='<tr>'+''.join('<td>'+v+'</td>' for v in fields)+'</tr>'
        html+='</table></section>'
        html+='<p>加速比为参照周期除以本行周期。间隔拦截窗口指发生过至少一次抑制的交接后窗口，未保证当时一定有可选同伴。复用交接只统计已提交的优先交接。</p>'
        if meta.get('research'):
            html+='<h2>新机制实际做了什么</h2><section><table><tr>'
            html+=''.join('<th>'+x+'</th>' for x in ['组别','候选','拒绝','收到反馈','判定一致','误差中位数','刷新项次','副本命中','恢复操作','交接周期中位数','访存触发','剩余周期总和'])+'</tr>'
            for r in batch[1:]:
                fields=[r['variant']+' · '+NAMES[r['policy']]]
                fields+=[str(r[k]) if r[k]!='' else '—' for k in
                         ('proposals','denied','feedback','matched','absErrorMedian',
                          'tlbTouches','copyHits','rmsLoads','rmsMedian','hwMisses','remainingSum')]
                html+='<tr>'+''.join('<td>'+v+'</td>' for v in fields)+'</tr>'
            html+='</table></section>'
            html+='<p>候选按首次决策的访存序号去重。拒绝表示预测器拦下的候选。收到反馈表示能匹配返回时间。将估计等待换成实测等待后仍做出同一决定，计作判定一致。误差为等待周期绝对差。两项均仅统计有反馈的候选。这不能证明切换有收益。</p>'
            html+='<p>访存触发统计实际引起换出的读。剩余周期总和从每次决定换出算到原读返回，窗口可能重叠。若整批节省的周期超过这个和，仅靠覆盖这些读的等待不能解释全部差异。刷新项次累计更新过替换次序的 DTLB 表项。副本命中是已提交的整数恢复中走 ALU 的次数，包含在恢复操作里。交接周期从内部操作流启动算到提交，仅计完成的跨进程交接。未开启的计数为零，无样本的误差显示横线。</p>'
        html+='<pre>initrd SHA-256  '+escape(item['initrd'])+'</pre>'
    html+='''<h2>策略如何工作</h2>
<p>保留原版 L2 未命中通知、就绪资格、EEVDF 额度及回滚。完成一次至少 32 个内部保存与恢复操作的交接后，间隔限制让当前进程先运行 512 周期再考虑下一次访存换出。优先复用尝试选取刚换出的进程，最多连续七次，随后按轮转队列选人。组合同时开启两项。小现场不启用这些提示。</p>
<p class="note">间隔限制不阻挡中断、Linux 调度、完成归还或额度到期归还。调度提示按零额外选择延迟建模，未进行电路综合。总周期包含内核和等待。DTLB 和 L2 计数覆盖完整窗口，不能据此单独做因果归因。</p>
<h2>复测</h2>'''
    if meta.get('control'):
        html+='''<p>V8、V16 分别允许 8、16 个虚拟上下文。禁用访存换出保留 VMT 注册、额度与内核路径，在访存调度入口直接返回。等待预测基于 Hybrid，用历史总延迟减去已等时间，和预计交接成本比较。成本封顶只把成本中历史交接耗时一项限制在 40 周期以内，避免少数昂贵的冷启动让预测器一直拒绝交接。三项均与同容量禁用访存换出比较，B0 仅作自身对照。</p>'''
    elif meta.get('research'):
        html+='''<p>组合即 Hybrid，是本次同容量对照。V8 和 V16 分别提供 8 和 16 个虚拟上下文，共用一个硬件执行槽。B0 只运行 Linux EEVDF，表中自身比值为 1。</p>
<p>三项独立改动都叠加在 Hybrid 上。等待预测用 64 项 PC 哈希表记录历史返回延迟，扣除已等时间，仅在剩余等待超过估计交接成本时允许大现场切换。小于 32 个操作直接放行。DTLB 保留策略为最近两个进程及其 ASID 分别记录四个表项位置。进程返回时，刷新仍有效且 ASID 匹配的表项的替换次序，容量仍为 64 项。寄存器复用保留两组 X0 至 X30 的已提交保存值，增加 496 字节数据及标签和有效位。命中后用整数操作代替一次恢复读，仍经过乱序核提交。三项全开同时启用这些改动。</p>
<p>副本查找和替换提示未额外收费。Linux 换人按内核调度事件计，硬件交接按组内实际切换计。总周期越少越好，比值大于 1 表示加速，DTLB 与 L2 列均为全窗口未命中次数。</p>'''
    html+='<pre>'+escape(shlex.join(['./run-fs.sh',*meta['argv']]))+'</pre>'
    html+='<footer><a href="results.csv">全部计数</a>　<a href="processes.csv">逐进程证据</a></footer></main></html>'
    (out/'report.html').write_text(html,encoding='utf8')
