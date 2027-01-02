// SPDX-License-Identifier: BSD-3-Clause
#pragma once
#include <array>
#include <cstdint>
namespace gem5::o3 {
uint64_t fetchContext();
// One core. Learn the next four distinct physical instruction lines from
// completed observations. Each access reads one row and writes at most one.
// Only the pending training window follows an address space across switches.
class FetchHistory {
    struct Row {
        uint64_t key=0;
        std::array<uint64_t,4> lines{};
    };
    struct Window {
        uint64_t tag=0;
        std::array<uint64_t,4> last{};
        bool valid=false;
    };
    std::array<Row,4096> rows{};
    std::array<Window,16> windows{};
    unsigned active=0, victim=0;
    static unsigned index(uint64_t line) {
        return ((line>>6)^(line>>18))&4095;
    }
  public:
    template<class Emit>
    void observe(uint64_t tag,unsigned slots,uint64_t addr,Emit emit) {
        constexpr uint64_t low=0x80000000ULL,high=0xa0000000ULL;
        if (addr<low || addr>=high || !slots || slots>16) return;
        if (!windows[active].valid || windows[active].tag!=tag) {
            unsigned i=0;
            while (i<slots && !(windows[i].valid && windows[i].tag==tag)) ++i;
            if (i==slots) {
                i=victim;
                victim=(victim+1)%slots;
                windows[i]=Window{tag,{},true};
            }
            active=i;
        }
        auto &h=windows[active].last;
        if (h[3]==addr) return;
        const auto &row=rows[index(addr)];
        if (row.key==addr) {
            for (auto target:row.lines)
                if (target!=addr) emit(target);
        } else {
            for (unsigned n=1;n<=2;++n) {
                auto target=addr+n*64;
                if ((target>>12)==(addr>>12)) emit(target);
            }
        }
        if (h[0]) rows[index(h[0])]=Row{h[0],{h[1],h[2],h[3],addr}};
        h={h[1],h[2],h[3],addr};
    }
};
}
