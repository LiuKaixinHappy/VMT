#!/usr/bin/env python3
"""Validate Linux guest output against deterministic per-worker reference values."""
import argparse
import json
import re
from functools import lru_cache
from pathlib import Path

NATIVE_MODES = ('rpc', 'pipe', 'file', 'futex', 'cpu', 'chase', 'mixed')
MODES = NATIVE_MODES + ('tool',)
SEED = 14695981039346656037
MASK = (1 << 64) - 1
GO = (b"func Handle(in Request) error {\n"
      b"  if in.Epoch == 0 { return ErrExpired }\n"
      b"  return ApplyPatch(in.Path, in.Data)\n"
      b"}\n")
SOURCE = (GO * (4092 // len(GO))).ljust(4092, b'\0')
MATCHES = tuple(m.start() for m in re.finditer(b'ApplyPatch', SOURCE))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fold(acc, item):
    return ((acc ^ item) * 1099511628211) & MASK


def lookup(tag):
    for position in MATCHES:
        tag = fold(tag, position)
    return tag


@lru_cache(maxsize=1)
def include_count():
    source = Path(__file__).with_name('agent.c').read_bytes()
    count = sum(line.startswith(b'#include ') for line in source.splitlines())
    require(count == 25, 'source fixture has changed since the guest binary was built')
    return count


@lru_cache(maxsize=128)
def expected(name, workers, scale):
    """Compute useful work and checksums without any simulated scheduling data."""
    require(name in MODES + ('smoke',), f'unknown workload {name}')
    require(type(workers) is int and 2 <= workers <= 32 and not workers % 2,
            'workers must be an even integer from 2 through 32')
    require(type(scale) is int and 1 <= scale <= 128, 'invalid scale')
    checks = []
    aggregate = SEED
    for worker in range(workers):
        value = SEED ^ worker
        if name == 'tool':
            units = workers
            value = fold(value, include_count())
        elif name in ('smoke', 'futex'):
            units = (1 if name == 'smoke' else 4) * scale * workers
            for at in range(worker, units, workers):
                value = fold(value, at)
        elif name == 'cpu':
            per_worker = 262144 * scale
            units = per_worker * workers
            for i in range(per_worker):
                value = fold(value, SOURCE[i % 2048] + i)
        elif name == 'chase':
            per_worker = 2048 * scale
            units = per_worker * workers
            key = (37 * worker + 173) % 1024
            cursor = worker ^ key
            for _ in range(per_worker):
                cursor = (5 * cursor + 1) % 1024
                value = fold(value, cursor ^ key)
        else:
            is_file = name == 'file'
            requests = (4 if is_file else 3) * scale
            tag_base = (worker if is_file else worker // 2) * 65536
            units = requests * (workers if is_file else workers // 2)
            for index in range(requests):
                value = fold(value, lookup(tag_base + index))
        checks.append(f'{value:016x}')
        aggregate = fold(aggregate, value)
    return units, f'{aggregate:016x}', tuple(checks)


def validate_row(row, require_registration=False, expected_workers=None, expected_scale=None):
    name, workers, scale = row['name'], row['workers'], row['scale']
    require(expected_workers is None or workers == expected_workers, f'{name}: wrong worker count')
    require(expected_scale is None or scale == expected_scale, f'{name}: wrong scale')
    for key in ('workers', 'scale', 'units', 'elapsed_ns', 'ctxt', 'voluntary',
                'involuntary', 'registered'):
        require(type(row[key]) is int and row[key] >= 0, f'{name}: invalid {key}')
    units, digest, checks = expected(name, workers, scale)
    require(row['units'] == units, f'{name}: wrong work quantity')
    require(row['checksum'] == digest, f'{name}: aggregate checksum mismatch')
    require(tuple(row['worker_checksums']) == checks, f'{name}: individual checksum mismatch')
    require(row['registered'] == workers or (not require_registration and row['registered'] == 0),
            f'{name}: registration failure')
    for field in ('voluntary', 'involuntary'):
        numbers = row['worker_' + field]
        require(len(numbers) == workers and all(type(n) is int and n >= 0 for n in numbers)
                and sum(numbers) == row[field], f'{name}: malformed {field} counters')
    return row


def parse_log(text, *, mode='all', workers=None, scale=None, require_registration=False,
              guest=None):
    """Checks both marker order and payloads. guest=None accepts native smoke runs."""
    boot = re.findall(r'AGENT_BOOT mode=(\w+) workers=(\d+) scale=(\d+) guest=([01])', text)
    require(len(boot) == 1, 'missing or duplicate boot marker')
    reported_mode, boot_workers, boot_scale, reported_guest = boot[0]
    suite = MODES if int(reported_guest) else NATIVE_MODES
    wanted = list(suite) if mode == 'all' else [mode]
    require(reported_mode == mode, 'boot mode differs')
    require(guest is None or int(reported_guest) == int(guest), 'wrong execution environment')
    require(workers is None or workers == int(boot_workers), 'wrong worker count')
    require(scale is None or scale == int(boot_scale), 'wrong scale')
    require('AGENT_ERROR' not in text and 'AGENT_CHILD_ERROR' not in text, 'guest failed')
    markers = re.findall(r'AGENT_(?:BOOT|BEGIN|RESULT|DONE)\b', text)
    require(markers == ['AGENT_BOOT'] + ['AGENT_BEGIN', 'AGENT_RESULT'] * len(wanted)
            + ['AGENT_DONE'], 'missing, duplicate, or out-of-order guest markers')
    require(re.findall(r'AGENT_BEGIN (\w+)', text) == wanted, 'begin order differs')
    rows = [json.loads(body) for body in re.findall(r'AGENT_RESULT (\{[^\n\r]*\})', text)]
    require([row['name'] for row in rows] == wanted, 'result order differs')
    for row in rows:
        validate_row(row, require_registration, int(boot_workers), int(boot_scale))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path, help='gem5 serial console log or --native output')
    parser.add_argument('--mode', choices=('all','smoke') + MODES, default='all')
    parser.add_argument('--workers', type=int)
    parser.add_argument('--scale', type=int)
    parser.add_argument('--require-registration', action='store_true')
    parser.add_argument('--guest', action='store_true', help='reject native smoke logs')
    args = parser.parse_args()
    try:
        rows = parse_log(args.log.read_text(errors='replace'), mode=args.mode,
                         workers=args.workers, scale=args.scale,
                         require_registration=args.require_registration,
                         guest=True if args.guest else None)
    except (KeyError, ValueError, TypeError) as exc:
        raise SystemExit(f'FAIL {args.log}: {exc}') from exc
    for row in rows:
        print('PASS', row['name'], 'workers', row['workers'], 'units', row['units'],
              'checksum', row['checksum'], 'registered', row['registered'])


if __name__ == '__main__':
    main()
