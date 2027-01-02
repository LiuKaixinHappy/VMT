// SPDX-License-Identifier: BSD-3-Clause
#include "fetch_history.hh"
#include <cassert>
#include <vector>
int main()
{
    gem5::o3::FetchHistory h;
    constexpr uint64_t a=0x80000fc0, b=0x81000000;
    std::vector<uint64_t> seen;
    auto visit=[&](unsigned tag,uint64_t line) {
        seen.clear();
        h.observe(tag,8,line,[&](auto x){ seen.push_back(x); });
    };
    visit(1,a);
    assert(seen.empty());
    for (int n=1;n<=4;++n) {
        visit(2,b+64*n);
        visit(1,a+64*n);
    }
    visit(1,a);
    assert(seen.size()==4);
    for (int n=1;n<=4;++n) assert(seen[n-1]==a+64*n);
    visit(1,a);
    assert(seen.empty());
    visit(3,0xa0000000);
    assert(seen.empty());
}
