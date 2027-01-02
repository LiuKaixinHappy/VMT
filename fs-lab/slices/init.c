/* One guest process per snapshot. Share the original FS controller primitives. */
#define main synthetic_main
#include "../workloads/agent.c"
#undef main
#include <ucontext.h>
typedef unsigned long U;
#include "group.h"
struct spec {
    U entry, budget, end, hits, resume, direct, mask, regs[34], nr;
};
static struct spec cfg;
static struct detail {
    U pid, start, first, voluntary, involuntary;
#ifdef TOOL_DIALOGUE
    U calls, payload;
#ifdef SANDBOX_TOOLS
    U tool, channel, source, bytes, hash;
#endif
#endif
} *details;
static int slot, phase;
static U stack_top, saved_tls;
static struct rusage before_run;
static unsigned char alt[65536] __attribute__((aligned(16)));

#ifdef TOOL_DIALOGUE
#include "dialogue.h"
#endif
extern void finished(void);
asm(".text\n.balign 4\nfinished:\n brk #0x412\n b finished\n");

static void arm_window(U first)
{
    register U a asm("x0")=0x4b53494d, b asm("x1")=first, c asm("x2")=cfg.budget,
               d asm("x3")=cfg.end, e asm("x4")=cfg.hits, f asm("x5")=(U)finished,
               g asm("x6")=slot, h asm("x7")=(U)save_group, i asm("x8")=(U)restore_group, j asm("x9")=(U)frame;
    asm volatile("dsb ish\n .inst 0xaa00bbff"::"r"(a),"r"(b),"r"(c),"r"(d),"r"(e),"r"(f),"r"(g),"r"(h),"r"(i),"r"(j):"memory");
}

static void trap(int sig, siginfo_t *si, void *ctx)
{
    // The snapshot may use its own TLS and stack. Always run on sigaltstack.
    asm volatile("msr tpidr_el0,%0"::"r"(saved_tls):"memory");
    mcontext_t *m=&((ucontext_t*)ctx)->uc_mcontext;
    struct detail *r=details+slot;
    if (sig==SIGUSR1 && !phase) {
        memset(m->regs,0,sizeof m->regs);
        m->sp=stack_top;
        m->pc=cfg.entry;
        m->pstate &= ~0xf0000000UL;
        phase=1;
        if (!cfg.direct) return;
    } else if (sig==SIGTRAP && phase==1 &&
               *(volatile unsigned *)m->pc==0xff410110) {
        r->start=m->pc;
        m->pc=cfg.resume ? cfg.resume : m->pc+4;
    } else if (sig==SIGTRAP && phase==2 && m->pc==(U)finished) {
#ifdef TOOL_DIALOGUE
        exchange(0);
#endif
        struct rusage end;
        CHECK(getrusage(RUSAGE_SELF,&end));
        r->voluntary=end.ru_nvcsw-before_run.ru_nvcsw;
        r->involuntary=end.ru_nivcsw-before_run.ru_nivcsw;
        increment(&ctl->completed);
        until(&ctl->finish,1);
#ifdef TOOL_DIALOGUE
        int status;
        REQUIRE(waitpid(helper,&status,0)==helper && WIFEXITED(status) && !WEXITSTATUS(status));
#endif
        _exit(0);
    } else {
        dprintf(2,"SLICE_FAULT worker=%d signal=%d pc=%llx address=%p\n",
                slot,sig,(unsigned long long)m->pc,si->si_addr);
        die("unexpected-trap");
    }
    for(int j=0;j<31;j++) if((cfg.mask>>j)&1) m->regs[j]=cfg.regs[j];
    if((cfg.mask>>31)&1) m->sp=cfg.regs[31];
    if((cfg.mask>>32)&1) m->pstate=(m->pstate&~0xf0000000UL)|cfg.regs[32];
    phase=2;
    r->first=m->pc;
    r->pid=getpid();
    CHECK(prctl(PR_AGENT_VMT,1UL,0UL,0UL,0UL));
    if (group) {
        memcpy(frame,m->regs,sizeof m->regs);
        frame[31]=m->sp;
        frame[32]=m->pstate & 0xf0000000UL;
        frame[33]=(cfg.mask>>33)&1 ? cfg.regs[33] : saved_tls;
        arm_window(m->pc);
        m->pc=(U)enter_group;
    }
    increment(&ctl->ready);
    until(&ctl->run,1);
    CHECK(getrusage(RUSAGE_SELF,&before_run));
    if (!group) arm_window(m->pc);
    if((cfg.mask>>33)&1)
        asm volatile("msr tpidr_el0,%0"::"r"(cfg.regs[33]):"memory");
}

static void launch(int id)
{
    is_child=1;
    slot=id;
#ifdef TOOL_DIALOGUE
    setup_dialogue();
#endif
    group=access("/group",F_OK)==0;
    char file[32];
    snprintf(file,sizeof file,"/job%d",id);
    int fd=open(file,O_RDONLY);
    CHECK(fd);
    REQUIRE(read(fd,&cfg,sizeof cfg)==sizeof cfg);
    U idx;
    REQUIRE(read(fd,&idx,sizeof idx)==sizeof idx);
    snprintf(file,sizeof file,"/elf%lu",idx);
    int elf=open(file,O_RDONLY);
    CHECK(elf);
    for(U j=0;j<cfg.nr;j++) {
        U a[5];
        REQUIRE(read(fd,a,sizeof a)==sizeof a);
        U va=a[0], base=va&~4095UL, len=va-base+a[1];
        void *p=mmap((void*)base,len,PROT_READ|PROT_WRITE,
                     MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED_NOREPLACE,-1,0);
        if (p==MAP_FAILED || p!=(void*)base) die("map-collision");
        REQUIRE(pread(elf,(void*)va,a[2],a[3])==(ssize_t)a[2]);
        CHECK(mprotect(p,len,a[4]));
    }
    close(fd);
    close(elf);
    void *stack=mmap(NULL,1<<20,3,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    if (stack==MAP_FAILED) die("stack");
    stack_top=(U)stack+(1<<20)-256;
    stack_t ss={.ss_sp=alt,.ss_size=sizeof alt};
    CHECK(sigaltstack(&ss,NULL));
    asm volatile("mrs %0,tpidr_el0":"=r"(saved_tls));
    struct sigaction sa={.sa_sigaction=trap,.sa_flags=SA_ONSTACK|SA_SIGINFO};
    int signals[]={SIGUSR1,SIGTRAP,SIGSEGV,SIGILL,SIGBUS,SIGABRT};
    for(unsigned j=0;j<sizeof signals/sizeof *signals;j++)
        CHECK(sigaction(signals[j],&sa,NULL));
    CHECK(raise(SIGUSR1));
    die("launch");
}

static void child_exit(int sig)
{
    if (!acquire(&ctl->finish)) {
        publish(&ctl->failed,1);
        publish(&ctl->ready,INT_MAX);
        publish(&ctl->completed,INT_MAX);
    }
}

int main(int argc,char **argv)
{
    char selected[32];
#ifdef SANDBOX_TOOLS
    if (argc==2 && !strcmp(argv[1],"--reference")) {
        workers=16;
        ctl=calloc(1,sizeof *ctl);
        details=calloc(workers,sizeof *details);
        is_child=1;
        for (slot=0;slot<workers;slot++) {
            channel=slot%3;
            run_tool();
            struct detail r=details[slot];
            printf("TOOL_RESULT %d %lu %lu %lu %lu %lu\n",slot,r.tool,r.channel,r.source,r.bytes,r.hash);
        }
        return 0;
    }
#endif
    options(argc,argv,selected);
#ifdef SANDBOX_TOOLS
    loopback();
#endif
    name="slice";
    setbuf(stdout,NULL);
    printf("SLICE_BOOT %d\n",workers);
    marker();
    ctl=mmap(NULL,sizeof *ctl,3,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    details=mmap(NULL,sizeof *details*workers,3,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    REQUIRE(ctl!=MAP_FAILED && details!=MAP_FAILED);
    signal(SIGCHLD,child_exit);
    for(int i=0;i<workers;i++) {
        pid_t pid=fork();
        CHECK(pid);
        if(!pid) launch(i);
        children[nchildren++]=pid;
    }
    until(&ctl->ready,workers);
    puts("SLICE_READY");
    U before=switches();
    marker();
    publish(&ctl->run,1);
    until(&ctl->completed,workers);
    marker();
    U after=switches();
    publish(&ctl->finish,1);
    for(int i=0;i<workers;i++) {
        int status;
        CHECK(waitpid(children[i],&status,0));
        children[i]=0;
        REQUIRE(WIFEXITED(status) && WEXITSTATUS(status)==0);
        struct detail r=details[i];
#ifdef TOOL_DIALOGUE
#ifdef SANDBOX_TOOLS
        printf("TOOL_RESULT %d %lu %lu %lu %lu %lu\n",i,r.tool,r.channel,r.source,r.bytes,r.hash);
#endif
        printf("TOOL_DONE %d %lu %lu\n",i,r.calls,r.payload);
#endif
        printf("SLICE_TASK %d %lu %lu %lu %lu %lu\n",i,r.pid,r.start,r.first,
               r.voluntary,r.involuntary);
    }
    printf("SLICE_DONE %lu\n",after-before);
    stop(0);
}
