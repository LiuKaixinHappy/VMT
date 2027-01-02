// Trusted, bounded EL0 groups. One ARM O3 core and one Linux owner.
// The guest supplies the two instruction sequences and private backing pages.
namespace {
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
    if (inGroupIrq) {
        parked.emplace(sliceOwner,Suspended{executing,selected,transferring});
        std::cout<<"GROUP_PARK "<<sliceOwner<<" "<<executing<<" "<<next<<std::endl;
        executing=selected=0;
        transferring=inGroupIrq=false;
    }
    if (!next) return;
    auto found=parked.find(next);
    if (found==parked.end()) {
        fatal_if(reserved(next),"task %u still borrowed by suspended group",next);
        return;
    }
    executing=found->second.running;
    selected=found->second.target;
    transferring=found->second.saving;
    inGroupIrq=true;
    parked.erase(found);
    std::cout<<"GROUP_RESUME "<<next<<" "<<executing<<std::endl;
}
const bool groupMode=std::getenv("VMT_FS_GROUP") != nullptr;
uint32_t logical() { return executing ? executing : sliceOwner; }

Addr changeRoot(CPU *cpu, uint32_t next)
{
    auto &m=members.at(next);
    std::cout<<"HW_SWAP "<<logical()<<" "<<next<<" "<<curTick()<<std::endl;
    executing=next;
    selected=0;
    cpu->setMiscReg(ArmISA::MISCREG_TTBR0_EL1,m.root0,0);
    cpu->setMiscReg(ArmISA::MISCREG_TTBR1_EL1,m.root1,0);
    transferring=true;
    return m.restore;
}
}

// A Linux interrupt must see the carrier task's translation regime.
// Keep the logical thread and transfer phase frozen through a short IRQ.
// A context switch parks the binding until this carrier comes back.
void groupInterrupt(CPU *cpu)
{
    if (!executing || inGroupIrq) return;
    const auto &owner=members.at(sliceOwner);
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
    if (inGroupIrq || !executing || transferring || !members.at(executing).progress)
        return 0;
    auto miss=misses.find(inst->physEffAddr>>6);
    if (miss==misses.end() || miss->second.first+age*cpu->clockPeriod()<curTick()
        || miss->second.second>curTick())
        return 0;
    for (size_t i=ring.size();i;--i) {
        auto id=ring.front();
        ring.pop_front();
        ring.push_back(id);
        auto *slot=table.find(id);
        if (!slot || reserved(id) || !slot->ready || id==executing || !members.count(id))
            continue;
        auto &peer=members.at(id);
        auto &old=members.at(executing);
        if (peer.wait || peer.done || peer.root0==old.root0)
            continue;
        selected=id;
        old.resume=inst->pcState().instAddr();
        old.progress=false;
        old.wait=inst->seqNum;
        pending[old.wait]=executing;
        transferring=true;
        std::cout<<"HW_MISS "<<executing<<" "<<id<<" "<<old.wait<<" "
                 <<miss->second.first<<" "<<miss->second.second<<" "
                 <<curTick()<<std::endl;
        return old.save;
    }
    return 0;
}
