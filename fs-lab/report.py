#!/usr/bin/env python3
"""Render a standalone report only from complete, validated FS experiments."""
import argparse
import json
from pathlib import Path
from suite import VARIANTS, MODES, validate, check


def read(results, mode, scale):
    meta=json.loads((results/'experiment.json').read_text())
    check((meta['mode'],meta['workers'],meta['scale'])==(mode,16,scale),
          f'report requires {mode}, 16 workers, scale {scale}')
    rows=[item for v in VARIANTS for item in validate(results/v,v,mode,16,scale)]
    reference={r['name']:r for r in rows if r['variant']=='B0'}
    check(set(reference)==(set(MODES) if mode=='all' else {mode}),'scenarios missing')
    for r in rows:
        base=reference[r['name']]
        check(r['checksum']==base['checksum'] and r['units']==base['units'],'work mismatch')
        r['speedup']=base['cycles']/r['cycles']
    if mode=='all':
        for v in VARIANTS:
            if v[0]=='V':
                check(any(r['requests']>0 for r in rows if r['variant']==v),'VMT inactive')
    check(json.loads((results/'results.json').read_text())==rows,'output table differs from raw data')
    return meta,rows


def render(results, dest, extra=None):
    meta,rows=read(results,'all',1)
    extended=[]
    if extra:
        other,extended=read(extra,'cpu',3)
        for key in (meta.keys() | other.keys())-{'mode','scale'}:
            check(meta[key]==other[key],f'{key} changed in the long CPU run')
    data=json.dumps(dict(rows=rows,meta=meta,variants=VARIANTS,scenarios=MODES,
                         extended=extended),ensure_ascii=False)
    html=Path(__file__).with_name('report.html.in').read_text()
    dest.write_text(html.replace('@@DATA@@',data.replace('</','<\\/')))
    print('Verified',len(rows)+len(extended),'regions;',dest)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('results',type=Path)
    ap.add_argument('dest',type=Path)
    ap.add_argument('--extra',type=Path,help='separate --mode cpu --scale 3 output')
    args=ap.parse_args()
    render(args.results,args.dest,args.extra)
