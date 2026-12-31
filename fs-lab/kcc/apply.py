#!/usr/bin/env python3
"""Install the FS KCC model into a gem5 v25.1.0.1 classic cache source tree."""
import argparse
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
MARK = "// FS-LAB-KCC-v1"
STATS = {
    'kccSaveStarts': 'First visible save packets including failed allocations',
    'kccSaveComplete': 'All 104 bytes accepted, pending serialized writes possible',
    'kccRestoreReads': 'Cacheable restore read packets reaching this L1D',
    'kccLookups': 'Restore packets granted the KCC port after L1D checks',
    'kccHits': 'KCC matches verified against normal response bytes',
    'kccForwarded': 'Verified matches scheduled ahead of ordinary L1D',
    'kccReadConflicts': 'Lookups bypassed due to busy KCC read port',
    'kccWriteDrops': 'Save packets rejected due to geometry, order or burst limit',
    'kccInvalidations': 'Complete or partial images invalidated, including refresh',
    'kccReplacements': 'Complete images evicted for capacity',
    'kccServiceCycles': 'Summed per-packet service reduction in cache cycles, not CPU time',
}
PARAMS = """    # FS-LAB-KCC-v1
    kccEntries = Param.Unsigned(0, "KCC copies for one hardware context, 0 disables")
    kccSwitchPc = Param.Addr(0, "Unslid Linux cpu_switch_to virtual address")
    kccFirstSaveOffset = Param.Unsigned(12, "Bytes to first context STP")
    kccLatency = Param.Unsigned(1, "KCC lookup to response in L1D cycles")
    kccObserveOnly = Param.Bool(False, "Exercise KCC without using early data")
"""
DECL = """    // FS-LAB-KCC-v1
    KernelContextCache kcc;
    bool kccQualified(PacketPtr pkt) const;
    void kccObserveWrite(CacheBlk *blk, PacketPtr pkt);
    Tick kccResponse(PacketPtr pkt, CacheBlk *blk, bool satisfied, Tick ordinary);
"""
INIT = """      kcc(p.kccEntries, p.kccSwitchPc, p.kccFirstSaveOffset,
          p.kccLatency, p.kccObserveOnly),
      stats(*this)
{
    fatal_if(!KernelContextCache::validCapacity(p.kccEntries),
             "KCC capacity must be 0, 2, 4, 8 or 16");
    fatal_if(kcc.enabled() &&
             (!FullSystem || blkSize != 64 || isReadOnly || !p.kccLatency ||
              !KernelContextCache::validPc(p.kccSwitchPc, p.kccFirstSaveOffset)),
             "KCC needs a 64B-line FS data cache, latency >= 1 and "
             "the non-randomized ARM64 cpu_switch_to PC");
"""


def replace(src, old, new):
    if src.count(old) != 1:
        raise ValueError('expected exactly one match for ' + repr(old))
    return src.replace(old, new)


def loss(src, count):
    def hook(m):
        indent = m.group(1)
        return (indent + 'if (kcc.enabled())\n' +
                indent + '    kcc.invalidate(regenerateBlkAddr(blk), stats);\n' +
                m.group(0))
    result, n = re.subn(r'^( *)blk->clearCoherenceBits\(CacheBlk::ReadableBit\);',
                        hook, src, flags=re.M)
    if n != count:
        raise ValueError('unexpected number of cache permission changes')
    return result


def install(root):
    folder = Path(root) / 'src/mem/cache'
    paths = [folder / f for f in ['Cache.py', 'base.hh', 'base.cc', 'cache.cc']]
    py, hh, cc, cache = [p.read_text() for p in paths]
    extras = {'kcc.hh': (HERE / 'kcc.hh').read_text(),
              'kcc.inc': (HERE / 'kcc.inc').read_text()}
    markers = ['# FS-LAB-KCC-v1' in py, MARK in hh, MARK in cc,
               'kcc.invalidate(' in cache]
    if any(markers):
        if all(markers) and all((folder / f).read_text() == content
                                for f, content in extras.items()):
            return 'Already installed'
        raise ValueError('partially installed or outdated KCC, use a fresh tree')
    if any((folder / f).exists() for f in extras):
        raise ValueError('unexpected pre-existing KCC files')
    anchor = '    tag_latency = Param.Cycles('
    py = replace(py, anchor, PARAMS + '\n' + anchor)
    compile(py, str(paths[0]), 'exec')
    anchor = '#include "mem/cache/cache_blk.hh"'
    hh = replace(hh, anchor, anchor + '\n#include "mem/cache/kcc.hh"')
    anchor = '    struct CacheStats : public statistics::Group'
    hh = replace(hh, anchor, DECL + '\n' + anchor)
    anchor = '        const BaseCache &cache;\n\n        /** Number of hits for demand accesses. */'
    fields = ''.join('        statistics::Scalar ' + name + ';\n' for name in STATS)
    hh = replace(hh, anchor, '        const BaseCache &cache;\n' + fields +
                 '\n        /** Number of hits for demand accesses. */')
    anchor = '#include "sim/cur_tick.hh"'
    cc = replace(cc, anchor, anchor + '\n#include "sim/full_system.hh"')
    anchor = 'namespace gem5\n{\n'
    cc = replace(cc, anchor, anchor + '\n' + MARK + '\n#include "mem/cache/kcc.inc"\n')
    cc = replace(cc, '      stats(*this)\n{\n', INIT)
    anchor = '    ADD_STAT(demandHits,'
    stats = ''.join('    ADD_STAT(' + k + ', statistics::units::Count::get(),\n'
                    '             "' + v + '"),\n' for k, v in STATS.items())
    cc = replace(cc, anchor, stats + anchor)
    anchor = '    Tick request_time = clockEdge(lat);'
    cc = replace(cc, anchor, anchor + '\n    if (kcc.enabled())\n'
                 '        request_time = kccResponse(pkt, blk, satisfied, request_time);')
    anchor = '        cpkt->writeDataToBlock(blk->data, blkSize);\n    }'
    cc = replace(cc, anchor, anchor + '\n    kccObserveWrite(blk, cpkt);')
    anchor = 'BaseCache::functionalAccess(PacketPtr pkt, bool from_cpu_side)\n{'
    cc = replace(cc, anchor, anchor + '\n    if (kcc.enabled() && pkt->isWrite())\n'
                 '        kcc.flush(stats);')
    anchor = '    if (pkt->cmd == MemCmd::SwapReq) {\n        if (pkt->isAtomicOp()) {'
    cc = replace(cc, anchor, '    if (pkt->cmd == MemCmd::SwapReq) {\n'
                 '        if (kcc.enabled())\n'
                 '            kcc.invalidate(regenerateBlkAddr(blk), stats);\n'
                 '        if (pkt->isAtomicOp()) {')
    cc, cache = loss(cc, 3), loss(cache, 1)
    # Validate all seams before changing the first source file.
    for p, content in zip(paths, [py, hh, cc, cache]):
        p.write_text(content)
    for f, content in extras.items():
        (folder / f).write_text(content)
    return 'Installed FS KCC into ' + str(folder)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('gem5')
    print(install(ap.parse_args().gem5))
