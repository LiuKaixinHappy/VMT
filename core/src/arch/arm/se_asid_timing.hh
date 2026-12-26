// Optional AArch64 SE timing overlay. Linux SE still owns functional mappings.
// Scope: static independent processes with persistent, unique PIDs, 4 KiB pages.
// The model has fully associative LRU I/D TLBs, a unified second level and
// bounded abstract walk units. No guest page-table traffic or OS TLBI emulation.
#ifndef VMT_SE_ASID_TIMING_HH
#define VMT_SE_ASID_TIMING_HH

#include <algorithm>
#include <list>
#include <map>
#include <tuple>
#include <vector>
#include "arch/arm/mmu.hh"
#include "cpu/base.hh"
#include "params/ArmMMU.hh"
#include "sim/process.hh"

namespace gem5::ArmISA {
class SeAsidTiming : public statistics::Group {
    // Thread ID is NOT a translation tag. Use a unique, stable address-space
    // token for each statically loaded process, and a generation for flushes.
    using Key = std::pair<uint64_t, Addr>;
    struct Lru {
        using Entry = std::pair<Key,Addr>;
        std::list<Entry> lines;
        const unsigned capacity;
        Lru(unsigned size) : capacity(size) {}
        bool lookup(const Key &k, Addr ppn) {
            for (auto it = lines.begin(); it != lines.end(); ++it) {
                if (it->first != k) continue;
                // SE functional mapping is the oracle. Remaps cannot reuse old PPNs.
                if (it->second != ppn) {
                    lines.erase(it);
                    return false;
                }
                lines.splice(lines.begin(), lines, it);
                return true;
            }
            return false;
        }
        void fill(const Key &k, Addr ppn) {
            if (!capacity || lookup(k,ppn)) return;
            if (lines.size() >= capacity) lines.pop_back();
            lines.emplace_front(k,ppn);
        }
        void evict(uint64_t asid) {
            lines.remove_if([=](const Entry &e){ return e.first.first == asid; });
        }
    };
    MMU &mmu;
    Lru i, d, shared;
    const bool flush;
    const unsigned l2Cycles, walkCycles;
    std::vector<Tick> freeAt;
    std::map<uint64_t,uint64_t> generation;
    using Pending = std::tuple<Key,Addr,uint64_t>;
    std::map<Pending,Tick> pending;
    statistics::Scalar itlbAccess,dtlbAccess,itlbMiss,dtlbMiss,stlbHit;
    statistics::Scalar walks,coalesced,invalidations,staleReturns,queuedTicks;
  public:
    SeAsidTiming(MMU *parent, const ArmMMUParams &p)
      : statistics::Group(parent,"seTlb"), mmu(*parent),
        i(p.seITlbSize), d(p.seDTlbSize), shared(p.seL2TlbSize),
        flush(p.seFlushOnSwap), l2Cycles(p.seL2Cycles), walkCycles(p.seWalkCycles),
        freeAt(p.seWalkers,0),
        ADD_STAT(itlbAccess,statistics::units::Count::get(),"SE I-TLB timing accesses"),
        ADD_STAT(dtlbAccess,statistics::units::Count::get(),"SE D-TLB timing accesses"),
        ADD_STAT(itlbMiss,statistics::units::Count::get(),"SE I-TLB misses"),
        ADD_STAT(dtlbMiss,statistics::units::Count::get(),"SE D-TLB misses"),
        ADD_STAT(stlbHit,statistics::units::Count::get(),"SE unified TLB hits"),
        ADD_STAT(walks,statistics::units::Count::get(),"Abstract SE walks started"),
        ADD_STAT(coalesced,statistics::units::Count::get(),"Requests joining pending walks"),
        ADD_STAT(invalidations,statistics::units::Count::get(),"Outgoing ASID invalidations"),
        ADD_STAT(staleReturns,statistics::units::Count::get(),"Invalidated fills suppressed"),
        ADD_STAT(queuedTicks,statistics::units::Tick::get(),"Sum of walk queue waits in ticks")
    {
        fatal_if(!l2Cycles || !walkCycles || !p.seWalkers,"Invalid SE walk parameters");
    }

    void evict(uint64_t asid) {
        if (!flush) return;
        ++generation[asid];
        i.evict(asid); d.evict(asid); shared.evict(asid);
        invalidations++;
    }
    bool delay(const RequestPtr &req, Addr va, ThreadContext *tc,
               BaseMMU::Translation *translation, BaseMMU::Mode mode) {
        const bool fetch = mode == BaseMMU::Execute;
        const Key key(tc->getProcessPtr()->pid(),va >> PageShift);
        const Addr ppn = req->getPaddr() >> PageShift;
        if (fetch) itlbAccess++; else dtlbAccess++;
        if ((fetch? i:d).lookup(key,ppn)) return false;
        if (fetch) itlbMiss++; else dtlbMiss++;
        const uint64_t gen = generation[key.first];
        const Pending tag(key,ppn,gen);
        const Tick period = tc->getCpuPtr()->clockPeriod();
        Tick done = curTick() + l2Cycles * period;
        bool owner = false;
        if (shared.lookup(key,ppn)) {
            stlbHit++;
        } else if (auto it = pending.find(tag); it != pending.end()) {
            done = std::max(done,it->second);
            coalesced++;
        } else {
            auto unit = std::min_element(freeAt.begin(),freeAt.end());
            Tick start = std::max(*unit,done);
            queuedTicks += start - done;
            *unit = done = start + period * walkCycles;
            pending[tag]=done;
            owner=true;
            walks++;
        }
        // Capture the original request, context and translation. Even a squashed
        // operation must receive finish() so that its O3 LSQ request can retire.
        auto callback = [this,key,ppn,gen,tag,fetch,owner,translation,req,tc,mode]() {
            if (owner) pending.erase(tag);
            if (generation[key.first] == gen) {
                if (owner) shared.fill(key,ppn);
                (fetch? i:d).fill(key,ppn);
            } else {
                staleReturns++;
            }
            translation->finish(NoFault,req,tc,mode);
        };
        mmu.schedule(new EventFunctionWrapper(callback,"ARM.SE.TLB",true),done);
        return true;
    }
};
} // namespace gem5::ArmISA
#endif
