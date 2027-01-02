// SPDX-License-Identifier: BSD-3-Clause
// Observational only. Linux can switch again before returning to EL0.
namespace {
const bool traceSwitch=std::getenv("VMT_TLB_INDEX") && std::getenv("VMT_SAVE_PC");
bool awaitUser=false;
void timingCommit(const DynInstPtr &inst)
{
    static const Addr savePc=std::strtoull(std::getenv("VMT_SAVE_PC"),nullptr,0);
    const Addr pc=inst->pcState().instAddr();
    if (pc==savePc && (!inst->isMicroop() || inst->isFirstMicroop()))
        std::cout<<"CTX_SAVE "<<curTick()<<std::endl;
    if (pc==savePc+14*4 && (!inst->isMicroop() || inst->isLastMicroop()))
        std::cout<<"CTX_LOADED "<<curTick()<<std::endl;
    if (awaitUser && !(pc>>63) && !dynamic_cast<const RmsOp*>(inst->staticInst.get())) {
        awaitUser=false;
        std::cout<<"CTX_USER "<<curTick()<<std::endl;
    }
}
}
