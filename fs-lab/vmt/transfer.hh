// SPDX-License-Identifier: BSD-3-Clause
#pragma once
#include <bitset>
#include <vector>

namespace gem5::o3 {
struct Transfer {
    unsigned index;
    bool load, pair;
};
// Each aligned 16-byte group is independent. Capture both old sources
// before renaming either destination. SP, flags and SIMD remain scalar ops.
inline std::vector<Transfer>
planTransfer(const std::bitset<69>& stores,const std::bitset<69>& loads,
             bool pack,bool weave)
{
    std::vector<Transfer> plan;
    plan.reserve(stores.count()+loads.count());
    auto group=[&](unsigned i,bool load) {
        const auto &mask=load?loads:stores;
        bool pair=pack && i<30 && mask[i] && mask[i+1];
        if (mask[i]) plan.push_back({i,load,pair});
        if (!pair && i+1<mask.size() && mask[i+1])
            plan.push_back({i+1,load,false});
    };
    for (unsigned i=0;i<69;i+=2) {
        group(i,false);
        if (weave) group(i,true);
    }
    if (!weave)
        for (unsigned i=0;i<69;i+=2) group(i,true);
    return plan;
}
}
