// SPDX-License-Identifier: BSD-3-Clause
// RMS traffic uses the same classic D-cache request port as program loads.
// Each completed load is compared against an independent functional image.
#include "cpu/o3/vmt_rms.hh"

#include <cstdlib>

#include "arch/arm/page_size.hh"
#include "arch/arm/regs/cc.hh"
#include "arch/arm/regs/int.hh"
#include "base/logging.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "cpu/o3/lsq.hh"
#include "cpu/thread_context.hh"
#include "mem/packet_access.hh"
#include "params/BaseO3CPU.hh"
#include "sim/se_workload.hh"
#include "sim/system.hh"

namespace gem5
{
namespace o3
{

namespace
{
constexpr unsigned IntCount = ArmISA::int_reg::NumRegs;
constexpr unsigned ScalarCount = IntCount + ArmISA::cc_reg::NumRegs;
}

VmtRms::Stats::Stats(CPU *cpu)
    : statistics::Group(cpu, "vmtRms"),
      ADD_STAT(saves, statistics::units::Count::get(),
               "Dirty scalar words to save on mid-task swaps"),
      ADD_STAT(restores, statistics::units::Count::get(),
               "Words restored using both histories and initial differences"),
      ADD_STAT(saveBytes, statistics::units::Byte::get(),
               "Payload of register save operations, before line effects"),
      ADD_STAT(restoreBytes, statistics::units::Byte::get(),
               "Payload of register restore operations, before line effects"),
      ADD_STAT(nominalCycles, statistics::units::Cycle::get(),
               "Transfer cycle lower bound at the selected per-slot rate"),
      ADD_STAT(slotCycles, statistics::units::Cycle::get(),
               "Total slots blocked for RMS transfers, including responses"),
      ADD_STAT(packets, statistics::units::Count::get(),
               "RMS D-cache requests accepted"),
      ADD_STAT(responses, statistics::units::Count::get(),
               "RMS D-cache responses received"),
      ADD_STAT(checked, statistics::units::Count::get(),
               "Read-back payloads verified against retained scalar state"),
      ADD_STAT(retries, statistics::units::Count::get(),
               "RMS packet sends rejected by D-cache"),
      ADD_STAT(untrackedDests, statistics::units::Count::get(),
               "Committed non-scalar destinations outside transfer model"),
      ADD_STAT(recoveredDirty, statistics::units::Count::get(),
               "Scalar value changes not attributed to committed destinations"),
      ADD_STAT(initialVariants, statistics::units::Count::get(),
               "Scalar positions with distinct values at process startup"),
      ADD_STAT(additionalRestores, statistics::units::Count::get(),
               "Extra restore words over incoming written OR outgoing dirty"),
      ADD_STAT(legacyDifferent, statistics::units::Count::get(),
               "Additional words that actually differ at handoff"),
      ADD_STAT(handoffChecks, statistics::units::Count::get(),
               "Transfers audited by reconstructing the complete scalar state"),
      ADD_STAT(handoffWords, statistics::units::Count::get(),
               "Scalar words compared including untouched positions")
{}

VmtRms::VmtRms(CPU *c, const BaseO3CPUParams &p)
    : cpu(c), slots(p.vmtSlots), logical(p.numThreads),
      lanes(p.vmtRmsLanes), timing(p.vmtRmsTiming), stats(c)
{
    static_assert(ScalarCount <= Words, "Increase the scalar mask size");
    fatal_if(timing && !lanes, "Timing RMS needs a nonzero vmtRmsLanes");
    fatal_if(lanes > Words, "Too many RMS lanes");
}

// Use flat IDs to read the committed rename map, including banked integer
// registers. The controller never uses a renamed speculative destination.
RegVal
VmtRms::scalar(ThreadID tid, unsigned word) const
{
    if (word < IntCount)
        return cpu->getArchReg(ArmISA::flatIntRegClass[word], tid);
    return cpu->getArchReg(ArmISA::ccRegClass[word - IntCount], tid);
}

void
VmtRms::initialize()
{
    if (initialized)
        return;
    initialized = true;
    auto *se = dynamic_cast<SEWorkload *>(cpu->system->workload);
    fatal_if(!se, "RMS requires SE address spaces");
    // Keep page allocation, transfer count and arbitration identical.
    // Only the offset inside each private page changes in the layout test.
    const char *layout = std::getenv("VMT_RMS_STRIDE_LINES");
    fatal_if(layout && ((*layout != '0' && *layout != '7') || layout[1]),
             "VMT_RMS_STRIDE_LINES must be 0 (aligned) or 7 (staggered)");
    const unsigned stride = layout && *layout == '7' ? 7 : 0;
    const Addr line = cpu->system->cacheLineSize();
    for (unsigned i = 0; i < logical; ++i) {
        auto &frame = frames[i];
        for (unsigned word = 0; word < ScalarCount; ++word) {
            frame.image[word] = scalar(i, word);
            if (frame.image[word] != frames[0].image[word])
                initialDifferences.set(word);
        }
        if (timing) {
            // Allocate from the SE physical allocator, never from a guessed
            // high address. No Process page table points to these pages.
            const Addr page = se->allocPhysPages(1);
            const Addr offset = Addr(i) * stride * line;
            fatal_if(offset + ScalarCount * Bytes > ArmISA::PageBytes,
                     "RMS frame for tid=%u would cross the reserved page", i);
            frame.base = page + offset;
            cpu->system->physProxy.writeBlob(frame.base, frame.image.data(),
                                             ScalarCount * Bytes);
            inform("VMT_RMS tid=%u pa=%#x scalarWords=%u page=%#x "
                   "strideLines=%u lineBytes=%u offset=%u",
                   i, frame.base, ScalarCount, page, stride, line, offset);
        }
    }
    stats.initialVariants += initialDifferences.count();
    inform("VMT_RMS_MASK initialVariants=%u scalarWords=%u",
           unsigned(initialDifferences.count()), ScalarCount);
}

void
VmtRms::committed(const DynInstPtr &inst)
{
    if (!inst->readPredicate())
        return;
    auto &dirty = frames[inst->threadNumber].dirty;
    for (size_t d = 0; d < inst->numDestRegs(); ++d) {
        const auto &reg = inst->flattenedDestIdx(d);
        switch (reg.classValue()) {
          case IntRegClass:
            if (reg != ArmISA::int_reg::Zero)
                dirty.set(reg.index());
            break;
          case CCRegClass:
            if (reg != ArmISA::cc_reg::Zero)
                dirty.set(IntCount + reg.index());
            break;
          case InvalidRegClass:
            break;
          default:
            ++stats.untrackedDests;
            break;
        }
    }
}

void
VmtRms::start(unsigned idx, ThreadID old, ThreadID incoming)
{
    auto &t = transfers[idx];
    auto &out = frames[old];
    auto &in = frames[incoming];
    panic_if(t.pending || t.retry || !t.ops.empty() || old == incoming,
             "RMS transfer reuse while busy");
    ++t.epoch;
    t.busy = true;

    // Capture implicit SE register changes as well, e.g. a syscall return
    // directly updating the architectural state instead of an O3 dest.
    for (unsigned w = 0; w < ScalarCount; ++w) {
        const auto value = scalar(old, w);
        if (value != out.image[w] && !out.dirty.test(w)) {
            out.dirty.set(w);
            ++stats.recoveredDirty;
        }
        out.image[w] = value;
    }
    const Mask save = out.dirty;
    // Different processes can enter with different initial registers.
    // If an outgoing process resumed with a non-default register, it
    // could also still hold that value across a read-only epoch.
    // Use masks alone for scheduling. Value comparisons below are audit
    // instrumentation, never an oracle for deciding which packets to issue.
    const Mask legacy = in.written | save;
    const Mask restore = legacy | out.written | initialDifferences;
    stats.additionalRestores += (restore & ~legacy).count();
    for (unsigned w = 0; w < ScalarCount; ++w) {
        if (!legacy.test(w) && out.image[w] != in.image[w]) {
            ++stats.legacyDifferent;
            panic_if(!restore.test(w), "Missing scalar state at handoff");
        }
    }
    if (timing)
        t.shadow = out.image;
    out.written |= save;
    out.dirty.reset();
    stats.saves += save.count();
    stats.restores += restore.count();
    stats.saveBytes += save.count() * Bytes;
    stats.restoreBytes += restore.count() * Bytes;
    if (!lanes)
        return;
    const uint64_t lower = (save.count() + lanes - 1) / lanes +
                            (restore.count() + lanes - 1) / lanes;
    stats.nominalCycles += lower;
    if (!timing) {
        t.remaining = lower;
        return;
    }

    // First dispatch stores, then loads in a new cycle. The physical frames
    // are distinct so their responses may overlap. No owner can be resumed
    // until all sends and acknowledgements for this transfer are complete.
    for (unsigned w = 0; w < ScalarCount; ++w)
        if (save.test(w))
            t.ops.push_back({old, w, false});
    for (unsigned w = 0; w < ScalarCount; ++w)
        if (restore.test(w))
            t.ops.push_back({incoming, w, true});
}

bool
VmtRms::hold(unsigned idx, ThreadID old, ThreadID incoming)
{
    auto &t = transfers[idx];
    if (!t.busy)
        start(idx, old, incoming);
    if (t.remaining || !t.ops.empty() || t.pending) {
        if (t.remaining)
            --t.remaining;
        ++stats.slotCycles;
        return true;
    }
    if (timing) {
        // A reused slot begins with the outgoing values. Only successful
        // read responses may replace words in its audit image. The entire
        // result must match the incoming context, including skipped words.
        for (unsigned w = 0; w < ScalarCount; ++w) {
            panic_if(t.shadow[w] != frames[incoming].image[w] ||
                     t.shadow[w] != scalar(incoming, w),
                     "RMS handoff mismatch: %u -> %u word=%u",
                     old, incoming, w);
        }
        ++stats.handoffChecks;
        stats.handoffWords += ScalarCount;
    }
    t.busy = false;
    return false;
}

Packet *
VmtRms::packet(unsigned idx, const Op &op)
{
    const auto &frame = frames[op.tid];
    auto req = std::make_shared<Request>(
        frame.base + op.word * Bytes, Bytes, Request::Flags{},
        cpu->dataRequestorId());
    req->setContext(cpu->tcBase(op.tid)->contextId());
    req->taskId(cpu->taskId());
    auto *pkt = op.read ? Packet::createRead(req) : Packet::createWrite(req);
    pkt->allocate();
    if (!op.read)
        pkt->setRaw<RegVal>(frame.image[op.word]);
    pkt->senderState = new Sender(idx, transfers[idx].epoch, op);
    return pkt;
}

bool
VmtRms::trySend(unsigned idx, LSQ &lsq)
{
    auto &t = transfers[idx];
    const auto op = t.ops.front();
    if (lsq.cacheBlocked() || !lsq.cachePortAvailable(op.read))
        return false;
    if (!t.retry)
        t.retry = packet(idx, op);
    if (!lsq.getDataPort().sendTimingReq(t.retry)) {
        // LSQ::recvReqRetry clears this flag. Preserve the rejected packet
        // and retry only after that handshake, never bypass demand traffic.
        lsq.cacheBlocked(true);
        ++stats.retries;
        return false;
    }
    lsq.cachePortBusy(op.read);
    t.retry = nullptr;
    t.ops.pop_front();
    ++t.pending;
    ++stats.packets;
    return true;
}

void
VmtRms::issue(LSQ &lsq)
{
    if (!timing)
        return;
    // IEW has issued demand operations and store writebacks already.
    // Share its physical ports and arbitrate the first slot round-robin.
    for (unsigned n = 0; n < slots; ++n) {
        const unsigned idx = (first + n) % slots;
        auto &t = transfers[idx];
        if (t.ops.empty())
            continue;
        const bool read = t.ops.front().read;
        for (unsigned k = 0; k < lanes && !t.ops.empty(); ++k) {
            if (t.ops.front().read != read || !trySend(idx, lsq))
                break;
        }
    }
    first = (first + 1) % slots;
}

bool
VmtRms::response(Packet *pkt)
{
    if (!timing)
        return false;
    auto *sender = dynamic_cast<Sender *>(pkt->senderState);
    if (!sender)
        return false;
    auto &t = transfers[sender->slot];
    const auto op = sender->op;
    const auto &frame = frames[op.tid];
    panic_if(!t.busy || sender->epoch != t.epoch || !t.pending ||
             pkt->isError() || pkt->getAddr() != frame.base + op.word * Bytes,
             "Invalid RMS timing response");
    if (op.read) {
        const auto value = pkt->getRaw<RegVal>();
        panic_if(value != frame.image[op.word] ||
                 value != scalar(op.tid, op.word),
                 "RMS read-back mismatch: tid=%d word=%u", op.tid, op.word);
        t.shadow[op.word] = value;
        ++stats.checked;
    }
    --t.pending;
    ++stats.responses;
    delete sender;
    pkt->senderState = nullptr;
    delete pkt;
    return true;
}

} // namespace o3
} // namespace gem5
