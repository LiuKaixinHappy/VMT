// SPDX-License-Identifier: BSD-3-Clause
#pragma once
#include <cstdint>

namespace gem5::o3 {
// Single-CPU hint, never a grant. Update only at the last committed RMS op.
// A short transfer keeps the original policy for small pointer-chasing loops.
struct SwitchPolicy {
    static constexpr unsigned Wide=32, MaxReuse=7, Gap=512;
    bool pace=false, reuse=false;
    uint32_t current=0, previous=0;
    uint64_t until=0;
    unsigned streak=0;
    bool held(uint32_t id,uint64_t now) const {
        return pace && current==id && now<until;
    }
    uint32_t preferred(uint32_t id) const {
        return reuse && current==id && streak<MaxReuse ? previous : 0;
    }
    void complete(uint32_t src,uint32_t dst,unsigned ops,uint64_t now,bool hint) {
        if (!src || ops<Wide) { clear(); return; }
        current=dst;
        previous=src;
        streak=hint ? streak+1 : 0;
        until=now+Gap;
    }
    void clear() { current=previous=streak=0; until=0; }
};
}
