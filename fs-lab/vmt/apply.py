#!/usr/bin/env python3
"""Apply the FS single-slot VMT model to gem5 25.1.0.1 and/or Linux v6.12."""
import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Edits:
    def __init__(self):
        self.files = {}

    def replace(self, path, old, new):
        src = self.files[path] if path in self.files else path.read_text()
        if src.count(old) != 1:
            raise ValueError(f"{path}: expected one {old!r}, got {src.count(old)}")
        self.files[path] = src.replace(old, new)

    def before(self, path, old, text):
        self.replace(path, old, text + old)

    def after(self, path, old, text):
        self.replace(path, old, old + text)

    def save(self, dry_run):
        for path, text in self.files.items():
            print("FS VMT:", path)
            if not dry_run:
                path.write_text(text)


def slice_hooks(ed, root):
    o = root / "src/cpu/o3"
    ed.files[o / "ksim.inc"] = (HERE / "ksim.inc").read_text()
    ed.after(o / "commit.cc", "namespace o3\n{\n",
             "void groupInterrupt(CPU *);\nAddr sliceRedirect(CPU *, const DynInstPtr &,Addr);\n")
    ed.before(o / "commit.cc", "                if (drainPending) {\n", """
                if (FullSystem) {
                    if (auto target = sliceRedirect(cpu, head_inst,pc[tid]->instAddr())) {
                        pc[tid]->set(target);
                        squashAfter(tid, head_inst);
                        break;
                    }
                    rmsResolve(cpu,head_inst->seqNum);
                }
""")
    ed.after(root / "src/arch/arm/decoder.cc", "    ExtMachInst this_emi(emi);\n", """
    // Keep memory bytes unchanged. Speculatively fetched markers have no
    // external effects. START raises a precise userspace breakpoint and END
    // is an inert ORR observed only after architectural retirement.
    static const bool slices = std::getenv("VMT_FS_KSIM") != nullptr;
    if (slices && this_emi.aarch64 && !(pc.instAddr() >> 63)) {
        if (this_emi.instBits == 0xff410110)
            this_emi.instBits = 0xd4208220;
        else if (this_emi.instBits == 0xff400110)
            this_emi.instBits = 0xaa1ffbff;
    }
""")


def hardware_hooks(ed, root):
    o=root / "src/cpu/o3"
    ed.files[o / "group.inc"]=(HERE / "group.inc").read_text()
    ed.before(o / "commit.cc", "        cpu->processInterrupts(cpu->getInterrupts());\n",
              "        groupInterrupt(cpu);\n")
    ed.files[o / "fetch_history.hh"]=(HERE / "fetch_history.hh").read_text()
    tagged=root / "src/mem/cache/prefetch/tagged.cc"
    ed.before(tagged,'#include "mem/cache/prefetch/tagged.hh"', '#include <cstdlib>\n#include "cpu/o3/fetch_history.hh"\n')
    ed.after(tagged,'    Addr blkAddr = blockAddress(pfi.getAddr());\n',(HERE/"history.inc").read_text())
    ed.files[o / "transfer.hh"]=(HERE / "transfer.hh").read_text()
    ed.files[o / "benefit.hh"]=(HERE / "benefit.hh").read_text()
    arm=root / "src/arch/arm"
    # In gem5 25.1 both ARM drain() implementations are pure queue probes.
    ed.before(arm/"mmu.hh","    TranslationGenPtr\n    translateFunctional(Addr start, Addr size, ThreadContext *tc,\n",
              "    TableWalker *vmtWalker() const { return walker; }\n")
    ed.before(arm/"table_walker.hh","    TypeTLB modeToType(BaseMMU::Mode mode) const;\n",
              "    bool vmtBusy() { return drain()==DrainState::Draining; }\n")
    tlb=root / "src/arch/arm/tlb.cc"
    ed.files[arm/"set_index.hh"]=(HERE/"set_index.hh").read_text()
    ed.before(tlb,"namespace gem5\n{\n",'#include <cstdlib>\n#include "arch/arm/set_index.hh"\n')
    ed.after(tlb,"using namespace ArmISA;\n",(HERE/"set_index.inc").read_text())
    ed.before(tlb,"    for (auto candidate : indexingPolicy->getPossibleEntries(key)) {", """
    if (indexFold && name()=="system.o3.mmu.l2_shared") {
        auto probe=[&](unsigned salt) -> TlbEntry* {
            auto idx=indexOnly(key,salt);
            for (auto candidate : indexingPolicy->getPossibleEntries(idx)) {
                auto e=static_cast<TlbEntry*>(candidate);
                if (e->N==key.pageSize && e->match(key)) return prev=e;
            }
            return nullptr;
        };
        if (indexAsid && key.ignoreAsn) {
            for (unsigned i=0;i<256;++i)
                if (auto hit=probe(i)) return hit;
            return nullptr;
        }
        if (indexAsid && indexSalt(key.asn))
            if (auto hit=probe(indexSalt(key.asn))) return hit;
        return probe(0);
    }
""")
    ed.replace(tlb,"    TlbEntry *victim = table.findVictim(lookup_data);", """
    auto victimKey=lookup_data;
    if (indexFold && name()=="system.o3.mmu.l2_shared")
        victimKey=indexOnly(lookup_data,indexAsid && !entry.global ?
                            indexSalt(entry.asid) : 0);
    TlbEntry *victim = table.findVictim(victimKey);""")
    ed.after(tlb,"    table.setDebugFlag(::gem5::debug::TLB);\n", """
    if (indexOption && name()=="system.o3.mmu.l2_shared") {
        fatal_if(p.size!=1280 || p.assoc!=5,"unexpected TLB geometry");
        std::cout<<"CTX_INDEX "<<indexOption<<std::endl;
    }
""")
    ed.files[o / "switch_time.inc"]=(HERE/"switch_time.inc").read_text()
    ed.after(tlb, "namespace gem5\n{\n", "namespace o3 { unsigned vmtTlbOwner(); }\n")
    ed.before(tlb, '    DPRINTF(TLBVerbose, "Lookup %#x, asn %#x -> %s vmn 0x%x ss %s "', (HERE/"tlb_hint.inc").read_text())
    ed.files[o / "switch_policy.hh"]=(HERE / "switch_policy.hh").read_text()
    ed.files[o / "account.hh"]=(HERE / "account.hh").read_text()
    ed.files[o / "partial.inc"]=(HERE / "partial.inc").read_text()
    ed.files[o / "rms.inc"]=(HERE / "rms.inc").read_text()
    ed.after(o / "commit.cc", "namespace o3\n{\n", """bool rmsBusy();
void rmsAbort();
void rmsResolve(CPU*,uint64_t);
DynInstPtr rmsPartial(CPU*,const DynInstPtr&,const DynInstPtr&,Addr&);
""")
    ed.after(o / "commit.cc","            youngestSeqNum[tid] = squashed_inst;\n",
             "            rmsAbort();\n")
    ed.before(o / "commit.cc","        cpu->trap(inst_fault, tid,\n","        rmsAbort();\n")
    ed.after(o / "commit.cc","Commit::propagateInterrupt()\n{\n","    if (rmsBusy()) return;\n")
    ed.after(o / "lsq.cc", "namespace o3\n{\n", "bool rmsPhysical(const DynInstPtr &,Addr);\nvoid validateRms(const DynInstPtr &,Addr);\n")
    ed.before(o / "lsq.cc", "    _fault.push_back(fault);\n    numInTranslationFragments = 0;\n",
              "    if (fault==NoFault) validateRms(_inst,request->getPaddr());\n")
    ed.before(o / "lsq.cc", "    _fault[i] = fault;\n",
              "    if (fault==NoFault) validateRms(_inst,req->getPaddr());\n")
    ed.after(o / "lsq.cc", "    numInTranslationFragments++;\n", """
    if (rmsPhysical(_inst,req(i)->getVaddr())) {
        req(i)->setPaddr(req(i)->getVaddr());
        finish(NoFault,req(i),_inst->thread->getTC(),
               isLoad()?BaseMMU::Read:BaseMMU::Write);
        return;
    }
""")
    ed.after(o / "iew.cc","namespace o3\n{\n","void rmsIssue(const DynInstPtr &);\n")
    ed.after(o / "iew.cc","        DynInstPtr inst = instQueue.getInstToExecute();\n","        rmsIssue(inst);\n")
    ed.after(o / "fetch.cc","namespace o3\n{\n","StaticInstPtr rmsDecode(Addr);\nbool rmsHold(Addr);\n")
    ed.before(o / "fetch.cc","    // If returning from the delay of a cache miss, then update the status\n", """
    // Already decoded internal operations. Do not fetch synthetic addresses.
    if (rmsHold(this_pc.instAddr())) {
        cpu->activityThisCycle();
        return;
    }
    if (auto op=rmsDecode(this_pc.instAddr())) {
        fatal_if(decoupledFrontEnd,"RMS needs coupled front end");
        if (fetchStatus[tid]!=Running && fetchStatus[tid]!=IcacheAccessComplete) return;
        fetchStatus[tid]=Running;
        while (op && numInst<fetchWidth && fetchQueue[tid].size()<fetchQueueSize) {
            std::unique_ptr<PCStateBase> next(this_pc.clone());
            op->advancePC(*next);
            auto uop=buildInst(tid,op,nullptr,this_pc,*next,false);
            uop->setPredTaken(false);
            uop->setPredTarg(*next);
            uop->fetchTick=curTick();
            ++numInst;
            set(this_pc,*next);
            op=rmsDecode(this_pc.instAddr());
        }
        fetchOffset[tid]=0;
        cpu->activityThisCycle();
        return;
    }
""")
    cache=root / "src/mem/cache/base.cc"
    ed.after(cache, "namespace gem5\n{\n", "namespace o3 { void groupMiss(Addr, Tick); }\n")
    ed.after(cache, "        satisfied = access(pkt, blk, lat, writebacks);\n",
             """        if (!satisfied && pkt->isRead() && name()=="system.l2")
            o3::groupMiss(pkt->getAddr(),clockEdge(lookupLatency+Cycles(3)));
""")


def gem5(ed, root):
    slice_hooks(ed, root)
    hardware_hooks(ed, root)
    o = root / "src/cpu/o3"
    for name in ("fs_vmt_table.hh", "fs_vmt.hh", "fs_vmt.cc"):
        if (o / name).exists():
            raise FileExistsError(f"{o / name}: already patched? use a clean tree")
        ed.files[o / name] = (HERE / name).read_text()
    ed.after(o / "BaseO3CPU.py", '    activity = Param.Unsigned(0, "Initial count")\n',
             '''    fsVmtContexts = Param.Unsigned(0, "FS VMT resident capacity, including owner")
    fsVmtThreshold = Param.Unsigned(32, "Minimum accepted request age in cycles")
    fsVmtCooldown = Param.Unsigned(4096, "Minimum core cycles between VMT traps")
''')
    ed.after(o / "SConscript", "    Source('commit.cc')\n", "    Source('fs_vmt.cc')\n")
    ed.after(o / "cpu.hh", '#include "cpu/o3/dyn_inst_ptr.hh"\n',
             '#include "cpu/o3/fs_vmt.hh"\n')
    ed.after(o / "cpu.hh", "    BaseMMU *mmu;\n", "    FsVmt fsVmt;\n")
    ed.after(o / "cpu.cc", "      mmu(params.mmu),\n", "      fsVmt(this, params),\n")
    # Inject a precise exception only at a clean ROB-head boundary. No
    # instruction is marked executed and the original memory request is
    # allowed to complete normally, including after squash.
    ed.before(o / "commit.cc", """        if (commitStatus[tid] == ROBSquashing) {
            num_squashing_threads++;
""", """        if (cpu->fsVmt.tracking() && !drainPending && !drainImminent &&
            interrupt == NoFault && canHandleInterrupts &&
            (commitStatus[tid] == Running || commitStatus[tid] == Idle) &&
            !thread[tid]->trapPending && !thread[tid]->noSquashFromTC &&
            !cpu->isThreadExiting(tid) && !executingHtmTransaction(tid) &&
            !rob->isEmpty(tid) && !iewStage->hasStoresToWB(tid)) {
            const auto &vmt_head = rob->readHeadInst(tid);
            Addr redirect=0;
            if (auto dest = cpu->fsVmt.exchange(vmt_head)) {
                set(pc[tid], vmt_head->pcState());
                pc[tid]->set(dest);
                squashFromTC(tid);
            } else if (auto boundary=rmsPartial(cpu,vmt_head,rob->readTailInst(tid),redirect)) {
                // Use normal IEW/rename squash recovery, preserving the prefix.
                const auto keep=boundary->seqNum;
                youngestSeqNum[tid]=keep;
                rob->squash(keep,tid);
                changedROBNumEntries[tid]=true;
                auto &info=toIEW->commitInfo[tid];
                info.doneSeqNum=keep;
                info.squash=true;
                info.robSquashing=true;
                info.mispredictInst=nullptr;
                info.squashInst=boundary;
                set(info.pc,boundary->pcState());
                info.pc->set(redirect);
                commitStatus[tid]=ROBSquashing;
                cpu->activityThisCycle();
            } else if (auto vmt_fault = cpu->fsVmt.check(vmt_head)) {
                set(pc[tid], vmt_head->pcState());
                thread[tid]->noSquashFromTC = true;
                cpu->trap(vmt_fault, tid, nullStaticInstPtr);
                thread[tid]->noSquashFromTC = false;
                commitStatus[tid] = TrapPending;
                generateTrapEvent(tid, vmt_fault);
                cpu->activityThisCycle();
            }
        }

""")
    ed.after(o / "commit.cc", "            if (commit_success) {\n",
             "                if (FullSystem)\n                    cpu->fsVmt.retire(head_inst);\n")
    ed.after(o / "lsq_unit.cc", """    assert(request != nullptr);
    bool ret = true;
    /* Check that the request is still alive before any further action. */
""", """    if (cpu->fsVmt.enabled() && !request->isSplit())
        cpu->fsVmt.response(request->instruction(), request);
""")
    ed.before(o / "lsq_unit.cc", """    if (!lsq->cacheBlocked() &&
        lsq->cachePortAvailable(isLoad)) {
""", """    const bool fs_vmt_track = cpu->fsVmt.tracking() && isLoad &&
        !request->isSplit() && !data_pkt->req->isLLSC() &&
        !data_pkt->req->isUncacheable() &&
        !data_pkt->req->isStrictlyOrdered() && !data_pkt->req->isPrefetch();
""")
    ed.after(o / "lsq_unit.cc", """        lsq->cachePortBusy(isLoad);
        request->packetSent();
""", """        if (fs_vmt_track)
            cpu->fsVmt.sent(request->instruction(), request);
""")


def fair_hooks(ed, root):
    fair=root / "kernel/sched/fair.c"
    ed.before(fair,"static void update_curr(struct cfs_rq *cfs_rq)\n{\n",
              (HERE / "fair.inc").read_text()+"\n")
    ed.before(fair,"\tcurr->vruntime += calc_delta_fair(delta_exec, curr);\n",
              "\tu64 borrowed = fs_group_account(cfs_rq, curr, delta_exec);\n")
    ed.replace(fair, "calc_delta_fair(delta_exec, curr);",
               "calc_delta_fair(delta_exec - borrowed, curr);")
    ed.replace(fair, "\t\tupdate_curr_task(p, delta_exec);",
               "\t\tupdate_curr_task(p, delta_exec - borrowed);")


def linux(ed, root):
    fair_hooks(ed, root)
    core = root / "kernel/sched/core.c"
    sched = root / "include/linux/sched.h"
    entry = root / "arch/arm64/kernel/entry-common.c"
    ed.after(sched, "struct task_struct;\n", """
long fs_vmt_control(unsigned long enable);
void fs_vmt_request(unsigned int tid);
""")
    ed.after(sched, "\tint\t\t\t\ton_rq;\n", """\tbool                            fs_vmt_registered;
\tbool                            fs_vmt_pending;
\tbool                            fs_vmt_tick;
""")
    ed.after(core, "#include <linux/mmu_context.h>\n", "#include <linux/pid_namespace.h>\n")
    ed.before(core, "static inline void ttwu_do_wakeup(struct task_struct *p)\n",
              (HERE / "vmt_sched.inc").read_text() + "\n")
    ed.after(core, "\ttrace_sched_wakeup(p);\n", """\tif (p->fs_vmt_registered)
\t\tfs_vmt_emit(FSV_WAKE, p->pid, 0);
""")
    ed.after(core, """static void __sched_fork(unsigned long clone_flags, struct task_struct *p)
{
""", """\tp->fs_vmt_registered = false;
\tp->fs_vmt_pending = false;
\tp->fs_vmt_tick = false;
""")
    ed.after(core, "picked:\n\tclear_tsk_need_resched(prev);\n",
             "\tfs_vmt_pick(prev, next, block, preempt);\n")
    ed.replace(core, """\tupdate_hw_load_avg(rq_clock_task(rq), rq, hw_pressure);
\tcurr->sched_class->task_tick(rq, curr, 0);
""", """\tupdate_hw_load_avg(rq_clock_task(rq), rq, hw_pressure);
\t{
\t\tbool was_pending = test_tsk_need_resched(curr);

\t\tcurr->sched_class->task_tick(rq, curr, 0);
\t\tif (!was_pending && test_tsk_need_resched(curr) &&
\t\t    curr->sched_class == &fair_sched_class)
\t\t\tcurr->fs_vmt_tick = true;
\t}
""")
    ed.before(root / "kernel/sys.c", "\tcase PR_SET_NAME:\n", """\tcase 0x564d5401:
\t\tif (arg3 || arg4 || arg5)
\t\t\treturn -EINVAL;
\t\treturn fs_vmt_control(arg2);
""")
    ed.before(root / "kernel/exit.c", "\tsynchronize_group_exit(tsk, code);\n",
              "\tif (tsk->fs_vmt_registered)\n\t\tfs_vmt_control(0);\n")
    ed.after(root / "fs/exec.c", "\tbprm->point_of_no_return = true;\n",
             "\tif (me->fs_vmt_registered)\n\t\tfs_vmt_control(0);\n")
    ed.before(entry, "static void noinstr el0_svc(struct pt_regs *regs)\n", """/* Private exception, neither an EL0 syscall nor a signal. The ELR
 * already points to the interrupted load for an ordinary ERET replay. */
static void noinstr el0_fs_vmt(struct pt_regs *regs, unsigned long esr)
{
\tenter_from_user_mode(regs);
\tfs_vmt_request(esr & 0x3fffffUL);
\tlocal_daif_restore(DAIF_PROCCTX);
\texit_to_user_mode(regs);
}

""")
    ed.before(entry, "\t\tel0_svc(regs);\n", """\t\tif ((esr & 0x1c00000UL) == 0x1c00000UL) {
\t\t\tel0_fs_vmt(regs, esr);
\t\t\tbreak;
\t\t}
""")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--gem5", type=Path)
    p.add_argument("--linux", type=Path)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    if not args.gem5 and not args.linux:
        p.error("provide at least one source root")
    edits = Edits()
    if args.gem5:
        gem5(edits, args.gem5)
    if args.linux:
        linux(edits, args.linux)
    edits.save(args.dry_run)


if __name__ == "__main__":
    main()
