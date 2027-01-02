// SPDX-License-Identifier: BSD-3-Clause
#pragma once
#include <algorithm>
#include <cstdint>
#include <map>
#include <utility>
#include <cassert>

namespace gem5::o3 {
// Tick resolution in this experiment: 1 ps. Retain fractional ns across reads.
class ServiceLedger {
    using Key=std::pair<uint32_t,uint32_t>;
    std::map<Key,uint64_t> debts;
    std::map<uint32_t,uint64_t> remaining;
    uint32_t owner=0,logical=0;
    uint64_t since=0;
  public:
    void grant(uint32_t who,uint64_t ns) { remaining[who]=1000*ns; }
    void start(uint32_t carrier,uint32_t worker,uint64_t now) {
        assert(!logical && carrier && worker);
        owner=carrier;
        logical=worker;
        since=now;
    }
    bool expired(uint64_t now) const {
        if (!owner) return false;
        auto it=remaining.find(owner);
        return it==remaining.end() || it->second<=now-since;
    }
    uint64_t stop(uint64_t now) {
        if (!logical) return 0;
        assert(now>=since);
        auto ticks=now-since;
        auto &left=remaining[owner];
        left-=std::min(left,ticks);
        if (logical!=owner) debts[{owner,logical}]+=ticks;
        else ticks=0;
        owner=logical=0;
        return ticks;
    }
    uint64_t read(uint32_t who) const {
        for (const auto &[key,ticks]:debts)
            if (key.first==who && ticks>=1000)
                return (uint64_t(key.second)<<32) |
                    std::min<uint64_t>(ticks/1000,UINT32_MAX);
        return 0;
    }
    bool ack(uint32_t who,uint32_t peer,uint32_t ns) {
        auto it=debts.find({who,peer});
        if (it==debts.end() || !ns || ns*1000ULL>it->second) return false;
        it->second-=ns*1000ULL;
        return true;
    }
};
}
