// SPDX-License-Identifier: BSD-3-Clause
#ifndef __CPU_O3_FS_VMT_HH__
#define __CPU_O3_FS_VMT_HH__

#include <unordered_map>

#include "base/statistics.hh"
#include "cpu/o3/dyn_inst_ptr.hh"
#include "cpu/o3/fs_vmt_table.hh"
#include "sim/faults.hh"

namespace gem5
{
struct BaseO3CPUParams;
namespace o3
{
class CPU;
class FsVmt
{
  public:
    FsVmt(CPU *c, const BaseO3CPUParams &p);
    bool enabled() const { return table.count != 0; }
    bool tracking() const { return table.running() != 0; }
    void retire(const DynInstPtr &inst);
    void sent(const DynInstPtr &inst, const void *request);
    void response(const DynInstPtr &inst, const void *request);
    Addr exchange(const DynInstPtr &inst);
    Fault check(const DynInstPtr &inst);

  private:
    CPU *cpu;
    FsVmtTable table;
    const uint64_t threshold, cooldown;
    uint64_t allowAfter = 0, lastSkipped = 0;
    uint32_t nominated = 0;
    struct Pending {
        uint64_t start;
        uint32_t tag;
        const void *sender;
        bool trapped;
    };
    // Timing metadata of the existing outstanding LSQ requests. Only a
    // triggering load remains of interest after its process is descheduled.
    std::unordered_map<uint64_t, Pending> loads;
    void event(uint64_t payload);

    struct Stats : public statistics::Group {
        statistics::Scalar registrations, osSwitches, osBlocked, osPreempted;
        statistics::Scalar osTickSwitches;
        statistics::Scalar requests, accepted, rejected, switches, retained;
        statistics::Scalar evictions, residentSwitches, noPeer, responses;
        statistics::Scalar nominatedSwitches, ageCycles, responseCycles;
        explicit Stats(CPU *cpu);
    } stats;
};
} // namespace o3
} // namespace gem5
#endif
