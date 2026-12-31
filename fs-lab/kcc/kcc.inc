// SPDX-License-Identifier: BSD-3-Clause
// Included from base.cc inside namespace gem5. Only timing O3 can shorten
// responses. PC matching mirrors the unmodified AArch64 save/restore opcodes.
bool
BaseCache::kccQualified(PacketPtr pkt) const
{
    const RequestPtr &r = pkt->req;
    return r && r->hasPC() && r->hasVaddr() && r->hasPaddr() &&
           r->hasContextId() && !r->isInstFetch() && !r->isPTWalk() &&
           !r->isUncacheable() && !r->isStrictlyOrdered() &&
           !r->isPrefetch() && !r->isSecure() &&
           !pkt->fromCache() && !pkt->isMaskedWrite() &&
           r->getVaddr() >= KernelContextCache::KernelMin &&
           pkt->getAddr() < KernelContextCache::Limit;
}

void
BaseCache::kccObserveWrite(CacheBlk *blk, PacketPtr pkt)
{
    if (!kcc.enabled())
        return;
    // Covers evictions, snoop invalidations, data fills and foreign writers.
    // Restrict allocation to ordinary writes visible in this L1D.
    if (!pkt || !system->isTimingMode() || pkt->cmd != MemCmd::WriteReq ||
        blk == tempBlock ||
        !blk->isSet(CacheBlk::ReadableBit) || !kccQualified(pkt)) {
        kcc.invalidate(regenerateBlkAddr(blk), stats);
        return;
    }
    kcc.store(curCycle(), pkt->getAddr(), pkt->getSize(),
              kcc.saveOp(pkt->req->getPC()),
              blk->data + pkt->getOffset(blkSize), stats);
}

Tick
BaseCache::kccResponse(PacketPtr pkt, CacheBlk *blk, bool satisfied,
                       Tick ordinary)
{
    if (pkt->cmd != MemCmd::ReadReq || !kccQualified(pkt))
        return ordinary;
    const unsigned op = kcc.restoreOp(pkt->req->getPC());
    if (op == KernelContextCache::NoOp)
        return ordinary;
    ++stats.kccRestoreReads;

    // Retain translation, forwarding, physical tag and coherence eligibility.
    // No acceleration of a miss, fill, unreadable line or delayed transfer.
    if (!satisfied || !blk || blk == tempBlock ||
        !blk->isSet(CacheBlk::ReadableBit) ||
        blk->getWhenReady() > curTick() || pkt->headerDelay || pkt->payloadDelay)
        return ordinary;

    const auto *data = kcc.lookup(curCycle(), pkt->getAddr(), pkt->getSize(),
                                  op, stats);
    if (!data)
        return ordinary;

    // satisfyRequest already produced the canonical data. This comparison is
    // a simulation assertion only. A stale KCC payload must fail the run.
    panic_if(std::memcmp(pkt->getConstPtr<uint8_t>(), data, pkt->getSize()),
             "KCC stale data for PA %#x PC %#x", pkt->getAddr(),
             pkt->req->getPC());
    if (kcc.monitor())
        return ordinary;

    // Parallel lookup: a slow secondary response never delays normal L1D.
    // Normal CPU-side timing queue, backpressure and LSQ writeback still apply.
    const Tick early = clockEdge(Cycles(kcc.latency()));
    if (early >= ordinary)
        return ordinary;
    std::memcpy(pkt->getPtr<uint8_t>(), data, pkt->getSize());
    ++stats.kccForwarded;
    stats.kccServiceCycles += (ordinary - early) / clockPeriod();
    return early;
}
