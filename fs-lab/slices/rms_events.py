"""Validate internal transfers, speculative recovery and Linux service receipts."""
from collections import Counter


def rms_events(log, pids):
    starts = {}
    speculative = set()
    completed = Counter()
    debts = Counter()
    reads = {}
    last = 0
    def check(condition, line):
        if not condition:
            raise ValueError("invalid RMS event: "+line)
    for line in log.splitlines():
        if not line.startswith("RMS_"):
            continue
        tag, *args = line.split()
        values = list(map(int, args))
        if tag == 'RMS_BEGIN':
            seq, src, dst, saves, restores, tick = values
            check(seq > last and not starts and src != dst and dst in pids and
                  (not src or src in pids) and 0 <= saves <= 69 and
                  0 < restores <= 69, line)
            starts[seq] = (src, saves, restores, tick)
            last = seq
        elif tag == 'RMS_SPEC':
            seq, depth, tick = values
            check(seq in starts and seq not in speculative and depth > 0, line)
            speculative.add(seq)
        elif tag in ('RMS_PUBLISH','RMS_ABORT'):
            seq, tick = values
            check(seq in speculative and tick >= starts[seq][3], line)
            speculative.remove(seq)
            if tag == 'RMS_ABORT':
                del starts[seq]
                completed['aborts'] += 1
            else:
                completed['partial'] += 1
        elif tag == 'RMS_END':
            seq, issue, last_load, end = values
            check(seq in starts and seq not in speculative, line)
            src, saves, restores, start = starts.pop(seq)
            check(start <= last_load <= end and (not issue or start <= issue <= end), line)
            if src:
                completed['streams'] += 1
                completed['stores'] += saves
                completed['loads'] += restores
                completed['overlaps'] += bool(issue and issue < last_load)
            else:
                completed['reentries'] += 1
        elif tag == 'RMS_BUDGET':
            src, dst = values
            check({src,dst} <= pids and src != dst, line)
            completed['budget'] += 1
        elif tag in ('RMS_SERVICE','RMS_READ','RMS_ACK'):
            owner, peer, amount = values
            check({owner,peer} <= pids and owner != peer and amount > 0, line)
            key = owner, peer
            if tag == 'RMS_SERVICE':
                debts[key] += amount
                completed['ticks'] += amount
            elif tag == 'RMS_READ':
                check(key not in reads and amount == debts[key]//1000, line)
                reads[key] = amount
            else:
                check(key in reads and amount <= reads.pop(key), line)
                debts[key] -= amount*1000
                completed['charged'] += amount
                completed['receipts'] += 1
        else:
            raise ValueError('unknown RMS event '+tag)
    check(not starts and not speculative and not reads,'unpaired transactions')
    check(all(0 <= d < 1000 for d in debts.values()), 'unsettled whole nanoseconds')
    return {'rms'+k.capitalize():completed[k] for k in
            'streams stores loads reentries overlaps partial aborts budget ticks charged receipts'.split()}
