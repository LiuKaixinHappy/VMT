// SPDX-License-Identifier: BSD-3-Clause
// Long-latency load triggered, precise squash and replay for gem5 O3 SE.
#include "cpu/o3/vmt.hh"
#include "cpu/o3/vmt_rms.hh"

#include <algorithm>

#include "base/logging.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "cpu/thread_context.hh"
#include "enums/CommitPolicy.hh"
#include "enums/SMTFetchPolicy.hh"
#include "enums/SMTQueuePolicy.hh"
#include "params/BaseO3CPU.hh"
#include "sim/full_system.hh"

namespace gem5
{
// ARM SE sensitivity model. No-op in the default, ASID-tagged configuration.
void vmtEvictAsid(ThreadContext *);

namespace o3
{

VMT::Stats::Stats(CPU *cpu, unsigned count)
    : statistics::Group(cpu, "vmt"),
      ADD_STAT(switches, statistics::units::Count::get(),
               "Mid-task swaps requested at the ROB head"),
      ADD_STAT(wakeups, statistics::units::Count::get(),
               "Matching responses to suspended head loads"),
      ADD_STAT(switchIns, statistics::units::Count::get(),
               "Completed swaps after draining and modeled delay"),
      ADD_STAT(exitRefills, statistics::units::Count::get(),
               "Slots refilled after their previous owner exited"),
      ADD_STAT(noReady, statistics::units::Count::get(),
               "Distinct eligible loads delayed by no ready replacement"),
      ADD_STAT(blockedCycles, statistics::units::Cycle::get(),
               "Sum of context cycles waiting for a matching response"),
      ADD_STAT(switchSlotCycles, statistics::units::Cycle::get(),
               "Slot cycles charged to context transfer plus ASID change"),
      ADD_STAT(drainSlotCycles, statistics::units::Cycle::get(),
               "Slot cycles spent draining a squashed context"),
      ADD_STAT(runningSlotCycles, statistics::units::Cycle::get(),
               "Slot cycles assigned to running contexts, including stalls"),
      ADD_STAT(emptySlotCycles, statistics::units::Cycle::get(),
               "Unassigned slot cycles including tail effects"),
      ADD_STAT(maxRunning, statistics::units::Count::get(),
               "Peak number of contexts with execution permission"),
      ADD_STAT(maxResident, statistics::units::Count::get(),
               "Peak number of contexts owning any ROB, IQ or LSQ entries"),
      ADD_STAT(maxROB, statistics::units::Count::get(), "Peak ROB use"),
      ADD_STAT(maxIQ, statistics::units::Count::get(), "Peak IQ use"),
      ADD_STAT(maxLQ, statistics::units::Count::get(), "Peak LQ use"),
      ADD_STAT(maxSQ, statistics::units::Count::get(), "Peak SQ use"),
      ADD_STAT(squashedROB, statistics::units::Count::get(),
               "ROB entries discarded at VMT swaps, including head loads"),
      ADD_STAT(requestAge, statistics::units::Cycle::get(),
               "Sum of triggering request ages at swap decision"),
      ADD_STAT(wakeLatency, statistics::units::Cycle::get(),
               "Sum of cycles from decision to arrival of original response"),
      ADD_STAT(swapsByThread, statistics::units::Count::get(),
               "Swaps by outgoing logical context"),
      ADD_STAT(activeByThread, statistics::units::Cycle::get(),
               "Cycles granted per logical context"),
      ADD_STAT(wakeByThread, statistics::units::Count::get(),
               "Matched wakeups per logical context")
{
    swapsByThread.init(count);
    activeByThread.init(count);
    wakeByThread.init(count);
}

VMT::VMT(CPU *c, const BaseO3CPUParams &p)
    : cpu(c), slots(p.vmtSlots), logical(p.numThreads),
      missCycles(p.vmtMissCycles), quantum(p.vmtQuantum),
      noTransfer(p.vmtNoTransfer), switchCycles(p.vmtSwitchCycles),
      asidCycles(p.vmtAsidCycles),
      drainGuard(std::max({uint64_t(p.commitToIEWDelay),
                           uint64_t(p.commitToRenameDelay),
                           uint64_t(p.commitToDecodeDelay),
                           uint64_t(p.commitToFetchDelay)})),
      robBudget(p.numROBEntries), lqBudget(p.LQEntries),
      sqBudget(p.SQEntries),
      roiStart(p.vmtRoiStart), ksim(p.vmtKsim), stats(c, p.numThreads)
{
    fatal_if(quantum && (missCycles || !enabled()),
             "Time slices require the slot scheduler without load triggers");
    fatal_if(noTransfer && (!enabled() || !missCycles || switchCycles ||
             asidCycles || !p.vmtRmsTiming),
             "Transfer ablation needs VMT, zero fixed delay and RMS frames");
    if (roiEnabled())
        setupRoi();
    if (ksim)
        setupKsim(p);
    if (!enabled())
        return;
    fatal_if(FullSystem || slots > logical || logical > MaxThreads ||
             logical != p.workload.size() || logical < 2,
             "VMT needs one SE process per logical context and "
             "1 <= vmtSlots <= numThreads, numThreads >= 2");
    fatal_if(p.smtFetchPolicy != SMTFetchPolicy::RoundRobin ||
             p.smtCommitPolicy != CommitPolicy::RoundRobin ||
             p.smtROBPolicy != SMTQueuePolicy::Partitioned ||
             p.smtLSQPolicy != SMTQueuePolicy::Partitioned ||
             p.smtNumFetchingThreads != 1 || drainGuard != 1 ||
             p.squashWidth.has_value(),
             "VMT needs RR fetch/commit, one fetch slot, partitioned "
             "ROB/LSQ, 1-cycle commit feedback and full-width squash");
    for (const auto *iq : p.instQueues)
        iqBudget += iq->numEntries();
    fatal_if(slots > std::min({iqBudget, robBudget, lqBudget, sqBudget}),
             "Not enough entries for one partition per physical slot");

    rms = std::make_unique<VmtRms>(cpu, p);
    // Explicit markerless starts are parked before the first fetch. Only
    // jobs that need to execute a real START participate in preparation.
    unsigned admitted = 0;
    for (unsigned i = 0; i < logical; ++i) {
        if (context[i].state == Parked)
            continue;
        if (admitted < slots)
            activate(admitted++, i);
        else
            queue.push_back(i);
    }
    inform("VMT_CONFIG slots=%u logical=%u miss=%u state=%u asid=%u "
           "ROB=%u IQ=%u LQ=%u SQ=%u",
           slots, logical, missCycles, switchCycles, asidCycles,
           robBudget, iqBudget, lqBudget, sqBudget);
}

ThreadID
VMT::takeReady()
{
    // One circular scan. Never pick an unreturned load, even at the tail.
    size_t remaining = queue.size();
    while (remaining--) {
        const ThreadID tid = queue.front();
        queue.pop_front();
        auto &ctx = context[tid];
        panic_if((ctx.state != Ready && ctx.state != Waiting) ||
                 ctx.slot != -1, "Inconsistent VMT queue membership");
        if (ctx.state == Ready) {
            panic_if(ctx.wakeOn, "VMT tried to resume before response");
            ctx.state = Reserved;
            return tid;
        }
        queue.push_back(tid);
    }
    return InvalidThreadID;
}

void
VMT::activate(unsigned idx, ThreadID tid)
{
    auto &ctx = context[tid];
    panic_if((ctx.state != Reserved && ctx.state != Ready) ||
             ctx.slot != -1 || ctx.wakeOn,
             "VMT activated a non-ready context");
    ctx.state = Running;
    ctx.slot = idx;
    slot[idx] = Slot{};
    slot[idx].owner = tid;
    // The initial owners are assigned in the constructor at cycle zero.
    // Subsequent grants, including the ROI release, occur inside tick().
    slot[idx].grantedAt = cpu->curCycle();
}

void
VMT::retire(ThreadID tid)
{
    auto &ctx = context[tid];
    panic_if(ctx.state != Running || ctx.slot < 0 ||
             slot[ctx.slot].owner != tid,
             "VMT retirement without an execution slot");
    slot[ctx.slot] = Slot{};
    ctx.state = Finished;
    ctx.slot = -1;
}

VMT::~VMT() = default;

void
VMT::committed(const DynInstPtr &inst)
{
    if (roiEnabled()) {
        if (isMarker(inst->staticInst)) {
            commitMarker(inst);
            return;
        }
        if (!roiLive || !enabled())
            return;
    }
    context[inst->threadNumber].needProgress = false;
    rms->committed(inst);
}

void
VMT::issueRms()
{
    if (!roiEnabled() || roiLive)
        rms->issue(cpu->iew.ldstQueue);
}

bool
VMT::rmsResponse(Packet *pkt)
{
    return rms->response(pkt);
}

void
VMT::sent(const DynInstPtr &inst, const void *request)
{
    if ((roiEnabled() && !roiLive) ||
        !missCycles || inst->isMicroop() || inst->isAtomic() ||
        inst->isDataPrefetch() || inst->isInstPrefetch() ||
        inst->isHtmCmd() || inst->strictlyOrdered() || inst->isSquashed())
        return;
    // Only single-packet, cacheable, ordinary reads are tracked. Retain the
    // original sender-state identity as well as the dynamic instruction tag.
    pending[inst->seqNum] = {inst->threadNumber, now, request};
}

void
VMT::response(const DynInstPtr &inst, const void *request)
{
    const auto it = pending.find(inst->seqNum);
    if (it == pending.end() || it->second.request != request)
        return;
    const ThreadID tid = inst->threadNumber;
    panic_if(it->second.tid != tid, "VMT response context mismatch");
    pending.erase(it);
    auto &ctx = context[tid];
    if (ctx.wakeOn != inst->seqNum)
        return;
    panic_if(ctx.state != Waiting && ctx.state != Draining,
             "VMT wakeup for a context not suspended");
    ctx.wakeOn = 0;
    if (ctx.state == Waiting)
        ctx.state = Ready;
    ++stats.wakeups;
    ++stats.wakeByThread[tid];
    stats.wakeLatency += uint64_t(cpu->curCycle()) - ctx.suspendedAt;
    cpu->wakeCPU();
}

bool
VMT::startSwap(const DynInstPtr &inst)
{
    if ((roiEnabled() && !roiLive) || (!quantum && !missCycles) ||
        inst->isSquashed() || inst->getFault() != NoFault)
        return false;
    const ThreadID tid = inst->threadNumber;
    auto &ctx = context[tid];
    // Force forward progress even if a reloaded cache line is evicted again
    // before this process can reclaim a slot.
    if (ctx.state != Running || ctx.needProgress)
        return false;
    uint64_t age = 0;
    if (quantum) {
        // Time slicing is independent of memory responses. Defer expiry
        // across macro-ops and instructions with non-replayable effects.
        // squashAll restarts at the first *uncommitted* instruction.
        if (now - slot[ctx.slot].grantedAt + 1 < quantum ||
            inst->isMicroop() || inst->isNonSpeculative() ||
            inst->isAtomic() || inst->isStoreConditional() ||
            inst->isHtmCmd() || inst->strictlyOrdered() ||
            inst->isQuiesce() || inst->isSquashAfter())
            return false;
    } else {
        if (!inst->isLoad() || inst->readyToCommit() || inst->isExecuted())
            return false;
        const auto it = pending.find(inst->seqNum);
        if (it == pending.end() || now - it->second.sentAt < missCycles)
            return false;
        panic_if(it->second.tid != tid, "VMT request owner mismatch");
        age = now - it->second.sentAt;
    }
    const ThreadID replacement = takeReady();
    if (replacement == InvalidThreadID) {
        if (!quantum && ctx.skipped != inst->seqNum) {
            ctx.skipped = inst->seqNum;
            ++stats.noReady;
        }
        return false;
    }

    auto &s = slot[ctx.slot];
    panic_if(s.owner != tid || s.next != InvalidThreadID,
             "VMT replacement already in progress");
    s.next = replacement;
    s.started = now;
    s.delayLeft = uint64_t(switchCycles) + asidCycles;
    ctx.state = Draining;
    // An expired RR context is ready again as soon as it drains.
    ctx.wakeOn = quantum ? 0 : inst->seqNum;
    ctx.suspendedAt = now;
    ctx.needProgress = true;
    ++stats.switches;
    ++stats.swapsByThread[tid];
    stats.requestAge += age;
    stats.squashedROB += cpu->rob.countInsts(tid);
    gem5::vmtEvictAsid(cpu->tcBase(tid));
    return true;
}

void
VMT::service(unsigned idx)
{
    auto &s = slot[idx];
    // A count/PC boundary may still have younger work in flight. The
    // departing context retains the slot until its real squash has drained.
    if (ksim && s.owner != InvalidThreadID &&
        context[s.owner].state == Finishing) {
        const ThreadID tid = s.owner;
        if (now - s.started <= drainGuard + 1 || !cpu->rob.isEmpty(tid) ||
            cpu->iew.instQueue.getCount(tid) ||
            cpu->iew.ldstQueue.getCount(tid)) {
            ++stats.drainSlotCycles;
            return;
        }
        context[tid].slot = -1;
        context[tid].state = Finished;
        s = Slot{};
    }
    if (s.owner == InvalidThreadID) {
        const ThreadID tid = takeReady();
        if (tid != InvalidThreadID) {
            ++stats.exitRefills;
            activate(idx, tid);
        }
        return;
    }
    if (s.next == InvalidThreadID)
        return;

    // Commit has initiated a real squash, including the head load. Keep
    // ownership until the feedback has arrived and the ROB/IQ/LSQ are clear.
    // The LSQ sender state can outlive its queue entry and wake a parked task.
    const ThreadID old = s.owner;
    if (now - s.started <= drainGuard || !cpu->rob.isEmpty(old) ||
        cpu->iew.instQueue.getCount(old) ||
        cpu->iew.ldstQueue.getCount(old)) {
        ++stats.drainSlotCycles;
        return;
    }
    if (s.delayLeft) {
        --s.delayLeft;
        ++stats.switchSlotCycles;
        return;
    }
    // Preserve the physical allocation of every frame in the ablation.
    // Drain, squash, replay and cache effects of the program still apply.
    if (!noTransfer && rms->hold(idx, old, s.next))
        return;
    auto &out = context[old];
    out.slot = -1;
    out.state = out.wakeOn ? Waiting : Ready;
    queue.push_back(old);
    activate(idx, s.next);
    ++stats.switchIns;
}

void
VMT::audit()
{
    unsigned running = 0, resident = 0, rob = 0, iq = 0, lq = 0, sq = 0;
    for (unsigned id = 0; id < logical; ++id) {
        auto &ctx = context[id];
        if (ctx.wakeOn)
            ++stats.blockedCycles;
        if (ctx.state == Running) {
            if (ctx.firstGrant && (!roiEnabled() || roiLive)) {
                inform("VMT_GRANT tid=%u tick=%llu", id, curTick());
                ctx.firstGrant = false;
            }
            ++running;
            ++stats.activeByThread[id];
            ++stats.runningSlotCycles;
        }
        const unsigned r = cpu->rob.countInsts(id);
        const unsigned q = cpu->iew.instQueue.getCount(id);
        const unsigned l = cpu->iew.ldstQueue.numLoads(id);
        const unsigned s = cpu->iew.ldstQueue.numStores(id);
        if (r || q || l || s) {
            panic_if(ctx.slot < 0 || slot[ctx.slot].owner != id,
                     "VMT inactive context retained pipeline resources");
            ++resident;
        }
        rob += r;
        iq += q;
        lq += l;
        sq += s;
    }
    panic_if(running > slots || resident > slots || rob > robBudget ||
             iq > iqBudget || lq > lqBudget || sq > sqBudget,
             "VMT physical capacity exceeded");
    auto peak = [](statistics::Scalar &v, unsigned current) {
        if (current > v.value())
            v = current;
    };
    peak(stats.maxRunning, running);
    peak(stats.maxResident, resident);
    peak(stats.maxROB, rob);
    peak(stats.maxIQ, iq);
    peak(stats.maxLQ, lq);
    peak(stats.maxSQ, sq);
}

void
VMT::tick()
{
    if (roiEnabled() && !roiLive)
        roiTick();
    if (!enabled())
        return;
    if (!roiEnabled() || roiLive)
        rms->initialize();
    // With no oversubscription, preserve the stock O3 idle clock gating.
    // CPU::wakeCPU includes skipped idle cycles in numCycles. Neither
    // slot can be transferring or pending a replacement in this case.
    const uint64_t cycle = cpu->curCycle();
    if (logical == slots && cycle > now + 1) {
        const uint64_t skipped = cycle - now - 1;
        for (unsigned i = 0; i < slots; ++i) {
            const ThreadID tid = slot[i].owner;
            if (tid == InvalidThreadID) {
                stats.emptySlotCycles += skipped;
            } else {
                panic_if(context[tid].state != Running,
                         "Unaccounted VMT transfer during CPU idle");
                stats.activeByThread[tid] += skipped;
                stats.runningSlotCycles += skipped;
            }
        }
    }
    now = cycle;
    for (unsigned i = 0; i < slots; ++i) {
        service(i);
        if (slot[i].owner == InvalidThreadID)
            ++stats.emptySlotCycles;
    }
    audit();
    // Keep the scheduler counting down even when both slots are changing
    // owners and no pipeline stage has work this cycle.
    if (logical > slots)
        cpu->activityThisCycle();
}

} // namespace o3
} // namespace gem5
