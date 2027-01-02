// SPDX-License-Identifier: BSD-3-Clause
// One in-order injection stream feeding an ordinary single-thread O3.
namespace {
constexpr Addr RmsBase=0x9ff00000, StreamPc=0x7fff00000000;
constexpr unsigned NReg=69, VecStart=37;
using Mask=std::bitset<NReg>;
const bool rmsMode=std::getenv("VMT_FS_RMS")!=nullptr;
ServiceLedger ledger;
uint32_t accountOwner=0;
void closeService()
{
    if (auto ticks=ledger.stop(curTick()))
        std::cout<<"RMS_SERVICE "<<sliceOwner<<" "<<executing<<" "<<ticks<<std::endl;
}
struct Frame {
    Addr base=0;
    Mask dirty, written;
    RegVal tls=0, fp=0;
    bool saved=false;
};
std::unordered_map<uint32_t,Frame> frames;
Mask initialDiff;
std::array<RegVal,37> reference{};
unsigned allocations=0;
std::array<std::array<uint8_t,4096>,32> oracle{};
void releaseRms(CPU *cpu,uint32_t id)
{
    auto i=frames.find(id);
    if (i==frames.end()) return;
    fatal_if(reserved(id) || executing==id || members.at(id).wait,
             "reclaim of live context %u",id);
    if (policy.current==id || policy.previous==id) policy.clear();
    auto slot=(i->second.base-RmsBase)/4096;
    oracle.at(slot).fill(0);
    cpu->system->physProxy.writeBlob(RmsBase+slot*4096,oracle[slot].data(),4096);
    copies.discard(i->second.base);
    frames.erase(i);
    members.erase(id);
    windows.erase(id);
    ring.erase(std::remove(ring.begin(),ring.end(),id),ring.end());
}
Tick lastRestore=0,firstIssue=0;
uint64_t serial=0;
RegId slotReg(int n)
{
    if (n<31) return ArmISA::int_reg::x(n);
    if (n==31) return ArmISA::int_reg::Sp0;
    if (n<VecStart) return ArmISA::ccRegClass[n-32];
    return ArmISA::vecRegClass[n-VecStart];
}
unsigned offsetOf(unsigned n)
{
    return n<VecStart ? n*8 : 304+(n-VecStart)*16;
}

void seedRms(CPU *cpu,uint32_t id,Addr frame)
{
    fatal_if(allocations>=32 || frames.count(id),"invalid RMS registration");
    std::array<RegVal,37> init{};
    TranslatingPortProxy proxy(cpu->tcBase(0));
    proxy.readBlob(frame,init.data(),34*8);
    auto &f=frames[id];
    f.tls=init[33];
    auto flags=init[32];
    init[32]=(flags>>30)&3;
    init[33]=(flags>>29)&1;
    init[34]=(flags>>28)&1;
    if (!allocations) reference=init;
    for (unsigned i=0;i<37;i++)
        if (init[i]!=reference[i]) initialDiff.set(i);
    // Separate 4 KiB frames. Color within the frame to spread hot lines.
    f.base=RmsBase+allocations*4096+(allocations*7%48)*64;
    ++allocations;
    std::array<uint8_t,816> image{};
    memcpy(image.data(),init.data(),sizeof(init));
    memcpy(oracle[allocations-1].data()+(f.base&4095),image.data(),image.size());
    cpu->system->physProxy.writeBlob(f.base,image.data(),image.size());
}

void markDirty(const DynInstPtr &inst,Mask &dirty)
{
    for (int d=0;d<inst->numDestRegs();d++) {
        const auto &r=inst->flattenedDestIdx(d);
        auto n=r.index();
        if (r.classValue()==IntRegClass) {
            // Arm maps X15..X30 onto nonconsecutive AArch32 banked
            // indices. The dirty mask and saved image use X numbers.
            for (unsigned x=0;x<31;x++)
                if (ArmISA::int_reg::Reg64Map[x].index()==n) {
                    dirty.set(x);
                    break;
                }
            if (n==ArmISA::int_reg::Sp0.index()) dirty.set(31);
        } else if (r.classValue()==CCRegClass && n<5) dirty.set(32+n);
        else if (r.classValue()==VecRegClass && n<32) dirty.set(VecStart+n);
    }
}

bool packOps=false, weaveOps=false;
unsigned logicalOps=0;
class RmsOp final : public StaticInst
{
    RegId src[2],dst[2];
  public:
    const Addr image;
    const unsigned index;
    const bool fast, paired;
    const Addr pa;
    const unsigned bytes;
    Addr next;
    const uint64_t batch;
    mutable std::array<uint8_t,16> observed{};
    void audit() const
    {
        auto *expected=oracle.at((pa-RmsBase)/4096).data()+(pa&4095);
        if (isStore()) {
            memcpy(expected,observed.data(),bytes);
            if (benefit.registers && index<31) {
                uint64_t v;
                memcpy(&v,observed.data(),8);
                copies.write(image,index,v);
            }
        }
        else fatal_if(memcmp(expected,observed.data(),bytes),
                      "RMS payload mismatch batch=%llu pa=%#x",batch,pa);
    }
    RmsOp(Addr base,unsigned n,bool load,Addr npc,bool cached,uint64_t value,bool pair)
      : StaticInst(cached?"rms_copy":load?"rms_ld":"rms_st",
                   cached?IntAluOp:load?MemReadOp:MemWriteOp),
        image(base),index(n),fast(cached),paired(pair),pa(base+offsetOf(n)),
        bytes(!pair && n<VecStart?8:16),next(npc),batch(serial)
    {
        setRegIdxArrays(reinterpret_cast<RegIdArrayPtr>(&RmsOp::src),
                        reinterpret_cast<RegIdArrayPtr>(&RmsOp::dst));
        _size=4;
        if (fast) {
            flags[IsInteger]=true;
            memcpy(observed.data(),&value,8);
        } else flags[load?IsLoad:IsStore]=true;
        for (unsigned k=0;k<(pair?2U:1U);++k) {
            auto reg=slotReg(n+k);
            if (load) {
                dst[k]=reg;
                ++_numDestRegs;
                ++_numTypedDestRegs[reg.classValue()];
            } else {
                src[k]=reg;
                ++_numSrcRegs;
            }
        }
    }
    std::string generateDisassembly(Addr,const loader::SymbolTable*) const override
    { return mnemonic; }
    void advancePC(PCStateBase &pc) const override { pc.set(next); }
    Fault execute(ExecContext *xc,trace::InstRecord*) const override
    {
        panic_if(!fast,"RMS requires timing O3");
        uint64_t value;
        memcpy(&value,observed.data(),8);
        xc->setRegOperand(this,0,value);
        if (batch==serial) lastRestore=curTick();
        return NoFault;
    }
    Fault initiateAcc(ExecContext *xc,trace::InstRecord*) const override
    {
        const std::vector<bool> mask(bytes,true);
        if (isLoad()) return xc->initiateMemRead(pa,bytes,0,mask);
        ArmISA::VecRegContainer data{};
        if (paired) {
            uint64_t words[2]={xc->getRegOperand(this,0),xc->getRegOperand(this,1)};
            memcpy(&data,words,16);
        } else if (bytes==8) {
            auto word=xc->getRegOperand(this,0);
            memcpy(&data,&word,8);
        } else xc->getRegOperand(this,0,&data);
        memcpy(observed.data(),&data,bytes);
        return xc->writeMem(reinterpret_cast<uint8_t*>(&data),bytes,pa,0,nullptr,mask);
    }
    Fault completeAcc(Packet *pkt,ExecContext *xc,trace::InstRecord*) const override
    {
        if (isLoad()) {
            memcpy(observed.data(),pkt->getConstPtr<uint8_t>(),bytes);
            if (paired) {
                uint64_t words[2];
                memcpy(words,observed.data(),16);
                xc->setRegOperand(this,0,words[0]);
                xc->setRegOperand(this,1,words[1]);
            } else if (bytes==8) xc->setRegOperand(this,0,pkt->getLE<uint64_t>());
            else {
                ArmISA::VecRegContainer value{};
                memcpy(&value,pkt->getConstPtr<uint8_t>(),16);
                xc->setRegOperand(this,0,&value);
            }
            if (batch==serial) lastRestore=curTick();
        }
        return NoFault;
    }
};
std::vector<StaticInstPtr> stream;
bool injecting=false;
unsigned outstandingOps=0;

// Only the speculative rename suffix and private LSQ operations change
// before the final older instruction commits. No tentative store can drain.
struct Reservation {
    uint64_t fence=0, seq=0;
    Addr pc=0;
    uint32_t to=0;
    Tick start=0,notify=0,decision=0,returned=0;
    Mask older;
    std::deque<uint32_t> order;
};
Reservation tentative;
void transferState(CPU *cpu,uint32_t from,uint32_t to)
{
    if (from) {
        auto &out=frames.at(from);
        if (!members.at(from).done) {
            out.written|=out.dirty;
            out.saved=true;
            out.fp=cpu->readMiscRegNoEffect(ArmISA::MISCREG_FPSCR,0);
        }
        out.dirty.reset();
    }
    auto &in=frames.at(to);
    in.dirty.reset();
    cpu->setMiscReg(ArmISA::MISCREG_TPIDR_EL0,in.tls,0);
    cpu->setMiscRegNoEffect(ArmISA::MISCREG_FPSCR,in.fp,0);
}


Addr emitRms(CPU *cpu,uint32_t from,uint32_t to,Addr resume,bool full)
{
    fatal_if(injecting || !stream.empty(),"nested RMS stream");
    auto &in=frames.at(to);
    Mask stores,loads;
    if (from) {
        auto &out=frames.at(from);
        auto touched=out.dirty|tentative.older;
        if (!members.at(from).done) stores=touched;
        loads=touched|out.written|in.written|initialDiff;
    }
    if (full) loads.set();
    loads.set(31);
    if (!tentative.fence) transferState(cpu,from,to);
    transferStart=curTick();
    copyHits=0;
    transferSource=from;
    ++serial;
    firstIssue=lastRestore=0;
    logicalOps=stores.count()+loads.count();
    const auto plan=planTransfer(stores,loads,packOps,weaveOps);
    const auto count=plan.size();
    for (const auto &[i,load,pair]:plan) {
        const Addr base=load?in.base:frames.at(from).base;
        Addr next=stream.size()+1==count?resume:StreamPc+4*(stream.size()+1);
        uint64_t word=0;
        bool hit=benefit.registers && load && i<31 && copies.read(base,i,word);
        copyHits+=hit;
        stream.push_back(new RmsOp(base,i,load,next,hit,word,pair));
    }
    outstandingOps=count;
    injecting=true;
    transferring=false;
    std::cout<<"RMS_BEGIN "<<serial<<" "<<from<<" "<<to<<" "<<stores.count()
             <<" "<<loads.count()<<" "<<curTick()<<std::endl;
    return StreamPc;
}
}
bool rmsBusy() { return injecting; }
StaticInstPtr rmsDecode(Addr addr)
{
    if (!injecting || addr<StreamPc || addr>=StreamPc+4*stream.size()) return nullptr;
    return stream[(addr-StreamPc)/4];
}
bool rmsPhysical(const DynInstPtr &inst,Addr pa)
{
    if (!rmsMode || pa<RmsBase || pa>=RmsBase+0x100000) return false;
    auto *op=dynamic_cast<const RmsOp*>(inst->staticInst.get());
    return op && op->pa==pa;
}
void validateRms(const DynInstPtr &inst,Addr pa)
{
    fatal_if(rmsMode && pa>=RmsBase && pa<RmsBase+0x100000 &&
             !rmsPhysical(inst,pa),"ordinary LSQ access to RMS pa=%#x",pa);
}
void rmsIssue(const DynInstPtr &inst)
{
    if (injecting && !tentative.fence && !firstIssue && !dynamic_cast<const RmsOp*>(inst->staticInst.get()) &&
        !inst->isSquashed()) firstIssue=curTick();
}
