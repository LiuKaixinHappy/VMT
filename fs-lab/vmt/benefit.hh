// SPDX-License-Identifier: BSD-3-Clause
#pragma once
#include <algorithm>
#include <array>
#include <cstdint>

namespace gem5::o3 {
// Cycles, direct-mapped, per CPU. Samples are taken only on response.
// Index aliasing changes scheduling decisions, never architectural state.
struct Benefit {
    bool inactive=false, bounded=false;
    bool predict=false, translation=false, registers=false;
    std::array<unsigned,64> delay{};
    unsigned service=32;
    struct Sample {
        unsigned index, age, estimate, cost;
        bool admit;
    };
    static unsigned mix(unsigned old,unsigned value) {
        return (3*old+std::min(255U,value)+2)/4;
    }
    Sample decide(uint64_t pc,unsigned age,unsigned ops,bool warm) const {
        const auto index=unsigned((pc>>2 ^ pc>>9)&63);
        const unsigned total=delay[index]?delay[index]:112;
        const unsigned left=total>age?total-age:0;
        // Estimate restore time from the last committed batches plus
        // front-end refill and an extra penalty for an unfamiliar peer.
        const unsigned cost=(bounded?std::min(40U,service):service)+(ops+3)/4+12+(warm?0:32);
        return {index,age,left,cost,ops<32 || left>cost};
    }
    void response(unsigned index,unsigned elapsed) {
        delay[index]=delay[index]?mix(delay[index],elapsed):
                                 std::min(255U,elapsed);
    }
    void finish(unsigned elapsed) { service=mix(service,elapsed); }
};

// Two write-through copies of the saved X0..X30 registers. Only committed
// RMS stores populate the copies. Private frame slot reuse invalidates a row.
struct RegisterCopies {
    struct Row {
        uint64_t base=0;
        uint32_t valid=0;
        std::array<uint64_t,31> data{};
    };
    Row rows[2];
    unsigned victim=0;
    void discard(uint64_t base) {
        for (auto &r:rows) if (r.base==base) r=Row{};
    }
    bool read(uint64_t base,unsigned n,uint64_t &value) const {
        if (n>=31) return false;
        for (const auto &r:rows) {
            if (r.base==base && (r.valid&(1U<<n))) {
                value=r.data[n];
                return true;
            }
        }
        return false;
    }
    void write(uint64_t base,unsigned n,uint64_t value) {
        if (n>=31) return;
        unsigned i=rows[0].base==base?0:rows[1].base==base?1:victim;
        auto &r=rows[i];
        if (r.base!=base) { r.base=base; r.valid=0; }
        r.data[n]=value;
        r.valid|=1U<<n;
        victim=i^1;
    }
};
}
