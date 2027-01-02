// SPDX-License-Identifier: BSD-3-Clause
// Branch-like recovery: retain all older ROB entries and speculate only
// register transfers. A real PC cannot be fetched until translation switches.
bool rmsHold(Addr pc)
{
    return tentative.fence && (pc<StreamPc || pc>=StreamPc+4*stream.size());
}
void rmsAbort()
{
    if (!tentative.fence) return;
    std::cout<<"RMS_ABORT "<<serial<<" "<<curTick()<<std::endl;
    reuseHint=false;
    ring=std::move(tentative.order);
    tentative=Reservation{};
    injecting=false;
    outstandingOps=0;
    stream.clear();
}
DynInstPtr rmsPartial(CPU *cpu,const DynInstPtr &head,const DynInstPtr &tail,Addr &redirect)
{
    if (!rmsMode || !executing || transferring || injecting || inGroupIrq ||
        head==tail || head->isSquashed() || !members.at(executing).progress)
        return nullptr;
    auto it=head->getInstListIt();
    DynInstPtr prev;
    Mask older;
    for (unsigned depth=0;depth<64;depth++,++it) {
        const auto &inst=*it;
        if (!inst->isInROB() || inst->isSquashed() ||
            inst->seqNum>tail->seqNum || inst->getFault()!=NoFault ||
            inst->isSerializing() || inst->isSquashAfter() ||
            inst->isNonSpeculative() || inst->isStore() ||
            inst->inHtmTransactionalState()) break;
        if (depth && inst->isLoad() && !inst->isExecuted() &&
            !inst->isMicroop() && !prev->isMicroop() &&
            misses.count(inst->physEffAddr>>6)) {
            tentative.order=ring;
            tentative.older=older;
            tentative.fence=prev->seqNum;
            redirect=cpu->fsVmt.exchange(inst);
            if (redirect) {
                std::cout<<"RMS_SPEC "<<serial<<" "<<depth<<" "<<curTick()<<std::endl;
                return prev;
            }
            ring=std::move(tentative.order);
            tentative=Reservation{};
        }
        if (inst==tail) break;
        markDirty(inst,older);
        prev=inst;
    }
    return nullptr;
}

void rmsResolve(CPU *cpu,uint64_t seq)
{
    if (!tentative.fence || seq!=tentative.fence) return;
    auto &t=tentative;
    const auto from=executing;
    auto &old=members.at(from);
    old.resume=t.pc;
    old.progress=false;
    if (!t.returned) {
        old.wait=t.seq;
        pending[t.seq]=from;
    }
    std::cout<<"RMS_PUBLISH "<<serial<<" "<<curTick()<<std::endl;
    std::cout<<"HW_MISS "<<from<<" "<<t.to<<" "<<t.seq<<" "<<t.start<<" "
             <<t.notify<<" "<<t.decision<<std::endl;
    if (t.returned)
        std::cout<<"HW_RETURN "<<from<<" "<<t.seq<<" "<<t.returned<<std::endl;
    std::cout<<"HW_SWAP "<<from<<" "<<t.to<<" "<<curTick()<<std::endl;
    auto &next=members.at(t.to);
    cpu->setMiscReg(ArmISA::MISCREG_TTBR0_EL1,next.root0,0);
    cpu->setMiscReg(ArmISA::MISCREG_TTBR1_EL1,next.root1,0);
    transferState(cpu,from,t.to);
    closeService();
    ledger.start(sliceOwner,t.to,curTick());
    executing=t.to;
    tentative=Reservation{};
}
