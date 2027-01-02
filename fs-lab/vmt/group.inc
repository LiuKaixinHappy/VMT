// Trusted, bounded EL0 groups. One ARM O3 core and one Linux owner.
// The guest supplies the two instruction sequences and private backing pages.
namespace {
SwitchPolicy policy;
Benefit benefit;
RegisterCopies copies;
std::unordered_map<uint64_t,Benefit::Sample> samples;
Tick transferStart=0;
unsigned copyHits=0;
uint32_t transferSource=0;
bool reuseHint=false;
uint64_t lastHeld=0;
struct Member {
    Addr root0, root1, save, restore, resume;
    uint64_t wait = 0;
    bool done = false, progress = true;
};
std::unordered_map<uint32_t,Member> members;
std::deque<uint32_t> ring;
std::unordered_map<Addr,std::pair<Tick,Tick>> misses;
std::unordered_map<uint64_t,uint32_t> pending;
uint32_t executing=0, selected=0;
bool transferring=false, inGroupIrq=false;
// IRQ frames live on the Linux carrier stack. Remember which logical
// context and which transfer phase that stack will return to.
struct Suspended {
    uint32_t running, target;
    bool saving;
};
std::unordered_map<uint32_t,Suspended> parked;

bool reserved(uint32_t tag)
{
    for (const auto &[carrier,state]:parked)
        if (tag==carrier || tag==state.running || tag==state.target) return true;
    return false;
}

void groupDispatch(uint32_t next)
{
    policy.clear();
    if (inGroupIrq) {
        parked.emplace(sliceOwner,Suspended{executing,selected,transferring});
        std::cout<<"GROUP_PARK "<<sliceOwner<<" "<<executing<<" "<<next<<std::endl;
        executing=selected=0;
        transferring=inGroupIrq=false;
    }
    if (!next) return;
    auto found=parked.find(next);
    if (found==parked.end()) return;
    executing=found->second.running;
    selected=found->second.target;
    transferring=found->second.saving;
    inGroupIrq=true;
    parked.erase(found);
    std::cout<<"GROUP_RESUME "<<next<<" "<<executing<<std::endl;
}
const bool groupMode=std::getenv("VMT_FS_GROUP") != nullptr;
uint32_t logical() { return executing ? executing : sliceOwner; }

}
#include "cpu/o3/rms.inc"
namespace {
Addr changeRoot(CPU *cpu, uint32_t next)
{
    auto &m=members.at(next);
    std::cout<<"HW_SWAP "<<logical()<<" "<<next<<" "<<curTick()<<std::endl;
    if (rmsMode) {
        closeService();
        ledger.start(sliceOwner,next,curTick());
    }
    auto prior=executing;
    executing=next;
    selected=0;
    cpu->setMiscReg(ArmISA::MISCREG_TTBR0_EL1,m.root0,0);
    cpu->setMiscReg(ArmISA::MISCREG_TTBR1_EL1,m.root1,0);
    transferring=true;
    if (rmsMode) return emitRms(cpu,prior,next,m.resume,false);
    return m.restore;
}
}

unsigned vmtTlbOwner()
{
    return benefit.translation && !inGroupIrq && !transferring ? executing : 0;
}

// A Linux interrupt must see the carrier task's translation regime.
// Keep the logical thread and transfer phase frozen through a short IRQ.
// A context switch parks the binding until this carrier comes back.
void groupInterrupt(CPU *cpu)
{
    if (!executing || inGroupIrq) return;
    const auto &owner=members.at(sliceOwner);
    if (rmsMode) closeService();
    inGroupIrq=true;
    cpu->setMiscReg(ArmISA::MISCREG_TTBR0_EL1,owner.root0,0);
    cpu->setMiscReg(ArmISA::MISCREG_TTBR1_EL1,owner.root1,0);
    std::cout<<"HW_IRQ "<<sliceOwner<<" "<<executing<<" "<<curTick()<<std::endl;
}

void groupMiss(Addr pa, Tick when)
{
    if (groupMode && executing && !inGroupIrq)
        misses[pa>>6]={curTick(),when};
}

Addr groupCheck(CPU *cpu,const DynInstPtr &inst,FsVmtTable &table,
                 uint64_t age)
{
    if (injecting || inGroupIrq || !executing || transferring || !members.at(executing).progress)
        return 0;
    if (rmsMode && ledger.expired(curTick())) return 0;
    auto miss=misses.find(inst->physEffAddr>>6);
    if (miss==misses.end() || miss->second.first+age*cpu->clockPeriod()<curTick()
        || miss->second.second>curTick())
        return 0;
    if (policy.held(executing,uint64_t(cpu->curCycle()))) {
        if (lastHeld!=serial) {
            lastHeld=serial;
            std::cout<<"VMT_HELD "<<serial<<" "<<curTick()<<std::endl;
        }
        return 0;
    }
    // Do not nominate a different TTBR while ARM translation work is
    // queued. This is a scheduling veto, never a forced flush or a retry.
    static const bool guard=std::getenv("VMT_FS_WALK_GUARD")!=nullptr;
    if ((guard || packOps || weaveOps) &&
        static_cast<ArmISA::MMU*>(cpu->tcBase(0)->getMMUPtr())->vmtWalker()->vmtBusy())
        return 0;
    // A bypass leaves the round-robin cursor untouched. Apply every normal
    // eligibility check even to the last issuer. One regular pick per burst.
    auto preferred=policy.preferred(executing);
    for (size_t i=ring.size();preferred || i;) {
        auto id=preferred ? preferred : ring.front();
        bool hint=preferred!=0;
        if (hint) preferred=0;
        else {
            --i;
            ring.pop_front();
            ring.push_back(id);
        }
        auto *slot=table.find(id);
        if (!slot || reserved(id) || !slot->ready || id==executing || !members.count(id))
            continue;
        auto &peer=members.at(id);
        auto &old=members.at(executing);
        if (peer.wait || peer.done || peer.root0==old.root0)
            continue;
        if (benefit.predict) {
            auto found=samples.find(inst->seqNum);
            if (found==samples.end()) {
                const auto &out=frames.at(executing);
                const auto &in=frames.at(id);
                auto touched=out.dirty|tentative.older;
                auto restore=touched|out.written|in.written|initialDiff;
                restore.set(31);
                const auto ops=touched.count()+restore.count();
                const auto sample=benefit.decide(inst->pcState().instAddr(),age,ops,hint);
                found=samples.emplace(inst->seqNum,sample).first;
                std::cout<<"VMT_DECIDE "<<inst->seqNum<<" "<<sample.admit
                         <<" "<<sample.estimate<<" "<<sample.cost<<" "<<ops<<std::endl;
            }
            if (!found->second.admit) return 0;
        }
        if (rmsMode) reuseHint=hint;
        if (tentative.fence) {
            tentative.seq=inst->seqNum;
            tentative.pc=inst->pcState().instAddr();
            tentative.to=id;
            tentative.start=miss->second.first;
            tentative.notify=miss->second.second;
            tentative.decision=curTick();
            return emitRms(cpu,executing,id,peer.resume,false);
        }
        selected=id;
        old.resume=inst->pcState().instAddr();
        old.progress=false;
        old.wait=inst->seqNum;
        pending[old.wait]=executing;
        transferring=true;
        std::cout<<"HW_MISS "<<executing<<" "<<id<<" "<<old.wait<<" "
                 <<miss->second.first<<" "<<miss->second.second<<" "
                 <<curTick()<<std::endl;
        if (rmsMode) return changeRoot(cpu,id);
        return old.save;
    }
    return 0;
}
