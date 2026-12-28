// SPDX-License-Identifier: BSD-3-Clause
// Paired, in-band AArch64 markers for deterministic multi-process SE slices.
#include "cpu/o3/vmt.hh"

#include "arch/arm/insts/static_inst.hh"
#include "base/logging.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "sim/full_system.hh"
#include "sim/sim_exit.hh"

namespace gem5
{
namespace o3
{

namespace
{

constexpr uint32_t Dump = 0xff410110;
constexpr uint32_t Reset = 0xff400110;

// Substituted only in ROI mode, before rename. A plain Gem5Op64 would
// consume x0/x1 as arguments, write x0 and affect global stats on *every*
// process. Stop fetch at the marker, but let an older misprediction or
// load replay squash it normally. Only successful retirement changes state.
class RoiMarker final : public ArmISA::ArmStaticInst
{
  public:
    explicit RoiMarker(ArmISA::ExtMachInst encoding)
        : ArmStaticInst("vmt_roi", encoding, IntAluOp)
    {
        flags[IsPseudo] = true;
        flags[IsNonSpeculative] = true;
        flags[IsQuiesce] = true;
        flags[IsSquashAfter] = true;
        size(4);
    }

    Fault
    execute(ExecContext *, trace::InstRecord *) const override
    {
        return NoFault;
    }
};

} // anonymous namespace

bool
VMT::isMarker(const StaticInstPtr &inst) const
{
    if (!inst->isPseudo())
        return false;
    const ArmISA::ExtMachInst emi = inst->getEMI();
    const uint32_t word = emi;
    return emi.aarch64 && (word == Dump || word == Reset);
}

StaticInstPtr
VMT::marker(const StaticInstPtr &inst) const
{
    return new RoiMarker(inst->getEMI());
}

void
VMT::setupRoi()
{
    fatal_if(FullSystem || (roiStart != Dump && roiStart != Reset) ||
             (enabled() ? slots != 2 : logical != 2) || logical > MaxThreads,
             "ROI markers require two-slot AArch64 SE or a two-thread reference");
    if (!enabled()) {
        for (unsigned i = 0; i < logical; ++i)
            context[i].state = Running;
    }
}

void
VMT::commitMarker(const DynInstPtr &inst)
{
    const ThreadID tid = inst->threadNumber;
    const uint32_t word = inst->staticInst->getEMI();
    const Addr pc = inst->pcState().instAddr();
    const uint64_t insts = cpu->commitStats[tid]->numInsts.value();
    fatal_if((word == roiStart) == roiLive,
             "ROI T%u unexpected %s marker at PC %#x (expected %s)",
             tid, word == roiStart ? "START" : "END", pc,
             roiLive ? "END" : "START");
    panic_if(context[tid].state != Running, "Non-running ROI T%u", tid);
    // Fetch cannot have crossed this marker. The non-speculative
    // instruction also waited for older stores to finish before executing.
    panic_if(!cpu->rob.isEmpty(tid) || cpu->iew.instQueue.getCount(tid) ||
             cpu->iew.ldstQueue.getCount(tid),
             "ROI T%u has resources left at marker", tid);
    if (enabled())
        retire(tid);
    context[tid].state = roiLive ? Finished : Parked;
    inform("VMT_ROI %s tid=%u tick=%llu pc=%#x word=%#x insts=%llu",
           roiLive ? "END" : "START", tid, curTick(), pc, word, insts);
    if (!roiLive) {
        ++starts;
        lastStart = cpu->curCycle();
    } else {
        fatal_if(insts == 0, "ROI T%u empty region", tid);
        if (++ends == logical)
            exitSimLoop("VMT ROI complete");
    }
}

void
VMT::roiTick()
{
    // No scheduler for bare SMT2, so keep the core clocked while both
    // fetch streams are paused at the common boundary.
    cpu->activityThisCycle();
    if (starts != logical)
        return;

    if (!releasePending) {
        // Allow the commit squash to propagate to the front end before
        // pausing for the single Python stats.reset(). No ROI fetch yet.
        if (uint64_t(cpu->curCycle()) <= lastStart + drainGuard + 1)
            return;
        panic_if(!queue.empty() || !pending.empty(),
                 "Unexpected work outstanding at the ROI barrier");
        releasePending = true;
        exitSimLoop("VMT ROI ready");
        return;
    }

    // First measured tick. Rebuild the original admission order, not the
    // order in which processes completed their different setup routines.
    // VmtRms::initialize() will snapshot these warmed registers now.
    for (unsigned i = 0; i < logical; ++i) {
        auto &ctx = context[i];
        panic_if(ctx.state != Parked || ctx.slot != -1,
                 "ROI T%u missing from the start barrier", i);
        ctx.state = enabled() ? Ready : Running;
        if (enabled()) {
            if (i < slots)
                activate(i, i);
            else
                queue.push_back(i);
        }
    }
    roiLive = true;
}

} // namespace o3
} // namespace gem5
