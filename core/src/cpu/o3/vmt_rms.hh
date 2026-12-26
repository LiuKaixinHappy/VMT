// SPDX-License-Identifier: BSD-3-Clause
// AArch64 scalar subset of the register-state save/restore path.
#ifndef __CPU_O3_VMT_RMS_HH__
#define __CPU_O3_VMT_RMS_HH__

#include <array>
#include <bitset>
#include <cstdint>
#include <deque>

#include "base/statistics.hh"
#include "base/types.hh"
#include "cpu/o3/dyn_inst_ptr.hh"
#include "cpu/o3/limits.hh"
#include "mem/packet.hh"

namespace gem5
{
struct BaseO3CPUParams;

namespace o3
{
class CPU;
class LSQ;

class VmtRms
{
  public:
    VmtRms(CPU *cpu, const BaseO3CPUParams &params);
    void initialize();
    void committed(const DynInstPtr &inst);
    bool hold(unsigned idx, ThreadID old, ThreadID incoming);
    void issue(LSQ &lsq);
    bool response(Packet *packet);

  private:
    static constexpr unsigned Words = 64;
    static constexpr unsigned Bytes = sizeof(RegVal);
    using Mask = std::bitset<Words>;

    CPU *const cpu;
    const unsigned slots;
    const unsigned logical;
    const unsigned lanes;
    const bool timing;
    unsigned first = 0;
    bool initialized = false;
    // Include initial differences such as per-process stack pointers even
    // when no simulated instruction has written the corresponding word.
    Mask initialDifferences;

    struct Frame {
        Addr base = 0;
        Mask dirty;
        Mask written;
        std::array<RegVal, Words> image{};
    };
    struct Op {
        ThreadID tid;
        unsigned word;
        bool read;
    };
    struct Transfer {
        uint64_t epoch = 0;
        bool busy = false;
        uint64_t remaining = 0;
        unsigned pending = 0;
        std::deque<Op> ops;
        Packet *retry = nullptr;
        // Audit the state that an actual reused slot would contain.
        // This image never supplies data to the functional O3 model.
        std::array<RegVal, Words> shadow{};
    };
    struct Sender : Packet::SenderState {
        unsigned slot;
        uint64_t epoch;
        Op op;
        Sender(unsigned s, uint64_t e, Op o) : slot(s), epoch(e), op(o) {}
    };
    std::array<Frame, MaxThreads> frames;
    std::array<Transfer, MaxThreads> transfers;

    RegVal scalar(ThreadID tid, unsigned word) const;
    void start(unsigned idx, ThreadID old, ThreadID incoming);
    Packet *packet(unsigned idx, const Op &op);
    bool trySend(unsigned idx, LSQ &lsq);

    struct Stats : public statistics::Group {
        explicit Stats(CPU *cpu);
        statistics::Scalar saves;
        statistics::Scalar restores;
        statistics::Scalar saveBytes;
        statistics::Scalar restoreBytes;
        statistics::Scalar nominalCycles;
        statistics::Scalar slotCycles;
        statistics::Scalar packets;
        statistics::Scalar responses;
        statistics::Scalar checked;
        statistics::Scalar retries;
        statistics::Scalar untrackedDests;
        statistics::Scalar recoveredDirty;
        statistics::Scalar initialVariants;
        statistics::Scalar additionalRestores;
        statistics::Scalar legacyDifferent;
        statistics::Scalar handoffChecks;
        statistics::Scalar handoffWords;
    } stats;
};

} // namespace o3
} // namespace gem5
#endif
