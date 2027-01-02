// SPDX-License-Identifier: BSD-3-Clause
#pragma once
#include <cstdint>
namespace gem5::ArmISA {
// 256 sets of 5 ways. Only the index bits change. A global entry must
// always be discoverable regardless of the ASID which installed it.
inline unsigned
foldVpn(uint64_t vpn)
{
    vpn ^= vpn >> 32;
    vpn ^= vpn >> 16;
    return (vpn ^ (vpn >> 8)) & 255;
}
inline unsigned
indexSalt(uint16_t asid)
{
    return (asid ^ (asid >> 8)) & 255;
}
}
