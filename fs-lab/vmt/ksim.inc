// Test instrumentation for a single O3 CPU. Never used for scheduling.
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

Addr
sliceRedirect(CPU *cpu, const DynInstPtr &inst)
{
    if (!sliceMode || !sliceOwner ||
        (inst->isMicroop() && !inst->isLastMicroop()))
        return 0;
    auto tid = inst->threadNumber;
    if (ArmISA::currEL(cpu->tcBase(tid)) != ArmISA::EL0)
        return 0;
    const Addr addr = inst->pcState().instAddr();
    // ERET can already report EL0 at retirement. Exclude its kernel PC.
    if (addr >> 63) return 0;
    const auto op = uint32_t(inst->staticInst->getEMI());
    auto reg = [&](int n) { return cpu->getArchReg(ArmISA::int_reg::x(n),tid); };
    if (op == 0xaa00bbff && reg(0)==0x4b53494d) {
        fatal_if(windows.count(sliceOwner), "duplicate ksim arm");
        windows.emplace(sliceOwner, Slice{reg(1),reg(2),reg(3),reg(4),reg(5),reg(6)});
        return 0;
    }
    auto i = windows.find(sliceOwner);
    if (i==windows.end())
        return 0;
    auto &s = i->second;
    if (!s.active && addr != s.begin)
        return 0;
    s.active = true;
    const bool marker = op == 0xaa1ffbff;
    if (!marker) {
        ++s.count;
        s.path = (s.path ^ addr) * 1099511628211ULL;
    }
    fatal_if(marker && (s.budget || s.end), "ksim premature END");
    if (!marker && !(s.budget && s.count==s.budget) &&
        !(s.end && s.end==addr && ++s.seen==s.hits))
        return 0;
    const Addr finish = s.finish;
    std::cout << "KSIM_RETIRE " << s.index << " " << sliceOwner << " "
              << s.begin << " " << addr << " " << s.count << " " << s.path
              << " " << s.seen << " " << marker << std::endl;
    windows.erase(i);
    return finish;
}
