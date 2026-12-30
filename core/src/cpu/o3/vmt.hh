// SPDX-License-Identifier: BSD-3-Clause
// AArch64 SE experiment: precise squash/replay on a long-latency head load.
// The SE ThreadContexts hold functional context state, not execution rights.
#ifndef __CPU_O3_VMT_HH__
#define __CPU_O3_VMT_HH__

#include <array>
#include <cstdint>
#include <deque>
#include <memory>
#include <unordered_map>

#include "arch/generic/pcstate.hh"
#include "base/statistics.hh"
#include "base/types.hh"
#include "cpu/inst_seq.hh"
#include "cpu/static_inst_fwd.hh"
#include "cpu/o3/dyn_inst_ptr.hh"
#include "cpu/o3/limits.hh"

namespace gem5
{
struct BaseO3CPUParams;
class Packet;
namespace o3
{
class CPU;
class VmtRms;

class VMT
{
  public:
    VMT(CPU *cpu, const BaseO3CPUParams &params);

    bool ksimEnabled() const { return ksim; }
    bool sliceBoundary(const DynInstPtr &inst, PCStateBase &next);
    bool discardingSliceTail(ThreadID tid) const
    {
        return ksim && (context[tid].state == Finishing ||
                        context[tid].state == Finished);
    }
    bool roiEnabled() const { return roiStart != 0; }
    bool isMarker(const StaticInstPtr &inst) const;
    StaticInstPtr marker(const StaticInstPtr &inst) const;
    bool enabled() const { return slots != 0; }
    unsigned numSlots() const { return slots; }
    bool canRun(ThreadID tid) const
    {
        return (!enabled() && !roiEnabled()) ||
               context[tid].state == Running;
    }

    void tick();
    void retire(ThreadID tid);
    ~VMT();
    void committed(const DynInstPtr &inst);
    void issueRms();
    bool rmsResponse(Packet *pkt);
    void sent(const DynInstPtr &inst, const void *request);
    void response(const DynInstPtr &inst, const void *request);
    bool startSwap(const DynInstPtr &inst);

  private:
    CPU *const cpu;
    std::unique_ptr<VmtRms> rms;
    const unsigned slots;
    const unsigned logical;
    const unsigned missCycles;
    const unsigned quantum;
    const bool noTransfer;
    const unsigned switchCycles;
    const unsigned asidCycles;
    const unsigned drainGuard;
    const unsigned robBudget;
    const unsigned lqBudget;
    const unsigned sqBudget;
    unsigned iqBudget = 0;
    uint64_t now = 0;

    // No transfer while preparing the common starting state. The batch
    // barrier also applies to standalone, two-thread O3 (vmtSlots == 0).
    const uint32_t roiStart;
    const bool ksim;
    struct Slice {
        Addr entry = 0, stop = 0, resume = 0, start = 0;
        bool fromEntry = false;
        uint64_t budget = 0, hit = 0, seen = 0;
        uint64_t path = 14695981039346656037ULL;
    };
    std::array<Slice, MaxThreads> slices;
    void setupKsim(const BaseO3CPUParams &p);
    bool roiLive = false;
    bool releasePending = false;
    unsigned starts = 0;
    unsigned ends = 0;
    uint64_t lastStart = 0;
    void setupRoi();
    void roiTick();
    void commitMarker(const DynInstPtr &inst);

    enum State { Ready, Running, Draining, Waiting, Reserved, Parked, Finishing, Finished };
    struct Context {
        State state = Ready;
        int slot = -1;
        InstSeqNum wakeOn = 0;
        InstSeqNum skipped = 0;
        bool needProgress = false;
        bool firstGrant = true;
        uint64_t suspendedAt = 0;
    };
    struct Slot {
        ThreadID owner = InvalidThreadID;
        ThreadID next = InvalidThreadID;
        uint64_t grantedAt = 0;
        uint64_t started = 0;
        uint64_t delayLeft = 0;
    };
    struct Pending {
        ThreadID tid;
        uint64_t sentAt;
        const void *request;
    };

    std::array<Context, MaxThreads> context;
    std::array<Slot, MaxThreads> slot;
    std::deque<ThreadID> queue;
    std::unordered_map<InstSeqNum, Pending> pending;

    ThreadID takeReady();
    void activate(unsigned idx, ThreadID tid);
    void service(unsigned idx);
    void audit();

    struct Stats : public statistics::Group {
        Stats(CPU *cpu, unsigned count);
        statistics::Scalar switches;
        statistics::Scalar wakeups;
        statistics::Scalar switchIns;
        statistics::Scalar exitRefills;
        statistics::Scalar noReady;
        statistics::Scalar blockedCycles;
        statistics::Scalar switchSlotCycles;
        statistics::Scalar drainSlotCycles;
        statistics::Scalar runningSlotCycles;
        statistics::Scalar emptySlotCycles;
        statistics::Scalar maxRunning;
        statistics::Scalar maxResident;
        statistics::Scalar maxROB;
        statistics::Scalar maxIQ;
        statistics::Scalar maxLQ;
        statistics::Scalar maxSQ;
        statistics::Scalar squashedROB;
        statistics::Scalar requestAge;
        statistics::Scalar wakeLatency;
        statistics::Vector swapsByThread;
        statistics::Vector activeByThread;
        statistics::Vector wakeByThread;
    } stats;
};

} // namespace o3
} // namespace gem5
#endif
