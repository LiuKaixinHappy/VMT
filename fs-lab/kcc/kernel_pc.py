#!/usr/bin/env python3
"""Read unstripped arm64 vmlinux and verify the cpu_switch_to memory opcodes."""
import argparse
import json
import mmap
from pathlib import Path
import struct

# Six pair stores, LR store, ADD using next task, six pair loads and LR load.
# Checking the whole sequence tolerates entry BTI but rejects different offsets.
OPS = struct.pack('<15I',
                  0xa8815113, 0xa8815915, 0xa8816117, 0xa8816919,
                  0xa881711b, 0xa881251d, 0xf900011e, 0x8b0a0028,
                  0xa8c15113, 0xa8c15915, 0xa8c16117, 0xa8c16919,
                  0xa8c1711b, 0xa8c1251d, 0xf940011e)


def locate(image):
    if image[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<H', image, 18)[0] != 183:
        raise ValueError('Expected a little-endian AArch64 ELF vmlinux')
    shoff = struct.unpack_from('<Q', image, 40)[0]
    stride, count = struct.unpack_from('<HH', image, 58)
    if stride != 64 or not count:
        raise ValueError('Missing or unsupported ELF section table')
    sections = [struct.unpack_from('<IIQQQQIIQQ', image, shoff+i*stride)
                for i in range(count)]
    for _, kind, _, _, start, size, link, _, _, step in sections:
        if kind != 2 or step != 24:
            continue
        strings = sections[link][4]
        for pos in range(start, start+size, step):
            name, _, _, ndx, pc, length = struct.unpack_from('<IBBHQQ', image, pos)
            if not ndx or image[strings+name:strings+name+14] != b'cpu_switch_to\0':
                continue
            if not 0xffff000000000000 <= pc < (1 << 64) - 256 or pc % 4:
                raise ValueError('cpu_switch_to must have a linked kernel VA')
            section = sections[ndx]
            offset = section[4] + pc - section[3]
            code = image[offset:offset+min(length or 192, 192)]
            first = code.find(OPS)
            if first < 0 or first > 128 or first % 4:
                raise ValueError('Unsupported cpu_switch_to instruction sequence')
            return dict(kccSwitchPc=pc, kccFirstSaveOffset=first)
    raise ValueError('Missing cpu_switch_to in the vmlinux static symbol table')


def kernel_pc(path):
    with Path(path).open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as image:
        return locate(image)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('vmlinux')
    cfg = kernel_pc(ap.parse_args().vmlinux)
    print(json.dumps(cfg))
