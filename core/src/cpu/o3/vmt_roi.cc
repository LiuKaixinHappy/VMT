// SPDX-License-Identifier: BSD-3-Clause
// Paired, in-band AArch64 markers for deterministic multi-process SE slices.
#include "cpu/o3/vmt.hh"

#include "arch/arm/insts/static_inst.hh"
#include "base/logging.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "sim/full_system.hh"
#include "sim/process.hh"
#include "params/BaseO3CPU.hh"
#include "params/Process.hh"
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
    // In slice mode match the actual A64 word even when a decoder
    // build did not classify the original instruction as IsPseudo.
    if (!ksim && !inst->isPseudo())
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
    if (ksim) {
        auto &s = slices[tid];
        if (!roiLive) {
            // A launcher can retire arbitrary work before its START. Only
            // the marker that actually commits defines the resume address.
            fatal_if(s.fromEntry || (!insts && pc != s.entry),
                     "KSIM T%u invalid first marker at %#x", tid, pc);
            s.start = pc;
        }
        fatal_if(roiLive && word != roiStart && (s.stop || s.budget),
                 "KSIM T%u reached a reset before the declared boundary", tid);
    }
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
        if (ksim)
            inform("VMT_KSIM PATH tid=%u path=%#x", tid, slices[tid].path);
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

void
VMT::setupKsim(const BaseO3CPUParams &p)
{
    fatal_if(roiStart != Dump || logical != p.workload.size(),
             "KSIM requires the dump START convention and independent workloads");
    for (unsigned i = 0; i < logical; ++i) {
        const auto &pp =
            static_cast<const ProcessParams &>(p.workload[i]->params());
        const auto &win = pp.ksimWindow;
        fatal_if(win.size() != 5 || !win[0] || (win[1] && win[2]) ||
                 bool(win[2]) != bool(win[3]),
                 "Invalid KSIM measurement window for T%u", i);
        auto &s = slices[i];
        s.entry = win[0];
        s.budget = win[1];
        s.stop = win[2];
        s.hit = win[3];
        s.resume = win[4];
        s.fromEntry = pp.ksimStartAtEntry;
        if (s.fromEntry) {
            fatal_if(s.resume, "KSIM T%u cannot redirect a markerless start", i);
            // There is no synthetic instruction, so the first real one will
            // be fetched, executed and counted after the common barrier.
            context[i].state = Parked;
            ++starts;
            inform("VMT_KSIM ENTRY tid=%u tick=%llu pc=%#x", i, curTick(),
                   s.entry);
        }
        inform("VMT_KSIM CONFIG tid=%u entry=%#x budget=%llu stop=%#x "
               "hit=%llu resume=%#x", i, s.entry, s.budget, s.stop,
               s.hit, s.resume);
    }
}

bool
VMT::sliceBoundary(const DynInstPtr &inst, PCStateBase &next)
{
    const ThreadID tid = inst->threadNumber;
    auto &s = slices[tid];
    if (isMarker(inst->staticInst)) {
        // A recorded resume PC is an explicit part of the supplied state.
        // Never derive a control transfer from a byte match in the file.
        if (!roiLive && s.resume)
            next.set(s.resume);
        return false;
    }
    if (inst->isMicroop() && !inst->isLastMicroop())
        return false;

    const Addr pc = inst->pcState().instAddr();
    const auto word = uint32_t(inst->staticInst->getEMI());
    const uint64_t count = cpu->commitStats[tid]->numInsts.value();
    if (!roiLive) {
        if (count == 1) {
            fatal_if(pc != s.entry, "KSIM T%u launched at %#x, expected %#x",
                     tid, pc, s.entry);
            inform("VMT_KSIM PRE tid=%u tick=%llu pc=%#x", tid, curTick(), pc);
        }
        fatal_if(word == 0x14000000,
                 "KSIM T%u reached a self-branch at %#x before START. "
                 "Use --start-at-entry only for an unmarked slice", tid, pc);
        return false;
    }
    if (count == 1) {
        const Addr expected = s.fromEntry ? s.entry :
            (s.resume ? s.resume : s.start + 4);
        fatal_if(pc != expected,
                 "KSIM T%u resumed at %#x, expected %#x", tid, pc, expected);
        inform("VMT_KSIM FIRST tid=%u tick=%llu pc=%#x", tid, curTick(), pc);
    }
    // Cheap deterministic check for different dynamic instruction streams.
    // Each architectural instruction contributes exactly once, after commit.
    s.path = (s.path ^ pc) * 1099511628211ULL;
    s.path = (s.path ^ word) * 1099511628211ULL;
    fatal_if(word == 0x14000000 && pc != s.stop,
             "KSIM T%u reached a self-branch at %#x before the boundary, "
             "refusing to count the spin loop as work", tid, pc);
    if (!s.budget && !s.stop)
        return false;
    if (s.budget) {
        if (count < s.budget)
            return false;
        panic_if(count != s.budget, "KSIM T%u missed commit budget", tid);
    } else if (pc != s.stop || ++s.seen != s.hit) {
        return false;
    }

    auto &ctx = context[tid];
    panic_if(ctx.state != Running, "KSIM T%u finished outside a slot", tid);
    if (enabled()) {
        auto &owner = slot[ctx.slot];
        panic_if(owner.owner != tid || owner.next != InvalidThreadID,
                 "KSIM T%u has an invalid slot at the boundary", tid);
        ctx.state = Finishing;
        owner.started = now;
    } else {
        ctx.state = Finished;
    }
    inform("VMT_KSIM STOP tid=%u tick=%llu pc=%#x by=%s hits=%llu "
           "insts=%llu path=%#x", tid, curTick(), pc,
           s.budget ? "insts" : "pc", s.seen, count, s.path);
    if (++ends == logical)
        exitSimLoop("VMT ROI complete");
    return true;
}


} // namespace o3
} // namespace gem5
