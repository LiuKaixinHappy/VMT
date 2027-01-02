"""Measure prefetch and VMT independently, with identical guest images."""
from html import escape
import json
import shlex
from policy_study import save_csv, counters, transfer_stats


def experiments():
    return [('B0',p) for p in ('off','0','1','8','16')]+[
        (v,p) for v in ('V8','V16') for p in ('off','1',v[1:])]


def check_fetch(path,log,slots,row):
    import re
    cfg=json.loads((path/'config.json').read_text())['system']['icache']
    pf=cfg.get('prefetcher')
    expected=[] if slots=='off' else [slots]
    if re.findall(r'^FETCH_SLOTS (\d+)$',log,re.M)!=expected:
        raise ValueError(f'{path}: missing fetch policy')
    if bool(pf)!=bool(expected) or (pf and (
            pf['type']!='TaggedPrefetcher' or pf['use_virtual_addresses']
            or pf['latency']!=2 or pf['page_bytes']!=(4096 if slots=='0' else 512*1024**2))):
        raise ValueError(f'{path}: fetch configuration mismatch')
    dumps=re.findall(r'Begin Simulation Statistics(.*?)End Simulation Statistics',
                     (path/'stats.txt').read_text(),re.S)
    stat,=[s for s in dumps if re.search(r'^finalTick\s+'+str(row['end'])+r'\s',s,re.M)]
    fields={k:int(v) for k,v in re.findall(r'^([\w.:]+)\s+([0-9]+)\s',stat,re.M)}
    row.update(iMiss=fields['system.icache.demandMisses::total'],
               l2Inst=fields['system.l2.demandMisses::o3.inst'],
               l2Data=fields['system.l2.demandMisses::o3.data'])
    for key in ('pfIssued','pfUseful'):
        row[key]=fields['system.icache.prefetcher.'+key] if pf else 0


def evaluate(out,meta,measured):
    if len(meta['cases'])!=meta['planned']:
        raise ValueError('missing batches')
    rows=[]
    details=[]
    for key,item in meta['cases'].items():
        refs={}
        for v,slots in experiments():
            path=out/key/(v+'-'+slots)
            if 'dialogue' in item['jobs'][0] and (path/'input.sha256').read_text().strip()!=item['initrd']:
                raise ValueError('input mismatch')
            row,proc=measured(path,v,item['jobs'])
            log=(path/'run.log').read_text()
            if v!='B0' and 'VMT_POLICY pair\n' not in log:
                raise ValueError(path)
            if v=='B0': refs[slots]=row
            if row['checksum']!=refs['off']['checksum'] or row['requests']:
                raise ValueError(path)
            check_fetch(path,log,slots,row)
            mode='pair' if v!='B0' else 'round'
            row.update(name=key,fetchSlots=slots,speedup=refs['off']['cycles']/row['cycles'],
                       vsMatched=refs[slots]['cycles']/row['cycles'],
                       **counters(log,mode),**transfer_stats(log,mode))
            if row['logical']!=row['rmsStores']+row['rmsLoads']:
                raise ValueError('register count mismatch')
            rows.append(row)
            details.extend(dict(name=key,variant=v,fetchSlots=slots,**p) for p in proc)
    save_csv(out/'results.csv',rows)
    save_csv(out/'processes.csv',details)
    (out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
    render(out,meta,rows)
    print('PASS',len(rows),'matched fetch windows',out)


def render(out,meta,rows):
    html="""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VMT 与取指历史对照</title>
<style>body{font:16px/1.65 system-ui;color:#163748;background:#f5f8fa;max-width:1350px;margin:auto;padding:3vw}
h1{font-size:clamp(24px,4vw,38px)}p{max-width:980px}section,pre{overflow:auto;background:white;padding:16px}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums}
td,th{padding:9px;text-align:right;border-bottom:1px solid #d7e5ea}th{background:#e2eff4}
b,a{color:#006857}strong{color:#98411b}tr:hover{background:#ebf8ef}</style>
<small>ARM O3 · 单核单槽 · 2 GHz · Linux 6.12</small><h1>取指历史能让 VMT 加速多少</h1>
<p>相对原始基线用无预取的 EEVDF 周期除以本行周期。相对同硬件用取指配置相同的 EEVDF 周期除以本行周期。后者衡量 VMT 增量，达到 1.10× 才满足最低目标。</p>"""
    for key,item in meta['cases'].items():
        batch=[r for r in rows if r['name']==key]
        best=max((r for r in batch if r['variant']!='B0'),key=lambda r:r['vsMatched'])
        html+=f"<h2>{escape(key)}　{escape(item['label'])}</h2>"
        html+=f"<p>同硬件最高加速比为 <b>{best['vsMatched']:.5f}×</b>。每项只运行一次。共 {batch[0]['units']:,} 条计算窗口指令，使用同一镜像并核验路径和结果。</p>"
        html+='<section><table><tr>'+''.join('<th>'+s+'</th>' for s in
              ('调度','取指','总周期','比原始基线','比同硬件','Linux 换人','硬件交接','L1I 未命中','L2 取指','L2 数据','预取发出','预取有用'))+'</tr>'
        for r in batch:
            s=r['fetchSlots']
            values=['EEVDF' if r['variant']=='B0' else r['variant']+' Pair',
                    {'off':'关闭','0':'顺序'}.get(s,s+' 份历史'),f"{r['cycles']:,}"]
            for k in ('speedup','vsMatched'):
                tag='b' if r[k]>=1 else 'strong'
                values.append(f"<{tag}>{r[k]:.5f}×</{tag}>")
            values.extend(f'{r[k]:,}' for k in ('osSwitches','hwSwaps','iMiss','l2Inst','l2Data','pfIssued','pfUseful'))
            html+='<tr>'+''.join('<td>'+v+'</td>' for v in values)+'</tr>'
        html+='</table></section><pre>initrd SHA-256  '+escape(item['initrd'])+'</pre>'
    html+='''<h2>实验口径</h2>
<p>V8 和 V16 沿用成对寄存器搬运、Hybrid 与页表遍历保护。Linux 换人和组内交接分开计。L2 取指和数据为 O3 对应请求端的需求未命中，预取发出与有用取自 gem5 指令缓存预取器计数，不等于节省周期。</p>
<p>顺序方案预取同一页的后两行。历史方案从过去观测过的物理指令行学习后续四个行地址，冷启动回退到顺序方案。共享 4096 行直接映射表，1 份历史全局训练，8 或 16 份以 TTBR0 为标签保留训练窗口，表容量不变。未使用未来访问、负载标识或离线训练。</p>
<p>物理历史表限本项目单核可信仿真，跨页候选仅来自此前观测的正常内存。表查询按两周期预取队列延迟建模，使用实际缓存、MSHR 和内存带宽。未综合标签匹配、端口和能耗，未验证多租户隔离。原版 EEVDF 没有这项硬件，组合收益不能全部归于切换。</p><h2>复测</h2>'''
    html+='<pre>'+escape(shlex.join(['./run-fs.sh',*meta['argv']]))+'</pre>'
    html+='<a href="results.csv">全部计数</a>　<a href="processes.csv">逐进程证据</a></html>'
    (out/'report.html').write_text(html,encoding='utf8')
