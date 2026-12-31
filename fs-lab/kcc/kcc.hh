// SPDX-License-Identifier: BSD-3-Clause
#ifndef GEM5_MEM_CACHE_KERNEL_CONTEXT_CACHE_HH
#define GEM5_MEM_CACHE_KERNEL_CONTEXT_CACHE_HH

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <limits>
#include <vector>

namespace gem5
{

// One hardware thread. The only state here is a set of clean copies of
// architecturally visible bytes. No selection of runnable Linux tasks.
class KernelContextCache
{
  public:
    using U64 = std::uint64_t;
    using Byte = std::uint8_t;
    static constexpr unsigned Image = 104;
    static constexpr unsigned Line = 64;
    static constexpr U64 Limit = U64(1) << 48;
    static constexpr U64 KernelMin = 0xffff000000000000ULL;
    static constexpr unsigned NoOp = 7;

    static bool validCapacity(unsigned n)
    {
        return n == 0 || n == 2 || n == 4 || n == 8 || n == 16;
    }

    static bool validPc(U64 pc, unsigned offset)
    {
        return pc >= KernelMin && !(pc & 3) && !(offset & 3) &&
               offset <= 128 && pc <= std::numeric_limits<U64>::max()-offset-56;
    }

    static unsigned index(U64 first, U64 pc)
    {
        // Offsets in the sequence checked against vmlinux by kernel_pc.py.
        if (pc < first || pc - first > 24 || (pc - first) % 4)
            return NoOp;
        return (pc - first) / 4;
    }

    KernelContextCache(unsigned n, U64 switch_pc, unsigned offset,
                       unsigned latency, bool observe_only)
        : entries(validCapacity(n) ? n : 0),
          firstSave(switch_pc + offset), responseCycles(latency),
          observeOnly(observe_only)
    {}

    bool enabled() const { return !entries.empty(); }
    unsigned saveOp(U64 pc) const { return index(firstSave, pc); }
    unsigned restoreOp(U64 pc) const { return index(firstSave + 32, pc); }
    unsigned latency() const { return responseCycles; }
    bool monitor() const { return observeOnly; }

    // Whole-image invalidation, even on an unrelated byte in a shared line.
    template<class Stats>
    void invalidate(U64 pa, Stats &stats)
    {
        for (auto &e : entries) {
            if (e.touches(pa)) {
                e.used = 0;
                ++stats.kccInvalidations;
            }
        }
    }

    template<class Stats>
    void flush(Stats &stats)
    {
        for (auto &e : entries) {
            if (e.used)
                ++stats.kccInvalidations;
            e.used = 0;
        }
        victim = 0;
        nextWrite = nextRead = 0;
    }

    // Every ordinary store is observed after its data reached the block.
    // op is the index of the STP/STR, *not* the number of packets received.
    // gem5 may split a pair into two 8 B packets carrying the same PC.
    template<class Stats>
    void store(U64 now, U64 pa, unsigned size, unsigned op, const Byte *data,
               Stats &stats)
    {
        if (!enabled())
            return;
        if (op >= NoOp || !legal(pa, size) || (op == 6 && size != 8)) {
            if (op < NoOp)
                ++stats.kccWriteDrops;
            invalidate(pa, stats);
            return;
        }
        Entry *slot = nullptr;
        for (auto &e : entries) {
            if (e.used && e.used < Image && e.base + e.used == pa &&
                offsetMatches(e.used, op, size)) {
                slot = &e;
                break;
            }
        }
        const bool start = !slot && op == 0;
        if (start)
            ++stats.kccSaveStarts;
        // A bounded adapter serializes bursts at one 64/128-bit beat per
        // cache cycle. It never stalls the normal store or makes bytes
        // readable early. On overflow, invalidate and give up this write.
        if ((!slot && !start) || (start && pa % 4096 > 4096 - Image) ||
            (nextWrite > now && nextWrite - now >= 13)) {
            ++stats.kccWriteDrops;
            invalidate(pa, stats);
            return;
        }
        for (auto &e : entries) {
            if (&e == slot)
                continue;
            if (e.touches(pa) || (start && e.used && e.used < Image)) {
                e.used = 0;
                ++stats.kccInvalidations;
            }
        }
        if (start) {
            unsigned chosen = victim;
            for (unsigned i = 0; i < entries.size(); ++i) {
                if (!entries[i].used) {
                    chosen = i;
                    break;
                }
            }
            victim = (chosen + 1) % entries.size();
            slot = &entries[chosen];
            if (slot->used == Image)
                ++stats.kccReplacements;
            slot->base = pa;
            slot->used = 0;
        }

        std::memcpy(slot->bytes.data() + slot->used, data, size);
        slot->used += size;
        nextWrite = std::max(now, nextWrite) + 1;
        slot->ready = nextWrite;
        if (slot->used == Image)
            ++stats.kccSaveComplete;
    }

    // Called only when a regular load hit an accessible, ready L1D block.
    // Normal memory remains the functional oracle; any disagreement is fatal.
    template<class Stats>
    const Byte *lookup(U64 now, U64 pa, unsigned size, unsigned op, Stats &stats)
    {
        if (!enabled() || op >= NoOp || !legal(pa, size))
            return nullptr;
        if (now < nextRead) {
            ++stats.kccReadConflicts;
            return nullptr;
        }
        nextRead = now + 1;
        ++stats.kccLookups;
        const Byte *hit = nullptr;
        for (const auto &e : entries) {
            if (e.used != Image || now < e.ready || pa < e.base ||
                pa-e.base >= Image || !offsetMatches(pa-e.base, op, size))
                continue;
            if (hit)
                return nullptr;
            hit = e.bytes.data() + (pa-e.base);
        }
        if (hit)
            ++stats.kccHits;
        return hit;
    }

  private:
    struct Entry
    {
        U64 base = 0;
        U64 ready = 0;
        unsigned used = 0; // byte count, only multiples of eight
        std::array<Byte, Image> bytes{};

        bool touches(U64 pa) const
        {
            return used && (pa / Line >= base / Line) &&
                (pa / Line <= (base + Image - 1) / Line);
        }
    };

    static bool legal(U64 pa, unsigned size)
    {
        return pa < Limit && !(pa & 7) && (size == 8 || size == 16) &&
               pa % Line + size <= Line;
    }

    static bool offsetMatches(unsigned offset, unsigned op, unsigned size)
    {
        if (offset + size > Image)
            return false;
        return offset == 16 * op || (size == 8 && offset == 16 * op + 8);
    }

    std::vector<Entry> entries;
    const U64 firstSave;
    const unsigned responseCycles;
    const bool observeOnly;
    unsigned victim = 0;
    U64 nextRead = 0;
    U64 nextWrite = 0;
};

} // namespace gem5
#endif
