// SPDX-License-Identifier: BSD-3-Clause
#include <cstdlib>
#include "cpu/o3/fetch_history.hh"
#include "cpu/o3/transfer.hh"
#include "cpu/o3/benefit.hh"
#include <string>
#include "cpu/o3/switch_policy.hh"
#include <deque>
#include <bitset>
#include "cpu/o3/account.hh"
#include "arch/arm/regs/cc.hh"
#include "arch/arm/regs/vec.hh"
#include "mem/translating_port_proxy.hh"
#include "mem/packet_access.hh"
#include "sim/system.hh"
#include <iostream>
#include "cpu/o3/fs_vmt.hh"

#include "arch/arm/faults.hh"
#include "arch/arm/mmu.hh"
#include "arch/arm/table_walker.hh"
#include "arch/arm/regs/int.hh"
#include "arch/arm/utility.hh"
#include "base/logging.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "cpu/thread_context.hh"
#include "params/BaseO3CPU.hh"
#include "sim/full_system.hh"

namespace gem5::o3
{
#include "cpu/o3/ksim.inc"
#include "cpu/o3/switch_time.inc"
namespace
{
// Model an architected, privileged-only VMT request. Reuse the SVC vector
// but allocate a syndrome outside the 16-bit SVC immediate space. A normal
// SVC cannot forge it. The precise return PC is the LOAD, not PC+4.
class FsVmtFault final : public ArmISA::SupervisorCall
{
  public:
    explicit FsVmtFault(uint32_t peer) :
        SupervisorCall(0x0, 0x1c00000U | peer) { bStep = false; }
    uint8_t armPcElrOffset() override { return 0; }
    uint32_t iss() const override { return issRaw; }
};
} // anonymous namespace

FsVmt::Stats::Stats(CPU *cpu) :
    statistics::Group(cpu, "fsVmt"),
    ADD_STAT(registrations, statistics::units::Count::get(), "EL1 registration events"),
    ADD_STAT(osSwitches, statistics::units::Count::get(), "All Linux prev != next decisions"),
    ADD_STAT(osBlocked, statistics::units::Count::get(), "Switches after a real task block"),
    ADD_STAT(osPreempted, statistics::units::Count::get(), "Switches with Linux preempt flag"),
    ADD_STAT(osTickSwitches, statistics::units::Count::get(), "Switches after a new fair task_tick reschedule"),
    ADD_STAT(requests, statistics::units::Count::get(), "Precise VMT traps raised"),
    ADD_STAT(accepted, statistics::units::Count::get(), "Linux admitted reschedule requests"),
    ADD_STAT(rejected, statistics::units::Count::get(), "Linux rejected stale or unsafe requests"),
    ADD_STAT(switches, statistics::units::Count::get(), "Admitted requests followed by prev != next"),
    ADD_STAT(retained, statistics::units::Count::get(), "Admitted requests retaining current"),
    ADD_STAT(evictions, statistics::units::Count::get(), "Full virtual table replacements"),
    ADD_STAT(residentSwitches, statistics::units::Count::get(), "Post-admission switches to a resident"),
    ADD_STAT(noPeer, statistics::units::Count::get(), "Distinct eligible loads lacking a resident peer"),
    ADD_STAT(responses, statistics::units::Count::get(), "Original triggering load responses"),
    ADD_STAT(nominatedSwitches, statistics::units::Count::get(), "Admitted switches to nominated TID"),
    ADD_STAT(ageCycles, statistics::units::Cycle::get(), "Cumulative request age at trap"),
    ADD_STAT(responseCycles, statistics::units::Cycle::get(), "Cumulative triggering load latency")
{}

static CPU *fetchCpu=nullptr;
uint64_t fetchContext()
{
    return fetchCpu ? fetchCpu->readMiscRegNoEffect(ArmISA::MISCREG_TTBR0_EL1,0) : 0;
}

FsVmt::FsVmt(CPU *c, const BaseO3CPUParams &p) :
    cpu(c), table(p.fsVmtContexts), threshold(p.fsVmtThreshold),
    cooldown(p.fsVmtCooldown), stats(c)
{
    if (std::getenv("VMT_FETCH_SLOTS")) fetchCpu=c;
    if (auto mode=std::getenv("VMT_FS_POLICY"); mode && enabled() && rmsMode) {
        const std::string name(mode);
        packOps=name=="pair" || name=="woven";
        weaveOps=name=="weave" || name=="woven";
        benefit.inactive=name=="inactive";
        benefit.bounded=name=="bounded";
        benefit.predict=benefit.bounded || name=="predict" || name=="combined";
        benefit.translation=name=="tlb" || name=="combined";
        benefit.registers=name=="regs" || name=="combined";
        const bool hybrid=packOps || weaveOps || benefit.inactive || name=="hybrid" || benefit.predict ||
                          benefit.translation || benefit.registers;
        policy.pace=(name=="pace" || hybrid);
        policy.reuse=(name=="reuse" || hybrid);
        fatal_if(name!="round" && !policy.pace && !policy.reuse,"invalid FS switch policy");
        std::cout<<"VMT_POLICY "<<name<<std::endl;
    }
    fatal_if(!FsVmtTable::valid(p.fsVmtContexts) ||
             (enabled() && (!FullSystem || p.numThreads != 1 || !threshold ||
                            !cooldown || p.checker)),
             "FS VMT requires AArch64 FS, numThreads=1, no checker, "
             "2/4/8/16 contexts and positive threshold/cooldown");
}

void
FsVmt::event(uint64_t val)
{
    if ((val >> 48) != 0xf50c)
        return;
    const uint32_t tag = val & 0x3fffff;
    const unsigned code = (val >> 32) & 0xff;
    const bool blocked = val & (1ULL << 40);
    const bool preempt = val & (1ULL << 41);
    const bool requested = val & (1ULL << 42);
    if (groupMode && code==4) groupDispatch(tag);
    if (sliceMode) {
        if (code == 1 || code == 4)
            sliceOwner = tag;
        if (code == 2 && sliceOwner == tag)
            sliceOwner = 0;
    }
    switch (code) {
      case 1: // register
        ++stats.registrations;
        if (table.select(tag, false))
            ++stats.evictions;
        break;
      case 2:
        if (rmsMode) releaseRms(cpu,tag);
        table.revoke(tag);
        break;
      case 3: table.wake(tag); break;
      case 4: // unconditionally observed real Linux context switch
        if (traceSwitch) {
            awaitUser=true;
            std::cout<<"CTX_SWITCH "<<curTick()<<std::endl;
        }
        ++stats.osSwitches;
        if (blocked)
            ++stats.osBlocked;
        if (preempt)
            ++stats.osPreempted;
        if (val & (1ULL << 43))
            ++stats.osTickSwitches;
        if (requested) {
            ++stats.switches;
            if (table.find(tag))
                ++stats.residentSwitches;
            if (tag && tag == nominated)
                ++stats.nominatedSwitches;
            nominated = 0;
        }
        if (table.select(tag, blocked))
            ++stats.evictions;
        break;
      case 8:
        if (rmsMode && sliceOwner) ledger.grant(sliceOwner,tag);
        break;
      case 5: ++stats.accepted; break;
      case 6: ++stats.rejected; nominated = 0; break;
      case 7: ++stats.retained; nominated = 0; break;
    }
}

void
FsVmt::retire(const DynInstPtr &inst)
{
    if (traceSwitch) timingCommit(inst);
    fatal_if(groupMode && executing && !inGroupIrq && (inst->pcState().instAddr() >> 63),
             "interrupted owner=%u executing=%u vector=%#x ELR=%#x ESR=%#x FAR=%#x",
             sliceOwner,executing,inst->pcState().instAddr(),
             cpu->readMiscRegNoEffect(ArmISA::MISCREG_ELR_EL1,0),
             cpu->readMiscRegNoEffect(ArmISA::MISCREG_ESR_EL1,0),
             cpu->readMiscRegNoEffect(ArmISA::MISCREG_FAR_EL1,0));
    const auto tid = inst->threadNumber;
    auto *tc = cpu->tcBase(tid);
    if (tracking() && inst->isLoad() && ArmISA::currEL(tc) == ArmISA::EL0)
        table.retireLoad();
    if (inst->isMicroop() || !(inst->pcState().instAddr() >> 63))
        return;
    // ORR XZR,XZR,X0,LSL #47. Observe after retirement so the payload is
    // architectural and no speculative instruction can alter the table.
    if (rmsMode && ArmISA::currEL(tc)==ArmISA::EL1) {
        const auto op=uint32_t(inst->staticInst->getEMI());
        if (op==0xaa1fa000) {
            auto token=cpu->getArchReg(ArmISA::int_reg::x(0),tid);
            if ((token>>48)==0x564e) {
                const uint32_t src=(token>>22)&0x3fffff;
                const uint32_t dst=token&0x3fffff;
                const bool resident=table.find(src) || table.find(dst);
                cpu->setArchReg(ArmISA::int_reg::x(0),resident,tid);
                std::cout<<"WAKE_LOOKUP "<<src<<" "<<dst<<" "<<resident<<std::endl;
            } else if ((token>>48)==0x564d) {
                accountOwner=uint32_t(token);
                auto value=ledger.read(accountOwner);
                cpu->setArchReg(ArmISA::int_reg::x(0),value,tid);
                if (value) std::cout<<"RMS_READ "<<accountOwner<<" "
                    <<(value>>32)<<" "<<uint32_t(value)<<std::endl;
            }
        } else if (op==0xaa00a3ff && accountOwner) {
            auto value=cpu->getArchReg(ArmISA::int_reg::x(0),tid);
            fatal_if(!ledger.ack(accountOwner,value>>32,uint32_t(value)),
                     "invalid fair scheduler debit");
            std::cout<<"RMS_ACK "<<accountOwner<<" "<<(value>>32)<<" "
                     <<uint32_t(value)<<std::endl;
            accountOwner=0;
        }
    }
    if (uint32_t(inst->staticInst->getEMI()) == 0xaa00bfff &&
        ArmISA::currEL(tc) == ArmISA::EL1 && ArmISA::inAArch64(tc))
        event(cpu->getArchReg(ArmISA::int_reg::x(0), tid));
}

void
FsVmt::sent(const DynInstPtr &inst, const void *req)
{
    if (!tracking() || !inst->isLoad() || inst->isSquashed() ||
        inst->isMicroop() || inst->isAtomic() || inst->isHtmCmd() ||
        inst->isInstPrefetch() || inst->isDataPrefetch() ||
        inst->strictlyOrdered() || inst->isNonSpeculative() ||
        ArmISA::currEL(cpu->tcBase(inst->threadNumber)) != ArmISA::EL0)
        return;
    loads[inst->seqNum] = {uint64_t(cpu->curCycle()), table.running(), req, false};
}

void
FsVmt::response(const DynInstPtr &inst, const void *req)
{
    if (tentative.fence && tentative.seq==inst->seqNum)
        tentative.returned=curTick();
    if (pending.count(inst->seqNum)) {
        auto id=pending.at(inst->seqNum);
        if (members.at(id).wait==inst->seqNum) members.at(id).wait=0;
        pending.erase(inst->seqNum);
        std::cout<<"HW_RETURN "<<id<<" "<<inst->seqNum<<" "<<curTick()<<std::endl;
    }
    const auto it = loads.find(inst->seqNum);
    if (it == loads.end() || it->second.sender != req)
        return;
    if (benefit.predict) {
        auto record=samples.find(inst->seqNum);
        if (record!=samples.end()) {
            auto sample=record->second;
            auto total=uint64_t(cpu->curCycle())-it->second.start;
            benefit.response(sample.index,std::min<uint64_t>(total,255));
            std::cout<<"VMT_FEEDBACK "<<inst->seqNum<<" "<<sample.admit<<" "
                     <<sample.estimate<<" "<<sample.cost<<" "
                     <<(total>sample.age?total-sample.age:0)<<std::endl;
            samples.erase(record);
        }
    }
    if (it->second.trapped) {
        ++stats.responses;
        stats.responseCycles += uint64_t(cpu->curCycle()) - it->second.start;
        table.complete(it->second.tag, inst->seqNum);
    }
    loads.erase(it);
}

Addr
FsVmt::exchange(const DynInstPtr &inst)
{
    if (benefit.inactive || !groupMode || !tracking() || !inst->isLoad() || inst->isExecuted() ||
        inst->readyToCommit() || inst->isSquashed() || inst->getFault()!=NoFault)
        return 0;
    auto it=loads.find(inst->seqNum);
    if (it==loads.end()) return 0;
    return groupCheck(cpu,inst,table,uint64_t(cpu->curCycle())-it->second.start);
}

Fault
FsVmt::check(const DynInstPtr &inst)
{
    const auto now = uint64_t(cpu->curCycle());
    if (groupMode || !tracking() || now < allowAfter || !inst->isLoad() ||
        inst->isExecuted() || inst->readyToCommit() || inst->isSquashed() ||
        inst->getFault() != NoFault || inst->inHtmTransactionalState())
        return NoFault;
    auto it = loads.find(inst->seqNum);
    if (it == loads.end() || it->second.trapped ||
        it->second.tag != table.running() || now - it->second.start < threshold)
        return NoFault;
    auto *tc = cpu->tcBase(inst->threadNumber);
    if (ArmISA::currEL(tc) != ArmISA::EL0 || !ArmISA::inAArch64(tc))
        return NoFault;
    auto *owner = table.find(table.running());
    if (!owner || !owner->progressed || owner->waiting)
        return NoFault;
    const uint32_t peer = table.candidate();
    if (!peer) {
        if (lastSkipped != inst->seqNum) {
            lastSkipped = inst->seqNum;
            ++stats.noPeer;
        }
        return NoFault;
    }
    table.request(inst->seqNum);
    nominated = peer;
    it->second.trapped = true;
    ++stats.requests;
    stats.ageCycles += now - it->second.start;
    allowAfter = now + cooldown;
    return std::make_shared<FsVmtFault>(peer);
}
} // namespace gem5::o3
