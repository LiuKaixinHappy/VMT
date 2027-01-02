"""Translation conflicts with unchanged EEVDF and Pair policies."""
from html import escape
import json
import re
import shlex
from statistics import median
from policy_study import save_csv, counters, transfer_stats


def experiments():
    return [(v,w+'-'+index) for v,w in [('B0','0'),('B0','1'),('V8','1'),('V16','1')]
            for index in ('low','fold','asid')]


def timing(log,expected):
    start=save=first=last=None
    segments=[]
    back=[]
    spans=[]
    count=0
    previous=0
    for line in log.splitlines():
        if not line.startswith(('CTX_SWITCH ','CTX_USER ','CTX_SAVE ','CTX_LOADED ')):
            continue
        event,t=line.split()
        t=int(t)
        if t<previous:
            raise ValueError(line)
        previous=t
        if event=='CTX_SWITCH':
            start=t
            first=last=None
            count+=1
        elif event=='CTX_USER':
            if start is not None:
                if first is None or last is None or not start<=first<=last<=t:
                    raise ValueError('incomplete return interval')
                segments.append(((first-start)/500,(last-first)/500,(t-last)/500))
                back.append((t-start)/500)
                start=None
        elif event=='CTX_SAVE':
            if save is not None:
                raise ValueError(line)
            save=first=t
        elif save is not None:
            last=t
            spans.append((t-save)/500)
            save=None
    if count!=expected or not spans or abs(count-len(spans))>1:
        raise ValueError(f'switch mismatch {count}, stats {expected}, saves {len(spans)}')
    def p95(values):
        return sorted(values)[(95*len(values)-1)//100] if values else 0
    phases={}
    for i,k in enumerate(('pre','middle','post')):
        x=[v[i] for v in segments]
        phases[k+'P50']=median(x or [0])
        phases[k+'Sum']=sum(x)
    return dict(**phases,returns=len(back),noReturn=count-len(back),userP50=median(back or [0]),
                userP95=p95(back),savePairs=len(spans),saveP50=median(spans),
                saveP95=p95(spans),saveSum=sum(spans))


def stats(path,row):
    dumps=re.findall(r'Begin Simulation Statistics(.*?)End Simulation Statistics',
                     (path/'stats.txt').read_text(),re.S)
    stat,=[s for s in dumps if re.search(r'^finalTick\s+'+str(row['end'])+r'\s',s,re.M)]
    fields={k:int(v) for k,v in re.findall(r'^([\w.:]+)\s+([0-9]+)\s',stat,re.M)}
    mmu='system.o3.mmu.'
    row.update(l2TlbMisses=fields[mmu+'l2_shared.misses'],
               walkRequests=fields[mmu+'walker.dataWalksS1']+fields[mmu+'walker.instructionWalksS1'],
               itlbMisses=fields[mmu+'itb.misses'])


def evaluate(out,meta,measured):
    if len(meta['cases'])!=meta['planned']:
        raise ValueError('missing batches')
    rows=[]
    details=[]
    for key,item in meta['cases'].items():
        refs={}
        for v,label in experiments():
            w,index=label.split('-')
            path=out/key/(v+'-'+label)
            if 'dialogue' in item['jobs'][0] and (path/'input.sha256').read_text().strip()!=item['initrd']:
                raise ValueError('input mismatch')
            row,proc=measured(path,v,item['jobs'])
            log=(path/'run.log').read_text()
            cfg=json.loads((path/'config.json').read_text())['system']
            tlb=cfg['o3']['mmu']['l2_shared']
            if ('vmt_wake='+w not in cfg['workload']['command_line'].split()
                or cfg['icache'].get('prefetcher') or (tlb['size'],tlb['assoc'])!=(1280,5)
                or re.findall('^CTX_INDEX (.*)$',log,re.M)!=[index]
                or (v!='B0' and 'VMT_POLICY pair\n' not in log) or 'WAKE_LOOKUP ' in log):
                raise ValueError(path)
            refs[v,w,index]=row
            if row['requests'] or row['checksum']!=refs['B0','0','low']['checksum']:
                raise ValueError(path)
            roi=log.split('FS_STOP begin-slice ')[-1].split('FS_STOP end-slice ')[0]
            policy='round' if v=='B0' else 'pair'
            row.update(name=key,wake=w,indexMode=index,
                       vsLow=refs[v,w,'low']['cycles']/row['cycles'],
                       vsMatched=refs['B0',w,index]['cycles']/row['cycles'],
                       vsSoftware=refs['B0',w,'low']['cycles']/row['cycles'],
                       **timing(roi,row['osSwitches']),**counters(log,policy),
                       **transfer_stats(log,policy))
            if row['logical']!=row['rmsStores']+row['rmsLoads']:
                raise ValueError(path)
            stats(path,row)
            rows.append(row)
            details.extend(dict(name=key,variant=v,indexMode=index,wake=w,**p) for p in proc)
    save_csv(out/'results.csv',rows)
    save_csv(out/'processes.csv',details)
    (out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
    render(out,meta,rows)
    print('PASS',len(rows),'matched translation windows',out)


def render(out,meta,rows):
    page="""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>共享二级 TLB 冲突与切换成本</title>
<style>body{font:16px/1.7 system-ui;color:#153749;background:#f5f8fa;margin:auto;max-width:1320px;padding:3vw}
p{max-width:990px}section,pre{overflow:auto;background:white;border:1px solid #d7e3ea;border-radius:12px;padding:14px}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:8px;border-bottom:1px solid #e0e9ed}th{background:#e2eff4}td:first-child,th:first-child{text-align:left}
b,a{color:#006857}em{color:#98411b;font-style:normal}tr:hover{background:#edf8f5}</style>
<small>ARM O3 · 单核单槽 · 2 GHz · Linux 6.12</small>
<h1>相同的 TLB 容量，改变地址映射</h1>
<p>低位索引使用虚拟页号的低 8 位。折叠索引把页号按字节异或。ASID 方案在折叠结果上再异或地址空间标识的两个字节。全局映射保持折叠索引。所有方案均保留页大小、地址、权限、ASID 和失效检查。共享二级 TLB 固定 256 组、每组 5 项。一级指令和数据 TLB 各 64 项。</p>
<p>EEVDF 原版不启用唤醒提示。软件组、V8、V16 均用同一软件提示，关闭硬件通信驻留判断与指令预取。VMT 沿用成对寄存器搬运与页表遍历保护，容量为 8 或 16。每个配置仅仿真一次。</p>"""
    for key,item in meta['cases'].items():
        batch=[r for r in rows if r['name']==key]
        page+=f"<h2>{escape(key)} · {escape(item['label'])}</h2>"
        page+=f"<p>{len(item['jobs'])} 个进程，共 {batch[0]['units']:,} 条计算窗口指令，核验相同输入与结果。</p>"
        def table(head,keys):
            txt='<section><table><tr><th>调度</th><th>索引</th>'+''.join('<th>'+h+'</th>' for h in head)+'</tr>'
            for r in batch:
                label=('软件组' if r['wake']=='1' else 'EEVDF 原版') if r['variant']=='B0' else r['variant']
                mode={'low':'低位','fold':'折叠','asid':'折叠＋ASID'}[r['indexMode']]
                txt+=f'<tr><td>{label}</td><td>{mode}</td>'
                for k in keys:
                    x=r[k]
                    if k.startswith('vs'):
                        tag='b' if x>=1 else 'em'
                        s=f'<{tag}>{x:.5f}×</{tag}>'
                    elif k=='rmsMedian' and not r['hwSwaps']:
                        s='—'
                    else:
                        s=f'{x:,}'
                    txt+=f'<td>{s}</td>'
                txt+='</tr>'
            return txt+'</table></section>'
        page+=table(['总周期','比本组低位','比同索引 EEVDF','二级 TLB 未命中','页表遍历请求','DTLB 未命中','L2 缓存未命中'],
                    ['cycles','vsLow','vsMatched','l2TlbMisses','walkRequests','dtlbMisses','l2DemandMisses'])
        page+='<p>加速比为参照周期除以本行周期。第一列比值隔离索引变化，第二列使用相同唤醒策略和索引的 EEVDF 衡量 VMT 增量。页表遍历请求为一级地址翻译的指令和数据请求之和，含可能随后撤销的请求。</p>'
        page+=table(['Linux 换人','未观察到返回','返回 P50','返回 P95','寄存器跨度 P50','寄存器跨度 P95','硬件交接','组内搬运 P50'],
                    ['osSwitches','noReturn','userP50','userP95','saveP50','saveP95','hwSwaps','rmsMedian'])
        page+='<p>时间以核周期计。返回从内核提交换人标记到首次提交低地址用户指令，不含再次换人或窗口结束前未返回的样本。期间可能还有内核工作。寄存器跨度从 cpu_switch_to 首个保存操作提交至末次恢复提交，可能为零，不含之前的取指、执行与排队。组内搬运从内部操作流启动到最后提交。三者口径不同。P50 和 P95 分别为中位数和第 95 百分位。</p>'
        page+='<h2>只看返回用户态的完整样本</h2>'
        page+=table(['样本数','保存前 P50','保存至恢复 P50','恢复后 P50','保存前总周期','保存至恢复总周期','恢复后总周期'],
                    ['returns','preP50','middleP50','postP50','preSum','middleSum','postSum'])
        page+='<p>以换人标记、首个保存提交、最后恢复提交和首次用户提交为四个边界。三段总周期可相加，各自中位数不能相加。恢复后还可能包含系统调用处理、中断和运行队列维护，不应将其全部解释为流水线重填。</p>'
        page+='<pre>initrd SHA-256  '+escape(item['initrd'])+'</pre>'
    page+='''<h2>硬件成本和复测</h2><p>折叠需要异或逻辑。ASID 方案可能还要检查全局映射所在的另一组。模拟器没有为额外读端口、第二次探测或组合逻辑另加延迟，结果代表乐观条件。未对频率或功耗做结论。</p>'''
    page+='<pre>'+escape(shlex.join(['./run-fs.sh',*meta['argv']]))+'</pre>'
    page+='<a href="results.csv">完整计数</a> · <a href="processes.csv">逐进程证据</a></html>'
    (out/'report.html').write_text(page,encoding='utf8')
