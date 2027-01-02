// SPDX-License-Identifier: BSD-3-Clause
#include "set_index.hh"
#include <cassert>
#include <bitset>
using namespace gem5::ArmISA;
int main()
{
    constexpr uint64_t vpn=0x7fff81234;
    std::bitset<256> address,context;
    for (unsigned i=0;i<256;++i) {
        address.set(foldVpn(vpn^(uint64_t(i)<<8)));
        context.set(foldVpn(vpn)^indexSalt(i));
    }
    assert(address.all() && context.all());
    assert(indexSalt(0x100)==1);
    assert(foldVpn(0xff00112233ULL)==0xff);
}
