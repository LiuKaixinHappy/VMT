#!/usr/bin/env python3
"""Build and run the port fixture and validate ELF parsing and optional injection."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from apply import install, STATS
from kernel_pc import locate, OPS

HERE = Path(__file__).resolve().parent


def elf(pc, prefix, changed=False):
    # Minimal arm64 ELF64 fixture containing .text, .symtab and .strtab.
    text = (b'\x1f\x20\x03\xd5' * (prefix // 4)) + OPS
    if changed:
        text = text[:-1] + b'\x00'
    encoded = b'\x00cpu_switch_to\x00'
    offset = 64 + 4 * 64
    result = bytearray(64)
    result[:6] = b'\x7fELF\x02\x01'
    struct.pack_into('<H', result, 18, 183)
    struct.pack_into('<Q', result, 40, 64)
    struct.pack_into('<HH', result, 58, 64, 4)
    result.extend(bytes(64))
    result.extend(struct.pack('<IIQQQQIIQQ', 0, 1, 6, pc, offset, len(text), 0, 0, 4, 0))
    result.extend(struct.pack('<IIQQQQIIQQ', 0, 2, 0, 0, offset+len(text), 48, 3, 0, 8, 24))
    result.extend(struct.pack('<IIQQQQIIQQ', 0, 3, 0, 0, offset+len(text)+48,
                              len(encoded), 0, 0, 1, 0))
    result.extend(text)
    result.extend(bytes(24))
    result.extend(struct.pack('<IBBHQQ', 1, 18, 0, 1, pc, len(text)))
    result.extend(encoded)
    return result


def test_elf():
    pc = 0xffff800080010000
    for offset in (12, 16, 20):
        assert locate(elf(pc, offset)) == dict(kccSwitchPc=pc, kccFirstSaveOffset=offset)
    for data in [elf(0x400000, 12), elf(pc, 12, True), elf(pc+2, 16)]:
        try:
            locate(data)
        except ValueError:
            continue
        raise AssertionError('unexpected acceptance of invalid kernel')
    print('PASS kernel PC, offset, unsupported sequence and VA tests')


def test_install(root, temp):
    rel = Path('src/mem/cache')
    out = temp / rel
    out.mkdir(parents=True)
    for file in ('Cache.py', 'base.cc', 'base.hh', 'cache.cc'):
        shutil.copyfile(root / rel / file, out / file)
    install(temp)
    assert install(temp) == 'Already installed'
    source = (out / 'base.cc').read_text()
    assert all(source.count('ADD_STAT(' + name + ',') == 1 for name in STATS)
    assert source.count('kccResponse(pkt, blk, satisfied, request_time)') == 1
    assert source.count('kccObserveWrite(blk, cpkt)') == 1
    print('PASS cache source injection, registration, idempotence')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--gem5', type=Path, help='unmodified gem5 v25.1.0.1 tree')
    ap.add_argument('--sanitize', action='store_true')
    args = ap.parse_args()
    if not __debug__:
        raise SystemExit('Run without -O')
    test_elf()
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        if args.gem5:
            test_install(args.gem5, temp)
        flags = ['-fsanitize=address,undefined', '-g'] if args.sanitize else []
        exe = temp / 'fixture'
        subprocess.run([os.getenv('CXX', 'c++'), '-std=c++17', '-O1', '-Wall',
                        '-Wextra', '-Werror', *flags, str(HERE / 'test_kcc.cc'),
                        '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    main()
