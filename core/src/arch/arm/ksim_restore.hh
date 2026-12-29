// SPDX-License-Identifier: BSD-3-Clause
// Optional scalar state and raw file ranges for entry-marked SE snapshots.
#ifndef __ARCH_ARM_KSIM_RESTORE_HH__
#define __ARCH_ARM_KSIM_RESTORE_HH__

#include <algorithm>
#include <array>
#include <fstream>

#include "arch/arm/regs/int.hh"
#include "arch/arm/regs/misc.hh"
#include "base/logging.hh"
#include "cpu/thread_context.hh"
#include "mem/page_table.hh"
#include "mem/se_translating_port_proxy.hh"
#include "params/Process.hh"
#include "sim/process.hh"

namespace gem5
{

inline void
restoreKsim(Process &proc, ThreadContext *tc, const ProcessParams &p)
{
    const auto &maps = p.ksimMaps;
    const auto &regs = p.ksimRegs;
    fatal_if(maps.size() % 3 || regs.size() % 2, "Invalid KSIM state");
    if (!maps.empty()) {
        std::ifstream file(proc.progName(), std::ios::binary | std::ios::ate);
        fatal_if(!file || file.tellg() < 0, "Cannot read KSIM executable");
        const uint64_t length = file.tellg();
        std::array<char, 65536> buffer;
        auto &pt = *proc.pTable;
        for (size_t i = 0; i < maps.size(); i += 3) {
            const uint64_t offset = maps[i], size = maps[i + 2];
            const Addr va = maps[i + 1];
            fatal_if(!size || offset > length || size > length - offset ||
                     va >= (1ULL << 48) || size > (1ULL << 48) - va,
                     "Invalid KSIM file range at %#x", va);
            for (Addr page = pt.pageAlign(va); page < va + size;
                 page += pt.pageSize()) {
                fatal_if(pt.lookup(page),
                         "KSIM page %#x overlaps an existing mapping", page);
            }
            // Same per-process translating proxy as the normal SE loader.
            file.seekg(offset);
            for (uint64_t done = 0; done < size; ) {
                const auto n = std::min<uint64_t>(buffer.size(), size - done);
                fatal_if(!file.read(buffer.data(), n), "Short KSIM file read");
                proc.initVirtMem->writeBlob(va + done, buffer.data(), n);
                done += n;
            }
            inform("VMT_KSIM MAP pid=%u va=%#x offset=%#x bytes=%llu",
                   proc.pid(), va, offset, size);
        }
    }
    for (size_t i = 0; i < regs.size(); i += 2) {
        const auto idx = regs[i];
        const RegVal value = regs[i + 1];
        if (idx < 31)
            tc->setReg(ArmISA::int_reg::x(idx), value);
        else if (idx == 31)
            tc->setReg(ArmISA::int_reg::Sp0, value);
        else if (idx == 32)
            tc->setMiscReg(ArmISA::MISCREG_NZCV, value);
        else if (idx == 33)
            tc->setMiscReg(ArmISA::MISCREG_TPIDR_EL0, value);
        else
            fatal("Unsupported KSIM register %u", idx);
    }
}

} // namespace gem5

#endif // __ARCH_ARM_KSIM_RESTORE_HH__
