// SPDX-License-Identifier: BSD-3-Clause
#include "transfer.hh"
#include <cassert>
#include <random>

int main()
{
    std::mt19937 rng(42);
    for (int t=0;t<4096;++t) {
        std::bitset<69> save,restore;
        for (unsigned n=0;n<69;++n) {
            save[n]=t==0 || (rng()&1);
            restore[n]=t==0 || (rng()&1);
        }
        for (bool pack:{false,true}) for (bool weave:{false,true}) {
            auto plan=gem5::o3::planTransfer(save,restore,pack,weave);
            std::bitset<69> saved,loaded;
            if (!t) assert(plan.size()==(pack?108:138));
            for (auto op:plan) {
                assert(!op.pair || (pack && !(op.index%2) && op.index<30));
                for (unsigned k=0;k<(op.pair?2U:1U);++k) {
                    unsigned n=op.index+k;
                    assert(n<69 && !loaded[n]);
                    if (op.load) {
                        assert(!save[n] || saved[n]);
                        loaded.set(n);
                    } else {
                        assert(!saved[n]);
                        saved.set(n);
                    }
                }
            }
            assert(saved==save && loaded==restore);
        }
    }
}
