// SPDX-License-Identifier: BSD-3-Clause
#ifndef __CPU_O3_FS_VMT_TABLE_HH__
#define __CPU_O3_FS_VMT_TABLE_HH__

#include <array>
#include <cassert>
#include <cstdint>

namespace gem5::o3
{

// One architectural slot. Table tags are host-namespace *guest* TIDs.
// No entry grants permission to execute. Linux alone commits a new current.
// State used for replay is in the normal exception frame and scheduler context.
class FsVmtTable
{
  public:
    struct Entry {
        uint32_t tag = 0;
        uint64_t last = 0;
        uint64_t waiting = 0;
        bool ready = false;
        bool progressed = false;
    };

    static bool valid(unsigned n) {
        return !n || n == 2 || n == 4 || n == 8 || n == 16;
    }
    explicit FsVmtTable(unsigned n) : count(n) { assert(valid(n)); }
    const unsigned count;
    uint32_t running() const { return owner; }

    Entry *find(uint32_t tag)
    {
        if (tag)
            for (unsigned i = 0; i < count; ++i)
                if (slots[i].tag == tag)
                    return &slots[i];
        return nullptr;
    }

    // New owner is installed only on REGISTER or SWITCH. Sleeping contexts
    // are retained until eviction. A wake alone cannot evict the current task.
    bool select(uint32_t tag, bool blocked)
    {
        if (auto *prev = find(owner))
            prev->ready = !blocked;
        owner = count ? tag : 0;
        if (!owner)
            return false;
        auto *slot = find(owner);
        bool evict = false;
        if (!slot) {
            slot = &slots[0];
            for (unsigned i = 1; i < count; ++i)
                if (slots[i].last < slot->last)
                    slot = &slots[i];
            evict = slot->tag != 0;
            *slot = Entry{};
            slot->tag = owner;
        }
        slot->last = ++order;
        slot->ready = true;
        return evict;
    }

    void revoke(uint32_t tag)
    {
        if (auto *slot = find(tag))
            *slot = Entry{};
        if (owner == tag)
            owner = 0;
    }

    void wake(uint32_t tag)
    {
        if (auto *slot = find(tag))
            slot->ready = true;
    }

    void retireLoad()
    {
        if (auto *slot = find(owner))
            slot->progressed = true;
    }

    uint32_t candidate()
    {
        auto *curr = find(owner);
        if (!curr || !curr->progressed || curr->waiting)
            return 0;
        const Entry *best = nullptr;
        for (unsigned i = 0; i < count; ++i) {
            const auto &e = slots[i];
            if (e.tag && e.tag != owner && e.ready && !e.waiting &&
                (!best || e.last < best->last))
                best = &e;
        }
        return best ? best->tag : 0;
    }

    void request(uint64_t seq)
    {
        auto *slot = find(owner);
        assert(seq && slot && candidate());
        slot->waiting = seq;
        slot->progressed = false; // even a refused trap must make progress
    }

    void complete(uint32_t tag, uint64_t seq)
    {
        // Never revive an evicted or recycled TID from an orphaned response.
        if (auto *slot = find(tag); slot && slot->waiting == seq)
            slot->waiting = 0;
    }

  private:
    std::array<Entry, 16> slots{};
    uint32_t owner = 0;
    uint64_t order = 0;
};

} // namespace gem5::o3
#endif
