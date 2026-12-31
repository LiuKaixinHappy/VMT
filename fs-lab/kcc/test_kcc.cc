// SPDX-License-Identifier: BSD-3-Clause
// C++17 independent port fixture for the same data path included by base.cc.
#include <cassert>
#include <iostream>
#include <stdexcept>
#include <string>

#include "kcc.hh"

namespace gem5
{
using Tick = uint64_t;
using Cycles = uint64_t;
using Addr = uint64_t;
constexpr Addr Sw = 0xffff800080010000ULL;
constexpr Addr Save = Sw + 12;
constexpr Addr Restore = Save + 32;

struct Stats
{
    unsigned kccSaveStarts = 0, kccSaveComplete = 0;
    unsigned kccRestoreReads = 0, kccLookups = 0;
    unsigned kccHits = 0, kccForwarded = 0, kccReadConflicts = 0;
    unsigned kccWriteDrops = 0, kccInvalidations = 0;
    unsigned kccReplacements = 0, kccServiceCycles = 0;
};

enum class MemCmd { ReadReq, WriteReq, Other };
struct Request
{
    Addr pc = Save, va = Sw;
    bool secure = false, strict = false, uncacheable = false, context = true;
    bool hasPC() const { return true; }
    bool hasVaddr() const { return true; }
    bool hasPaddr() const { return true; }
    bool hasContextId() const { return context; }
    bool isInstFetch() const { return false; }
    bool isPTWalk() const { return false; }
    bool isUncacheable() const { return uncacheable; }
    bool isStrictlyOrdered() const { return strict; }
    bool isPrefetch() const { return false; }
    bool isSecure() const { return secure; }
    Addr getVaddr() const { return va; }
    Addr getPC() const { return pc; }
};
using RequestPtr = Request *;

struct Packet
{
    Request access;
    RequestPtr req = &access;
    MemCmd cmd = MemCmd::WriteReq;
    unsigned headerDelay = 0, payloadDelay = 0;
    Addr addr = 0;
    unsigned size = 8;
    uint8_t bytes[16]{};
    bool fromCache() const { return false; }
    bool isMaskedWrite() const { return false; }
    unsigned getSize() const { return size; }
    Addr getAddr() const { return addr; }
    unsigned getOffset(unsigned line) const { return addr % line; }
    template<class T> T *getPtr() { return reinterpret_cast<T *>(bytes); }
    template<class T> const T *getConstPtr() const
    { return reinterpret_cast<const T *>(bytes); }
};
using PacketPtr = Packet *;

struct CacheBlk
{
    enum { ReadableBit = 1 };
    uint8_t data[64]{};
    Addr line = 0;
    Tick ready = 0;
    bool readable = true;
    bool isSet(int) const { return readable; }
    Tick getWhenReady() const { return ready; }
};

struct System
{
    bool timing = true;
    bool isTimingMode() const { return timing; }
};

struct BaseCache
{
    System sim;
    System *system = &sim;
    KernelContextCache kcc;
    Stats stats;
    CacheBlk block, *tempBlock = nullptr;
    Packet p;
    static constexpr unsigned blkSize = 64;
    unsigned cycle = 0;
    unsigned curCycle() const { return cycle; }
    Tick clockPeriod() const { return 500; }
    Tick curTick() const { return clockPeriod() * cycle; }
    Tick clockEdge(Cycles extra) const { return curTick() + extra * clockPeriod(); }
    Addr regenerateBlkAddr(CacheBlk *b) const { return b->line; }
    bool kccQualified(PacketPtr pkt) const;
    void kccObserveWrite(CacheBlk *blk, PacketPtr pkt);
    Tick kccResponse(PacketPtr pkt, CacheBlk *blk, bool satisfied, Tick ordinary);

    BaseCache(unsigned slots = 2, unsigned latency = 1, bool monitor = false)
        : kcc(slots, Sw, 12, latency, monitor)
    {}

    static uint8_t expected(Addr pa) { return (pa ^ (pa >> 12)) & 255; }

    void packet(Addr base, unsigned offset, unsigned sz, bool read)
    {
        p.cmd = read ? MemCmd::ReadReq : MemCmd::WriteReq;
        p.addr = base + offset;
        p.req->pc = (read ? Restore : Save) + 4 * (offset / 16);
        p.size = sz;
        block.line = p.addr & ~Addr(63);
        for (unsigned i = 0; i < sz; ++i) {
            assert(p.getOffset(64) + i < 64);
            p.bytes[i] = block.data[p.getOffset(64) + i] = expected(p.addr + i);
        }
    }

    void save(Addr base, bool singles = false, bool burst = false)
    {
        for (unsigned offset = 0; offset < 104;) {
            const unsigned size = singles || offset == 96 ||
                                  (base + offset) % 64 == 56 ? 8 : 16;
            packet(base, offset, size, false);
            kccObserveWrite(&block, &p);
            offset += size;
            if (!burst)
                ++cycle;
        }
    }

    unsigned read(Addr base, bool singles = false)
    {
        const unsigned before = stats.kccForwarded;
        for (unsigned offset = 0; offset < 104;) {
            const unsigned size = singles || offset == 96 ||
                                  (base + offset) % 64 == 56 ? 8 : 16;
            packet(base, offset, size, true);
            const auto time = kccResponse(&p, &block, true, clockEdge(2));
            assert(time == clockEdge(1) || time == clockEdge(2));
            for (unsigned i = 0; i < size; ++i)
                assert(expected(p.addr + i) == p.bytes[i]);
            ++cycle;
            offset += size;
        }
        return stats.kccForwarded - before;
    }
};

#define panic_if(cond, ...) do { if (cond) throw std::logic_error("stale data"); } while (0)
#include "kcc.inc"
#undef panic_if

void
check()
{
    constexpr Addr a = 0x81000000, b = 0x81001000;
    for (unsigned cap : {0, 2, 4, 8, 16}) {
        for (unsigned tasks : {2, 4, 8, 16}) {
            BaseCache c(cap);
            for (unsigned k = 0; k < 32; ++k) {
                c.save(a + 4096 * (k % tasks));
                c.read(a + 4096 * ((k+1) % tasks));
            }
            const unsigned expect = cap >= tasks ? (33 - tasks) * 7 : 0;
            assert(c.stats.kccForwarded == expect);
            assert(c.stats.kccServiceCycles == expect);
            assert(c.stats.kccSaveComplete == (cap ? 32u : 0u));
            assert(c.stats.kccReplacements == (cap && cap < tasks ? 32-cap : 0));
        }
    }
    BaseCache c;
    c.save(a);
    assert(c.read(a) == 7);
    assert(c.read(a, true) == 13);
    c.save(b, true);
    assert(c.read(b, true) == 13);
    c.packet(a, 0, 16, true);
    auto read = [&](bool satisfied = true) {
        return c.kccResponse(&c.p, &c.block, satisfied, c.clockEdge(2)) - c.curTick();
    };
    assert(read(false) == 1000);
    assert(read() == 500 && read() == 1000);
    assert(c.stats.kccReadConflicts == 1);
    ++c.cycle;
    c.block.ready = c.curTick() + 1;
    assert(read() == 1000);
    c.block.ready = 0;
    c.block.readable = false;
    assert(read() == 1000);
    c.block.readable = true;
    c.p.req->secure = true;
    assert(read() == 1000);
    c.p.req->secure = false;
    c.p.req->va = 0x400000;
    assert(read() == 1000);
    c.p.req->va = Sw;
    c.p.req->pc = 0x400000;
    assert(read() == 1000);
    c.p.req->pc = Restore + 4;
    assert(read() == 1000); // Valid opcode, wrong relative word.
    ++c.cycle;
    c.p.req->pc = Restore;
    c.p.bytes[3] ^= 1;
    bool caught = false;
    try { read(); } catch (const std::logic_error &) { caught = true; }
    assert(caught);
    ++c.cycle;
    c.packet(a, 64, 8, false);
    c.p.req->pc = 0x400000;
    c.kccObserveWrite(&c.block, &c.p);
    assert(c.read(a) == 0 && c.read(b) == 7);
    c.block.line = b + 64;
    c.kccObserveWrite(&c.block, nullptr);
    assert(c.read(b) == 0);
    for (unsigned offset = 0; offset < 64; offset += 8) {
        c.save(a + offset, true);
        assert(c.read(a + offset, true) == 13);
        c.kcc.invalidate(a + offset + 103, c.stats);
        assert(c.read(a + offset, true) == 0);
    }
    c.save(a + 3992, true);
    assert(c.read(a + 3992, true) == 13);
    c.save(a + 4000, true);
    assert(c.read(a + 4000, true) == 0);
    c.kcc.flush(c.stats);
    c.save(a, true, true);
    c.packet(a, 0, 8, true);
    assert(read() == 1000);
    c.cycle += 13;
    assert(c.read(a, true) == 13);
    c.save(a, true, true);
    c.save(b, true, true);
    c.cycle += 30;
    assert(c.read(b, true) == 0);
    c.kcc.flush(c.stats);
    c.sim.timing = false;
    c.save(a);
    assert(c.read(a) == 0);
    BaseCache count(4, 1, true);
    count.save(a);
    assert(count.read(a) == 0 && count.stats.kccHits == 7);
    BaseCache equal(4, 2);
    equal.save(a);
    assert(equal.read(a) == 0 && equal.stats.kccHits == 7);
}
} // namespace gem5

int
main()
{
    gem5::check();
    std::cout << "PASS KCC port tests, 20 capacity/rotation scenarios, "
                 "split packets, validity and timing\n";
}
