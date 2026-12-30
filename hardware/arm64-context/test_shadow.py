#!/usr/bin/env python3
"""Drive the RTL from a physical-memory scoreboard. No kernel or CPU timing model."""
import argparse
import json
import random
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
WORDS = 13
MASK = (1 << 64) - 1


def lines(base):
    return set(range(base // 64, (base + 103) // 64 + 1))


def one_line(addr, pair):
    return addr % 8 == 0 and not (pair and addr % 64 == 56)


class Reference:
    """Check every hit against ordinary physical memory, not a copy in a bank."""
    def __init__(self, stream, seed, slots):
        self.stream = stream
        self.slots = slots
        self.random = random.Random(seed)
        self.memory = {}
        self.saved = [{}, {}]
        self.cycles = self.hits = 0
        self.cycle(reset=True)

    def cycle(self, *, wr=None, rd=None, inv=None, reset=False, flush=False):
        # Write tuple: thread, PA, two words, fill allowed, initial beat.
        # Read tuple: thread, PA, two words, qualified.
        t, p, two, capture, first = wr or (0, 0, False, False, False)
        h, q, pair, allow = rd or (0, 0, False, False)
        payload = self.random.getrandbits(128) if wr else 0
        drop = reset or flush or (wr is not None and
                                  (inv is not None or not one_line(p, two)))
        ctrl = (reset, flush, inv is not None, wr is not None, capture, first,
                t, two, rd is not None, allow, h, pair)
        flags = int("".join(str(int(k)) for k in ctrl), 2)
        # Invalidation and the current write win before any read is granted.
        block = set()
        if inv is not None:
            block.add(inv // 64)
        if wr:
            block.add(p // 64)
        matches = []
        if rd and not drop and allow and one_line(q, pair):
            for base, (count, _) in self.saved[h].items():
                if count < WORDS or block & lines(base):
                    continue
                if base <= q and q + (16 if pair else 8) <= base + 104:
                    if not pair or (q - base) % 16 == 0:
                        matches.append(base)
        assert len(matches) <= 1
        hit = int(bool(matches))
        result = self.memory[q] if hit else 0
        if hit and pair:
            result |= self.memory[q+8] << 64
        self.cycles += 1
        self.hits += hit
        print(f"{flags:x} {p:x} {payload:x} {inv or 0:x} {q:x} {hit} {result:x}",
              file=self.stream)
        if wr:
            self.memory[p] = payload & MASK
            if two:
                self.memory[p+8] = payload >> 64
        if drop:
            self.saved = [{}, {}]
            self.victim = [0, 0]
            return hit

        start = wr and capture and first and (p % 4096 + 104 <= 4096)
        size = 2 if two else 1
        incoming = None
        if start:
            taken = {slot for base, (used, slot) in self.saved[t].items()
                     if used == WORDS and not block & lines(base)}
            slot = min(set(range(self.slots)) - taken, default=self.victim[t])
            self.victim[t] = (slot + 1) % self.slots
            incoming = (p, size, slot)
        elif wr and capture and not first:
            for base, (used, slot) in self.saved[t].items():
                if base + 8 * used == p and used + size <= WORDS:
                    incoming = (base, used + size, slot)
        for tid, records in enumerate(self.saved):
            for base, (used, slot) in list(records.items()):
                if (start and tid == t and (used < WORDS or slot == incoming[2])) or block & lines(base):
                    del records[base]
        if incoming:
            base, used, slot = incoming
            self.saved[t][base] = (used, slot)
            assert len(self.saved[t]) <= self.slots
        return hit

    def save(self, thread, base, mode='paired'):
        k = 0
        while k < WORDS:
            pa = base + k * 8
            can_pair = k + 1 < WORDS and one_line(pa, True)
            pair = can_pair and (mode == 'paired' or
                                 (mode == 'mix' and self.random.randrange(2) == 1))
            self.cycle(wr=(thread, pa, pair, True, k == 0))
            k += 1 + int(pair)

    def restore(self, thread, base):
        return sum(self.cycle(rd=(thread, base + 8*k, k < 12, True))
                   for k in range(0, WORDS, 2))


def directed(m):
    a, b, c = 0x10000, 0x20000, 0x30000
    def read(pa, th=0, ok=True, pair=False, **events):
        return m.cycle(rd=(th, pa, pair, ok), **events)

    assert read(a) == 0
    m.cycle(wr=(0, a, True, True, True))
    assert read(a) == 0  # partial entry
    m.cycle(wr=(0, a+32, True, True, False))
    assert read(a) == 0  # gap
    m.save(0, a)
    assert m.restore(0, a) == 7
    assert read(a, th=1) == read(a, ok=False) == read(a+8, pair=True) == 0
    assert read(a+8) == 1 and read(a+104) == 0 and read(a+96, pair=True) == 0
    assert read(a+2) == 0 and read(a+(1 << 36)) == 0
    m.save(1, b, 'singles')
    assert read(b, th=1) == 1 and read(b) == 0
    assert read(a, wr=(1,b+8,False,False,False)) == 1
    assert read(b, th=1) == 0
    assert read(a, wr=(1,a+64,False,False,False)) == 0 and read(a) == 0
    m.save(0, a)
    assert read(a+96, inv=a) == 0 and read(a) == 0
    m.save(0, a+48, 'mix')
    assert read(a+48) == 1
    assert read(a+48, inv=a+128) == 0  # third line invalidated
    m.save(0, a)
    m.save(0, b)
    m.save(0, a)
    m.save(0, c)
    assert m.restore(0, a) == (7 if m.slots >= 2 else 0)
    assert m.restore(0, b) == (7 if m.slots >= 3 else 0)
    assert m.restore(0, c) == 7
    assert read(c, flush=True) == 0 and read(a) == 0
    # Older A is unrelated. The first store to B invalidates B+8 anyway.
    # Recycling the conflicting slot must leave A usable on either lane.
    for tid in (0, 1):
        m.cycle(reset=True)
        m.save(tid, a)
        m.save(tid, b+8)
        m.save(tid, b)
        assert m.restore(tid, a) == (7 if m.slots > 1 else 0)
        assert m.restore(tid, b) == 7
    m.cycle(reset=True)
    m.save(0, a + 3992)
    assert read(a+3992) == 1 and read(a+4088) == 1
    m.save(1, b + 4000)
    assert read(b+4000, th=1) == 0
    assert read(a+3992, wr=(0,b,False,True,True),inv=c) == 0
    m.save(0, a)
    assert read(a, wr=(1,b+56,True,True,True)) == 0 and read(a) == 0
    for tid in [0, 1]:
        for off in range(0, 64, 8):
            m.cycle(reset=True)
            m.save(tid, a+off, 'mix')
            # Restore requests are not split here. Cross-line pairs fall back.
            expected = sum(one_line(a+off+16*k, k < 6) for k in range(7))
            assert m.restore(tid, a+off) == expected
            for k in range(13):
                assert read(a+off+8*k,th=tid) == 1
            for line in sorted(lines(a+off)):
                m.save(tid, a+off)
                assert read(a+off, th=tid, inv=64*line) == 0
                assert read(a+off, th=tid) == 0
    m.save(0,a)
    assert read(a, reset=True) == 0 and read(a) == 0


def rotation(m, name, order, expected, evict=False):
    # Each thread completes 16 handovers. A restore is full iff all 7 reads hit.
    m.cycle(reset=True)
    hits = 0
    for k in range(16):
        for tid in (0, 1):
            prev = 0x40000 + (2 * order[k % len(order)] + tid) * 4096
            nxt = 0x40000 + (2 * order[(k+1) % len(order)] + tid) * 4096
            m.save(tid, prev)
            if evict:
                m.cycle(inv=prev)
            n = m.restore(tid, nxt)
            assert n in (0, 7)
            hits += int(n == 7)
    assert hits == expected[m.slots], (name, hits)
    print(f"{name}: {hits}/32 full restores served")


def stress(m, steps):
    rng = m.random
    starts = [0x10000 + i * 0x2000 + o for i in range(5)
              for o in (0, 8, 32, 48, 56, 3992, 4000)]
    for _ in range(steps):
        tid = rng.randrange(2)
        key = rng.choice(starts)
        kind = rng.randrange(20)
        if kind < 5:
            m.save(tid, key, 'mix')
            continue
        candidates = list(m.saved[tid])
        base = rng.choice(candidates) if candidates and rng.random() < .90 else key
        pa = base + 8*rng.randrange(14)
        read = (tid, pa, bool(rng.randrange(2)), rng.random() < .93)
        wr = inv = None
        if 5 <= kind < 10:
            addr = (base if rng.randrange(2) else key) + 8*rng.randrange(14)
            wr = (rng.randrange(2), addr, bool(rng.randrange(2)),
                  bool(rng.randrange(2)), rng.randrange(6) == 0)
        if kind in (5, 10, 11):
            inv = rng.choice((base,key)) + rng.randrange(104)
        m.cycle(rd=read, wr=wr, inv=inv, flush=kind==12 and rng.random() < .25)


def synthesize(slots, workdir):
    # Count actual storage cells in a generic mapping, without a timing library.
    shutil.copyfile(HERE / 'context_shadow.sv', workdir / 'context_shadow.sv')
    script = (f'read_verilog -sv context_shadow.sv; chparam -set SLOTS {slots} context_shadow; '
              'synth -top context_shadow -noabc; check -assert; tee -o stats.json stat -json')
    proc = subprocess.run(['yosys', '-q', '-p', script], cwd=workdir, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode:
        print(proc.stdout)
        proc.check_returncode()
    stat = json.loads((workdir / 'stats.json').read_text())
    cells = stat['modules']['\\context_shadow']['num_cells_by_type']
    flops = sum(n for name, n in cells.items() if 'DFF' in name)
    expected = 2 * (slots * (WORDS * 64 + 45 + 4) + (slots-1).bit_length())
    assert flops == expected, (cells, flops, expected)
    print(f"Yosys check passed, {flops} FF bits, {cells.get('$_MUX_', 0)} generic MUX cells")


def run(args, slots):
    print(f"\nSlots per hardware thread: {slots}, seed={args.seed}, steps={args.steps}")
    with TemporaryDirectory() as temp:
        vectors = Path(temp) / 'events.txt'
        with vectors.open('w') as f:
            model = Reference(f, args.seed, slots)
            directed(model)
            rotation(model, '4 round-robin', [0, 1], {1: 0, 2: 30, 4: 30})
            rotation(model, '8 round-robin', [0, 1, 2, 3], {1: 0, 2: 0, 4: 26})
            rotation(model, '8 grouped', [0, 1, 0, 1, 2, 3, 2, 3], {1: 0, 2: 16, 4: 26})
            rotation(model, '4 with L1D eviction', [0, 1], {1: 0, 2: 0, 4: 0}, evict=True)
            stress(model, args.steps)
        sim = Path(temp) / 'sim'
        subprocess.run(['iverilog', '-g2012', '-s', 'shadow_tb',
                        f'-Pshadow_tb.SLOTS={slots}', '-o', str(sim),
                        'context_shadow.sv', 'shadow_tb.sv'], cwd=HERE, check=True)
        result = subprocess.run(['vvp', str(sim), f'+vectors={vectors}'], cwd=HERE,
                                stdout=subprocess.PIPE, text=True)
        output = result.stdout
        print(output.strip(), flush=True)
        result.check_returncode()
        assert f'PASS {model.cycles} cycles, {model.hits} successful reads' in output, output
        if args.synth:
            synthesize(slots, Path(temp))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slots', type=int, choices=(1, 2, 4), nargs='+', default=[2])
    parser.add_argument('--seed', type=int, default=612)
    parser.add_argument('--steps', type=int, default=10000)
    parser.add_argument('--synth', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit('Run without python -O to enable checks.')
    if args.steps < 0:
        parser.error('--steps must be nonnegative')
    for slots in args.slots:
        run(args, slots)


if __name__ == '__main__':
    main()
