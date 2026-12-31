#!/usr/bin/env python3
"""Check the EL1 KCC memory path independently of the Linux campaign."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from kernel_pc import OPS

HERE = Path(__file__).resolve().parent
# probe.S maps the low physical image at 0xffffff8000000000 plus its PA.
SWITCH_PC = 0xffffff8080081000


def one(label, variant, response, latency, boot, args):
    out = args.out / label
    out.mkdir(parents=True, exist_ok=False)
    cmd = [str(args.sim.resolve()), '--outdir=' + str(out.resolve()), str(boot),
           '--bootloader', str(args.bootloader.resolve()), '--mode', 'probe',
           '--kernel', str(args.probe.resolve()), '--variant', variant,
           '--switch-pc', hex(SWITCH_PC), '--save-offset', '12',
           '--kcc-latency', str(response), '--max-ticks', '100000000']
    with (out / 'run.log').open('w') as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=True)
    if 'FS_COMPLETE' not in (out / 'run.log').read_text():
        raise RuntimeError('Incomplete probe: ' + label)
    record = json.loads((out / 'times.jsonl').read_text())
    summary = (out / 'stats.txt').read_text().split('End Simulation Statistics', 1)[0]
    fields = {}
    for line in summary.splitlines():
        parts = line.split()
        if parts and (parts[0].startswith('system.dcache.kcc') or
                      parts[0] == 'system.o3.numCycles'):
            fields[parts[0].split('.')[-1]] = int(parts[1])
    enabled = variant.startswith('K')
    forwarded = 273 if enabled and response < latency else 0
    expected = dict(kccSaveStarts=40, kccSaveComplete=40, kccRestoreReads=280,
                    kccHits=273, kccReadConflicts=0, kccWriteDrops=0)
    if not enabled:
        expected = dict.fromkeys(expected, 0)
    expected.update(numCycles=record['cycles'], kccForwarded=forwarded,
                    kccServiceCycles=forwarded * max(latency-response, 0))
    for key, value in expected.items():
        if fields.get(key) != value:
            raise AssertionError((label, key, value, fields.get(key)))
    return dict(case=label, dataLatency=latency, kccLatency=response, **fields)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ('sim', 'bootloader', 'probe', 'out'):
        ap.add_argument('--' + key, type=Path, required=True)
    args = ap.parse_args()
    if OPS not in args.probe.read_bytes():
        sys.exit('Probe must be the linked AArch64 probe.S fixture')
    args.out.mkdir(parents=True, exist_ok=False)
    boot = HERE.parent / 'boot.py'
    rows = [one(v, v, 1, 2, boot, args) for v in ('B0', 'K2', 'K4', 'K8', 'K16')]
    matched = one('K2-matched-delay', 'K2', 2, 2, boot, args)
    if matched['numCycles'] != rows[0]['numCycles']:
        raise AssertionError('Equal response latency should preserve baseline cycles')
    rows.append(matched)
    # An artificial long L1 data latency makes the response on the critical
    # path observable. Never substitute this control for a production setting.
    text = boot.read_text()
    target = 's.dcache = l1()\n'
    if text.count(target) != 1:
        sys.exit('Unrecognized boot.py L1D configuration')
    slow = args.out.resolve() / 'control_only_l1d12.py'
    slow.write_text(text.replace(target, target + 's.dcache.data_latency = 12\n'))
    rows += [one(v + '-sensitivity', v, 1, 12, slow, args) for v in ('B0', 'K2')]
    if rows[-1]['numCycles'] >= rows[-2]['numCycles']:
        raise AssertionError('Slow-cache control did not exercise early returns')
    result = dict(scope='bare-metal EL1 path check only; no Linux scheduling', cases=rows)
    (args.out / 'probe.json').write_text(json.dumps(result, indent=2) + '\n')
    for r in rows:
        print(r['case'], 'cycles', r['numCycles'], 'hits', r['kccHits'],
              'forwarded', r['kccForwarded'])
    print('PASS Full-system EL1 KCC path controls')


if __name__ == '__main__':
    main()
