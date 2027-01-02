"""Matched wake-up locality experiments, Linux v6.12 on ARM O3."""
from html import escape
import json
import shlex
from policy_study import save_csv, counters, transfer_stats


def decode(v,label):
    if label in ('inactive','predict'):
        return '2',label
    return label,'pair' if v!='B0' else 'round'


def experiments(cost=False):
    if cost:
        return [('B0','0'),('B0','1')]+[(v,m) for v in ('V8','V16') for m in ('inactive','predict','2')]
    return [('B0','0'),('B0','1')]+[(v,m) for v in ('V8','V16') for m in '012']


def evaluate(out,meta,measured):
    if len(meta['cases'])!=meta['planned']:
        raise ValueError('missing batches')
    rows=[]
    details=[]
    for key,item in meta['cases'].items():
        refs={}
        for v,label in experiments(meta.get('wake_cost')):
            mode,pol=decode(v,label)
            path=out/key/(v+'-'+label)
            if 'dialogue' in item['jobs'][0] and (path/'input.sha256').read_text().strip()!=item['initrd']:
                raise ValueError('input mismatch')
            row,proc=measured(path,v,item['jobs'])
            log=(path/'run.log').read_text()
            cfg=json.loads((path/'config.json').read_text())['system']
            if 'vmt_wake='+mode not in cfg['workload']['command_line'].split() or cfg['icache'].get('prefetcher'):
                raise ValueError('wrong kernel mode or unexpected prefetch')
            if v!='B0' and 'VMT_POLICY '+pol+'\n' not in log:
                raise ValueError(path)
            if row['requests'] or (refs and row['checksum']!=refs['0']['checksum']):
                raise ValueError(path)
            if v=='B0': refs[mode]=row
            if pol=='inactive' and row['hwMisses']:
                raise ValueError('unexpected load switch')
            query=hit=0
            for line in log.splitlines():
                if line.startswith('WAKE_LOOKUP '):
                    src,dst,resident=map(int,line.split()[1:])
                    if mode!='2' or resident not in (0,1) or src==dst:
                        raise ValueError(line)
                    query+=1
                    hit+=resident
            if 'dialogue' in item['jobs'][0] and mode=='2' and not query:
                raise ValueError('no wake lookup')
            row.update(name=key,policy=pol,wakeMode=mode,wakeLookups=query,wakeResident=hit,
                       speedup=refs['0']['cycles']/row['cycles'],vsSoftware=None,
                       **counters(log,pol),**transfer_stats(log,pol))
            if row['logical']!=row['rmsStores']+row['rmsLoads']:
                raise ValueError('register count mismatch')
            rows.append(row)
            details.extend(dict(name=key,variant=v,policy=pol,wakeMode=mode,**p) for p in proc)
        for r in rows:
            if r['name']==key:
                r['vsSoftware']=refs['1']['cycles']/r['cycles']
    save_csv(out/'results.csv',rows)
    save_csv(out/'processes.csv',details)
    (out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
    render(out,meta,rows)
    print('PASS',len(rows),'matched wake windows',out)


def render(out,meta,rows):
    html="""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VMT 与 EEVDF 唤醒实验</title>
<style>body{font:16px/1.65 system-ui;color:#163748;background:#f5f8fa;max-width:1350px;margin:auto;padding:3vw}
p{max-width:980px}section,pre{overflow:auto;background:white;padding:16px}table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums}
td,th{padding:9px;text-align:right;border-bottom:1px solid #d7e5ea}th{background:#e2eff4}tr:hover{background:#ebf8ef}</style>
<small>ARM O3 · 单核单槽 · 2 GHz · Linux 6.12</small><h1>唤醒通信对端时参考虚拟上下文驻留</h1>
<p>每组使用同一内核和工作镜像，关闭指令预取。EEVDF 基线禁用唤醒提示。软件提示在跨地址空间的普通任务唤醒中优先提名涉及已注册线程的对端。驻留提示再要求发起者或对端命中硬件上下文表。后两种模式启用 Linux 的 next buddy 选择，最终仍须符合 EEVDF 可选条件。Linux 正常记账。合格提名可能被替换或撤销。</p>"""
    for key,item in meta['cases'].items():
        batch=[r for r in rows if r['name']==key]
        html+=f"<h2>{escape(key)}　{escape(item['label'])}</h2>"
        html+='<section><table><tr>'+''.join('<th>'+s+'</th>' for s in
            ('调度','提示','总周期','比 EEVDF','比软件提示','Linux 换人','因阻塞','硬件交接','查询','驻留命中','DTLB 未命中','L2 未命中'))+'</tr>'
        for r in batch:
            vals=['EEVDF' if r['variant']=='B0' else r['variant']+' '+r['policy'],
                ('关闭','软件','驻留')[int(r['wakeMode'])],f"{r['cycles']:,}",
                f"{r['speedup']:.5f}×",f"{r['vsSoftware']:.5f}×"]
            vals.extend(f'{r[k]:,}' for k in ('osSwitches','osBlocked','hwSwaps','wakeLookups','wakeResident','dtlbMisses','l2DemandMisses'))
            html+='<tr>'+''.join('<td>'+v+'</td>' for v in vals)+'</tr>'
        html+='</table></section><pre>initrd SHA-256  '+escape(item['initrd'])+'</pre>'
    html+='''<p>比值为参照组周期除以本行周期。每个配置仅一次。驻留命中统计符合提示条件的查询，不能当作实际换人次数。普通 Linux 换人与访存换出和归还分开统计。V8 与 V16 容量为 8 和 16。pair 表示成对寄存器操作，inactive 关闭访存换出，predict 以历史等待和交接成本决定是否换出。各方案保留页表遍历保护。查询通过 EL1 的两条 ISB 包夹寄存器读实现，查表逻辑无额外计时。</p><h2>复测</h2>'''
    html+='<pre>'+escape(shlex.join(['./run-fs.sh',*meta['argv']]))+'</pre>'
    html+='<a href="results.csv">全部计数</a>　<a href="processes.csv">逐进程证据</a></html>'
    (out/'report.html').write_text(html,encoding='utf8')
