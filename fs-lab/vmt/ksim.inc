// Test instrumentation for a single O3 CPU.
namespace {
struct Slice {
    uint64_t begin, budget, end, hits, finish, index;
    uint64_t count=0, seen=0, path=14695981039346656037ULL;
    bool active=false;
};
const bool sliceMode = std::getenv("VMT_FS_KSIM") != nullptr;
uint32_t sliceOwner=0;
std::unordered_map<uint32_t, Slice> windows;
}

#include "cpu/o3/group.inc"
#include "cpu/o3/partial.inc"

Addr
sliceRedirect(CPU *cpu, const DynInstPtr &inst,Addr successor)
{
    if (rmsMode && executing && !inGroupIrq) {
        auto addr=inst->pcState().instAddr();
        if (injecting && dynamic_cast<const RmsOp*>(inst->staticInst.get())) {
            static_cast<const RmsOp*>(inst->staticInst.get())->audit();
            if (!--outstandingOps) {
                std::cout<<"RMS_END "<<serial<<" "<<firstIssue<<" "
                         <<lastRestore<<" "<<curTick()<<std::endl;
                if ((packOps || weaveOps) && transferSource)
                    std::cout<<"VMT_TRANSFER "<<serial<<" "<<logicalOps<<" "
                             <<stream.size()<<std::endl;
                if (benefit.predict && transferSource)
                    benefit.finish((curTick()-transferStart)/cpu->clockPeriod());
                if (copyHits)
                    std::cout<<"VMT_COPIES "<<serial<<" "<<copyHits<<std::endl;
                if (policy.reuse || policy.pace) {
                    if (reuseHint) std::cout<<"VMT_REUSE "<<serial<<" "<<curTick()<<std::endl;
                    if (transferSource && !members.at(transferSource).done)
                        policy.complete(transferSource,executing,logicalOps,
                                        uint64_t(cpu->curCycle()),reuseHint);
                    else policy.clear();
                }
                reuseHint=false;
                injecting=false;
                stream.clear();
            }
            return 0;
        }
        if (!transferring && !(addr>>63)) markDirty(inst,frames.at(executing).dirty);
    }
    if (!sliceMode || !sliceOwner ||
        (inst->isMicroop() && !inst->isLastMicroop()))
        return 0;
    auto tid = inst->threadNumber;
    if (ArmISA::currEL(cpu->tcBase(tid)) != ArmISA::EL0)
        return 0;
    const Addr addr = inst->pcState().instAddr();
    // ERET can already report EL0 at retirement. Exclude its kernel PC.
    if (inGroupIrq && (addr >> 63) &&
        uint32_t(inst->staticInst->getEMI())==0xd69f03e0) {
        auto &m=members.at(executing);
        cpu->setMiscReg(ArmISA::MISCREG_TTBR0_EL1,m.root0,tid);
        cpu->setMiscReg(ArmISA::MISCREG_TTBR1_EL1,m.root1,tid);
        if (rmsMode) ledger.start(sliceOwner,executing,curTick());
        inGroupIrq=false;
        std::cout<<"HW_ERET "<<sliceOwner<<" "<<executing<<" "<<curTick()<<std::endl;
        // Redirect even if the return PC is unchanged. Discard fetched
        // instructions translated with the carrier's page tables.
        return cpu->readMiscRegNoEffect(ArmISA::MISCREG_ELR_EL1,tid);
    }
    fatal_if(inGroupIrq && !(addr >> 63),"unmatched group IRQ return");
    if (addr >> 63) return 0;
    const auto op = uint32_t(inst->staticInst->getEMI());
    auto reg = [&](int n) { return cpu->getArchReg(ArmISA::int_reg::x(n),tid); };
    if (op == 0xaa00bbff && reg(0)==0x4b53494d) {
        fatal_if(windows.count(sliceOwner), "duplicate ksim arm");
        windows.emplace(sliceOwner, Slice{reg(1),reg(2),reg(3),reg(4),reg(5),reg(6)});
        if (groupMode) {
            members.emplace(sliceOwner,Member{
                cpu->readMiscRegNoEffect(ArmISA::MISCREG_TTBR0_EL1,0),
                cpu->readMiscRegNoEffect(ArmISA::MISCREG_TTBR1_EL1,0),
                reg(7),reg(8),reg(1)});
            ring.push_back(sliceOwner);
            if (rmsMode) seedRms(cpu,sliceOwner,reg(9));
        }
        return 0;
    }
    if (groupMode && op==0xaa00b7ff) {
        fatal_if(executing || !members.count(sliceOwner),"bad group entry");
        if (reserved(sliceOwner)) {
            std::cout<<"GROUP_YIELD "<<sliceOwner<<" "<<curTick()<<std::endl;
            return 0;
        }
        auto &m=members.at(sliceOwner);
        if (m.done) return windows.at(sliceOwner).finish;
        executing=sliceOwner;
        if (rmsMode) ledger.start(sliceOwner,executing,curTick());
        if (rmsMode && frames.at(sliceOwner).saved)
            return emitRms(cpu,0,sliceOwner,m.resume,true);
        transferring=true;
        return m.restore;
    }
    if (groupMode && executing && transferring) {
        if (op==0xaa00b3ff && selected) return changeRoot(cpu,selected);
        if (op==0xaa00afff && !selected) {
            transferring=false;
            return members.at(executing).resume;
        }
        return 0;
    }
    // Linux may dispatch a task that already ran part of its ROI as a peer.
    // Its barrier and sigreturn instructions do not belong to that ROI.
    if (groupMode && !executing) return 0;
    auto i = windows.find(logical());
    if (i==windows.end())
        return 0;
    auto &s = i->second;
    if (!s.active && addr != s.begin)
        return 0;
    s.active = true;
    // Optional diagnostics for short, trusted correctness tests only.
    static const bool trace=std::getenv("VMT_RMS_DEBUG")!=nullptr;
    if (trace && s.count<256) {
        std::cout<<"RMSPC "<<logical()<<" "<<s.count<<" "<<std::hex
                 <<addr<<" "<<successor<<" "<<op;
        for (int j=0;j<31;j++) std::cout<<" "<<reg(j);
        std::cout<<" "<<cpu->getArchReg(ArmISA::int_reg::Sp0,tid)
                 <<std::dec<<std::endl;
    }
    if (groupMode && executing && inst->isLoad())
        members.at(executing).progress=true;
    const bool marker = op == 0xaa1ffbff;
    if (!marker) {
        ++s.count;
        s.path = (s.path ^ addr) * 1099511628211ULL;
    }
    fatal_if(marker && (s.budget || s.end), "ksim premature END");
    if (!marker && !(s.budget && s.count==s.budget) &&
        !(s.end && s.end==addr && ++s.seen==s.hits)) {
        if (rmsMode && executing!=sliceOwner && !injecting &&
            ledger.expired(curTick())) {
            members.at(executing).resume=successor;
            std::cout<<"RMS_BUDGET "<<executing<<" "<<sliceOwner<<std::endl;
            return changeRoot(cpu,sliceOwner);
        }
        return 0;
    }
    rmsAbort();
    const Addr finish = s.finish;
    std::cout << "KSIM_RETIRE " << s.index << " " << logical() << " "
              << s.begin << " " << addr << " " << s.count << " " << s.path
              << " " << s.seen << " " << marker << std::endl;
    if (groupMode && executing) {
        members.at(executing).done=true;
        if (executing!=sliceOwner) return changeRoot(cpu,sliceOwner);
        if (rmsMode) closeService();
        executing=0;
    }
    windows.erase(i);
    return finish;
}
