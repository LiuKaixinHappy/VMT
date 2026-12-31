/* Linux/arm64 FS benchmark and initramfs PID 1.
 * The controller is deliberately outside the registered worker set. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum { MAX_WORKERS = 32, PR_AGENT_VMT = 0x564d5401, BLOCK = 4096,
       FUTEX_WAIT_SHARED = 0, FUTEX_WAKE_SHARED = 1, CHAIN_N = 1024 };
enum scenario { RPC, PIPE, FILE_IO, FUTEX, CPU, CHASE, MIXED, TOOL, SMOKE, NAMES };
static const char *const names[NAMES] = {
    "rpc", "pipe", "file", "futex", "cpu", "chase", "mixed", "tool", "smoke"
};
struct sample {
    uint64_t sum, units, voluntary, involuntary;
    int registered;
} __attribute__((aligned(64)));
struct control {
    int ready, run, completed, finish, failed;
    int turn __attribute__((aligned(64)));
    struct sample workers[MAX_WORKERS];
};
static struct control *ctl;
static int workers, scale, guest, require_vmt, is_child;
static enum scenario mode;
static int in_fd[MAX_WORKERS], out_fd[MAX_WORKERS];
static pid_t children[MAX_WORKERS];
static int nchildren;
static const char *name = "setup";

static void marker(void)
{
    if (!guest) return;
#ifdef __aarch64__
    __asm__ volatile("mov x0, xzr\n\t.inst 0xff210110" ::: "x0", "memory");
#else
    _exit(125);
#endif
}

static _Noreturn void stop(int status)
{
    fflush(NULL);
    if (!guest) _exit(status);
    marker();
    /* PID 1 must not return if the simulator resumes after the final exit. */
    for (;;) sleep(3600);
}

static void wake(int *ptr, int count)
{
    syscall(SYS_futex, ptr, FUTEX_WAKE_SHARED, count, NULL, NULL, 0L);
}

static _Noreturn void die(const char *where)
{
    int err = errno;
    if (is_child) {
        __atomic_store_n(&ctl->failed, 1, __ATOMIC_RELEASE);
        dprintf(2, "AGENT_CHILD_ERROR name=%s pid=%d op=%s errno=%d\n",
                name, getpid(), where, err);
        __atomic_store_n(&ctl->ready, INT_MAX/2, __ATOMIC_RELEASE);
        __atomic_store_n(&ctl->completed, INT_MAX/2, __ATOMIC_RELEASE);
        wake(&ctl->ready, INT_MAX);
        wake(&ctl->completed, INT_MAX);
        _exit(2);
    }
    for (int i=0; i<nchildren; i++)
        if (children[i] > 0) kill(children[i], SIGKILL);
    while (waitpid(-1, NULL, 0) >= 0 || errno == EINTR) {}
    printf("AGENT_ERROR name=%s op=%s errno=%d\n", name, where, err);
    stop(2);
}
#define CHECK(x) do { if ((x) < 0) die(#x); } while (0)
#define REQUIRE(x) do { if (!(x)) { errno=EINVAL; die(#x); } } while (0)
static int acquire(int *p) { return __atomic_load_n(p, __ATOMIC_ACQUIRE); }
static void publish(int *p, int value)
{
    __atomic_store_n(p, value, __ATOMIC_RELEASE);
    wake(p, INT_MAX);
}
static void increment(int *p)
{
    if (__atomic_add_fetch(p, 1, __ATOMIC_ACQ_REL) == workers) wake(p, 1);
}
static void until(int *p, int desired)
{
    for (;;) {
        int v = acquire(p);
        if (acquire(&ctl->failed)) die("worker-failed");
        if (v == desired) return;
        if (syscall(SYS_futex, p, FUTEX_WAIT_SHARED, v, NULL, NULL, 0L) < 0
                && errno != EAGAIN && errno != EINTR) die("futex-wait");
    }
}

static uint64_t now_ns(void)
{
    struct timespec ts;
    CHECK(clock_gettime(CLOCK_MONOTONIC, &ts));
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}
static uint64_t switches(void)
{
    FILE *f = fopen("/proc/stat", "r");
    if (!f) die("open-/proc/stat");
    char line[256];
    while (fgets(line, sizeof line, f)) {
        if (!strncmp(line, "ctxt ", 5)) {
            uint64_t n = strtoull(line+5, NULL, 10);
            fclose(f);
            return n;
        }
    }
    die("missing-ctxt");
}

static void mount_fs(const char *path, const char *type)
{
    if (mkdir(path, 0755) < 0 && errno != EEXIST) die(path);
    if (mount(type, path, type, MS_NOSUID|MS_NODEV, NULL) < 0 && errno != EBUSY)
        die(path);
}
static void loopback(void)
{
    struct ifreq req = { .ifr_name = "lo" };
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    CHECK(s);
    CHECK(ioctl(s, SIOCGIFFLAGS, &req));
    if (!(req.ifr_flags & IFF_UP)) {
        req.ifr_flags |= IFF_UP;
        CHECK(ioctl(s, SIOCSIFFLAGS, &req));
    }
    close(s);
}
static int number(const char *s, int limit)
{
    char *end;
    long n = strtol(s, &end, 10);
    REQUIRE(end != s && !*end && n >= 1 && n <= limit);
    return n;
}
static void options(int argc, char **argv, char *selected)
{
    strcpy(selected, "all");
    scale = 1;
    if (argc >= 2 && !strcmp(argv[1], "--native")) {
        REQUIRE(argc <= 5);
        if (argc > 2) {
            REQUIRE(strlen(argv[2]) < 32);
            strcpy(selected, argv[2]);
        }
        if (argc > 3) workers = number(argv[3], MAX_WORKERS);
        if (argc > 4) scale = number(argv[4], 128);
        /* One logical CPU even when the native smoke host is multicore. */
        cpu_set_t set;
        CPU_ZERO(&set);
        CHECK(sched_getaffinity(0, sizeof set, &set));
        int cpu=0;
        while (cpu < CPU_SETSIZE && !CPU_ISSET(cpu, &set)) cpu++;
        REQUIRE(cpu < CPU_SETSIZE);
        CPU_ZERO(&set);
        CPU_SET(cpu, &set);
        CHECK(sched_setaffinity(0, sizeof set, &set));
    } else {
        REQUIRE(getpid()==1);
        guest = 1;
        mount_fs("/proc", "proc");
        mount_fs("/sys", "sysfs");
        mount_fs("/tmp", "tmpfs");
        FILE *f = fopen("/proc/cmdline", "r");
        if (!f) die("cmdline");
        char cmdline[4096];
        REQUIRE(fgets(cmdline, sizeof cmdline, f));
        fclose(f);
        for (char *arg=strtok(cmdline, " \t\n"); arg; arg=strtok(NULL, " \t\n")) {
            if (!strncmp(arg, "agent_mode=", 11)) {
                REQUIRE(strlen(arg+11) < 32);
                strcpy(selected, arg+11);
            } else if (!strncmp(arg,"agent_workers=",14)) {
                workers = number(arg+14, MAX_WORKERS);
            } else if (!strncmp(arg,"agent_scale=",12)) {
                scale = number(arg+12, 128);
            } else if (!strcmp(arg,"agent_require_vmt=1")) {
                require_vmt = 1;
            }
        }
        /* The default no-NIC loopback interface is created by CONFIG_INET. */
        if (!strcmp(selected,"all") || !strcmp(selected,"rpc") || !strcmp(selected,"mixed"))
            loopback();
    }
    if (!workers) workers = strcmp(selected,"smoke") ? 16 : 2;
    REQUIRE(workers>=2 && !(workers%2));
    int policy = (int)syscall(SYS_sched_getscheduler,0); CHECK(policy); REQUIRE(policy==SCHED_OTHER);
    signal(SIGPIPE, SIG_IGN);
}

/* Each pair has one full-duplex, connected loopback TCP stream. */
static void tcp_pair(int i)
{
    int server = socket(AF_INET, SOCK_STREAM, 0);
    CHECK(server);
    struct sockaddr_in addr = { .sin_family=AF_INET, .sin_addr.s_addr=htonl(INADDR_LOOPBACK) };
    socklen_t len = sizeof addr;
    CHECK(bind(server, (struct sockaddr*)&addr, len));
    CHECK(listen(server, 1));
    CHECK(getsockname(server, (struct sockaddr*)&addr, &len));
    int client = socket(AF_INET, SOCK_STREAM, 0);
    CHECK(client);
    CHECK(connect(client, (struct sockaddr*)&addr, len));
    int peer = accept(server, NULL, NULL);
    CHECK(peer);
    const int on = 1;
    CHECK(setsockopt(client, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on));
    CHECK(setsockopt(peer, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on));
    close(server);
    in_fd[i] = out_fd[i] = client;
    in_fd[i+1] = out_fd[i+1] = peer;
}
static void pipe_pair(int i)
{
    int request[2], response[2];
    CHECK(pipe(request)); CHECK(pipe(response));
    in_fd[i] = response[0]; out_fd[i] = request[1];
    in_fd[i+1] = request[0]; out_fd[i+1] = response[1];
}
static void close_unused(int keep)
{
    for (int i=0;i<workers;i++) if (i != keep) {
        if (in_fd[i]>=0) close(in_fd[i]);
        if (out_fd[i]>=0 && out_fd[i]!=in_fd[i]) close(out_fd[i]);
    }
}
static void transfer(int fd, void *buf, size_t bytes, int sending)
{
    char *p = buf;
    while (bytes) {
        ssize_t n = sending ? write(fd,p,bytes) : read(fd,p,bytes);
        if (n < 0 && errno==EINTR) continue;
        if (n<=0) die(sending ? "write" : "read");
        p += n;
        bytes -= n;
    }
}

/* Fixed-width records carry one short source file and a request tag. */
struct request { uint32_t tag; char source[BLOCK-4]; };
_Static_assert(sizeof(struct request)==BLOCK, "record width");
static const char fragment[] =
    "func Handle(in Request) error {\n"
    "  if in.Epoch == 0 { return ErrExpired }\n"
    "  return ApplyPatch(in.Path, in.Data)\n"
    "}\n";
static void generate(struct request *q)
{
    size_t n = sizeof(fragment)-1;
    memset(q, 0, sizeof *q);
    for (size_t j=0; j+n<=sizeof q->source; j+=n) memcpy(q->source+j, fragment, n);
}
static uint64_t fold(uint64_t acc, uint64_t data)
{
    return (acc ^ data) * UINT64_C(1099511628211);
}
static uint64_t search(const struct request *q)
{
    uint64_t sum = q->tag;
    for (size_t j=0; j+10<=sizeof q->source; j++) {
        if (q->source[j]=='A' && !memcmp(q->source+j, "ApplyPatch", 10))
            sum = fold(sum,j);
    }
    return sum;
}
static int tmpfile_fd(int id)
{
    char path[64];
    snprintf(path,sizeof path,"/tmp/agent-%d-%d.go",getpid(),id);
    int fd=open(path,O_CREAT|O_EXCL|O_RDWR|O_CLOEXEC,0600);
    CHECK(fd);
    CHECK(unlink(path));
    return fd;
}
static void file_roundtrip(int fd, struct request *q)
{
    /* This exercises the VFS and page cache, not a physical disk. */
    if (pwrite(fd,q,sizeof *q,0)!=(ssize_t)sizeof *q) die("pwrite");
    CHECK(fdatasync(fd));
    struct request other;
    if (pread(fd,&other,sizeof other,0)!=(ssize_t)sizeof other) die("pread");
    REQUIRE(!memcmp(q,&other,sizeof other));
    *q=other;
}
static void delay_reply(void)
{
    struct timespec rem = {.tv_nsec=100000};
    while (nanosleep(&rem,&rem)<0) if (errno!=EINTR) die("nanosleep");
}
/* One normal fork/exec and one verified source query per registered worker. */
static unsigned run_grep(void)
{
    int channel[2];
    CHECK(pipe(channel));
    pid_t pid=fork();
    CHECK(pid);
    if (!pid) {
        close(channel[0]);
        if (dup2(channel[1], STDOUT_FILENO)<0) _exit(126);
        if (channel[1]!=STDOUT_FILENO) close(channel[1]);
        char *const args[]={"/bin/busybox", "grep", "-c", "^#include ",
                            "/repo/agent.c", NULL};
        char *const env[]={"LC_ALL=C", NULL};
        execve(args[0], args, env);
        _exit(127);
    }
    close(channel[1]);
    char buf[32];
    size_t used=0;
    while (used<sizeof buf) {
        ssize_t count=read(channel[0],buf+used,sizeof buf-used);
        if (count<0 && errno==EINTR) continue;
        CHECK(count);
        if (!count) break;
        used+=(size_t)count;
    }
    close(channel[0]);
    int status=0;
    pid_t done;
    do { done=waitpid(pid,&status,0); } while (done<0 && errno==EINTR);
    CHECK(done);
    REQUIRE(done==pid && WIFEXITED(status) && WEXITSTATUS(status)==0);
    REQUIRE(used==3 && !memcmp(buf,"25\n",3));
    return 25;
}
static void work(int id, struct request *q, int fd, volatile uint32_t *chain)
{
    uint64_t sum=UINT64_C(14695981039346656037) ^ id;
    uint32_t units;
    if (mode==TOOL) {
        units=1;
        sum=fold(sum,run_grep());
    } else if (mode==FUTEX || mode==SMOKE) {
        units=(mode==SMOKE ? 1 : 4)*scale;
        for (uint32_t j=0;j<units;j++) {
            until(&ctl->turn,id);
            sum=fold(sum,(uint64_t)j*workers+id);
            publish(&ctl->turn,(id+1)%workers);
        }
    } else if (mode==CPU) {
        /* CPU-bound per-byte token hash with a loop-carried dependency. */
        units=262144u*scale;
        for (uint32_t j=0;j<units;j++)
            sum=fold(sum,(unsigned char)q->source[j&2047u]+j);
    } else if (mode==CHASE) {
        units=2048u*scale;
        uint32_t at=(uint32_t)id;
        for (uint32_t j=0;j<units;j++) {
            at=chain[16*at];
            sum=fold(sum,at);
        }
    } else if (mode==FILE_IO) {
        units=4u*scale;
        for (uint32_t j=0;j<units;j++) {
            q->tag=(uint32_t)id*65536u+j;
            file_roundtrip(fd,q);
            sum=fold(sum,search(q));
        }
    } else {
        units=3u*scale;
        for (uint32_t j=0;j<units;j++) {
            uint32_t tag=(uint32_t)(id/2)*65536u+j;
            uint64_t answer;
            if (!(id&1)) {
                q->tag=tag;
                if (mode==MIXED) file_roundtrip(fd,q);
                transfer(out_fd[id],q,sizeof *q,1);
                transfer(in_fd[id],&answer,sizeof answer,0);
                REQUIRE(answer==search(q));
            } else {
                transfer(in_fd[id],q,sizeof *q,0);
                REQUIRE(q->tag==tag);
                answer=search(q);
                if (mode!=PIPE) delay_reply();
                transfer(out_fd[id],&answer,sizeof answer,1);
            }
            sum=fold(sum,answer);
        }
        if (id&1) units=0; /* Count completed requests once at the client. */
    }
    ctl->workers[id].sum=sum;
    ctl->workers[id].units=units;
}
static _Noreturn void worker(int id)
{
    is_child=1;
    close_unused(id);
    struct request q;
    generate(&q);
    int fd=-1;
    if (mode==FILE_IO || (mode==MIXED && !(id&1))) fd=tmpfile_fd(id);
    volatile uint32_t *chain=NULL;
    if (mode==CHASE) {
        chain=mmap(NULL,CHAIN_N*64,PROT_READ|PROT_WRITE,MAP_ANONYMOUS|MAP_PRIVATE,-1,0);
        if (chain==MAP_FAILED) die("chain-mmap");
        /* A conjugated full-period power-of-two LCG visits all cache lines. */
        uint32_t mask=(id*37u+173u)&(CHAIN_N-1);
        for (uint32_t j=0;j<CHAIN_N;j++)
            chain[16*(j^mask)]=((5*j+1)&(CHAIN_N-1))^mask;
    }
    struct sample *sample=&ctl->workers[id];
    struct rusage begin, end;
    CHECK(getrusage(RUSAGE_SELF,&begin));
    CHECK(getrusage(RUSAGE_SELF,&end));
    if (!prctl(PR_AGENT_VMT,1UL,0UL,0UL,0UL)) sample->registered=1;
    else if (require_vmt || (errno!=EINVAL && (guest || errno!=EPERM)))
        die("prctl-register");
    increment(&ctl->ready);
    until(&ctl->run,1);
    CHECK(getrusage(RUSAGE_SELF,&begin));
    work(id,&q,fd,chain);
    CHECK(getrusage(RUSAGE_SELF,&end));
    sample->voluntary=(uint64_t)(end.ru_nvcsw-begin.ru_nvcsw);
    sample->involuntary=(uint64_t)(end.ru_nivcsw-begin.ru_nivcsw);
    increment(&ctl->completed);
    until(&ctl->finish,1);
    if (sample->registered) CHECK(prctl(PR_AGENT_VMT,0UL,0UL,0UL,0UL));
    _exit(0);
}

static void print_result(uint64_t elapsed, uint64_t ctxt)
{
    uint64_t sum=UINT64_C(14695981039346656037), units=0, nv=0, ni=0;
    int reg=0;
    for (int i=0;i<workers;i++) {
        struct sample *s=&ctl->workers[i];
        sum=fold(sum,s->sum);
        units+=s->units;
        nv+=s->voluntary;
        ni+=s->involuntary;
        reg+=s->registered;
    }
    REQUIRE(reg==0 || reg==workers);
    if (!reg) printf("AGENT_VMT_UNAVAILABLE name=%s registered=0\n", name);
    printf("AGENT_RESULT {\"name\":\"%s\",\"workers\":%d,\"scale\":%d,"
           "\"units\":%"PRIu64",\"checksum\":\"%016"PRIx64"\","
           "\"elapsed_ns\":%"PRIu64",\"ctxt\":%"PRIu64","
           "\"voluntary\":%"PRIu64",\"involuntary\":%"PRIu64","
           "\"registered\":%d,\"worker_voluntary\":[",
           name,workers,scale,units,sum,elapsed,ctxt,nv,ni,reg);
    for(int i=0;i<workers;i++) printf("%s%"PRIu64,i?",":"",ctl->workers[i].voluntary);
    printf("],\"worker_involuntary\":[");
    for(int i=0;i<workers;i++) printf("%s%"PRIu64,i?",":"",ctl->workers[i].involuntary);
    printf("],\"worker_checksums\":[");
    for(int i=0;i<workers;i++) printf("%s\"%016"PRIx64"\"",i?",":"",ctl->workers[i].sum);
    puts("]}");
    fflush(stdout);
}
static void scenario(enum scenario which)
{
    mode=which;
    name=names[mode];
    ctl=mmap(NULL,sizeof *ctl,PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    if (ctl==MAP_FAILED) die("shared-mmap");
    memset(ctl,0,sizeof *ctl);
    for (int i=0;i<workers;i+=2) {
        in_fd[i]=in_fd[i+1]=out_fd[i]=out_fd[i+1]=-1;
        if (mode==PIPE) pipe_pair(i);
        else if (mode==RPC || mode==MIXED) tcp_pair(i);
    }
    nchildren=0;
    for (int i=0;i<workers;i++) {
        pid_t pid=fork();
        CHECK(pid);
        if (!pid) worker(i);
        children[nchildren++]=pid;
    }
    close_unused(-1);
    until(&ctl->ready,workers);
    printf("AGENT_BEGIN %s\n",name);
    fflush(stdout);
    uint64_t before=switches();
    marker();
    uint64_t start=now_ns();
    publish(&ctl->run,1);
    until(&ctl->completed,workers);
    uint64_t end=now_ns();
    marker();
    uint64_t after=switches();
    REQUIRE(end>=start && after>=before);
    publish(&ctl->finish,1);
    for (int i=0;i<nchildren;i++) {
        int status;
        CHECK(waitpid(children[i], &status, 0));
        children[i]=0;
        REQUIRE(WIFEXITED(status) && WEXITSTATUS(status)==0);
    }
    nchildren=0;
    print_result(end-start,after-before);
    CHECK(munmap(ctl,sizeof *ctl));
    ctl=NULL;
}

int main(int argc, char **argv)
{
    char selected[32];
    options(argc,argv,selected);
    printf("AGENT_BOOT mode=%s workers=%d scale=%d guest=%d\n",
           selected,workers,scale,guest);
    fflush(stdout);
    marker();
    for (int i=0;i<32;i++) syscall(SYS_getpid);
    switches();
    now_ns();
    int ran=0;
    for (int i=0;i<NAMES;i++)
        if ((!strcmp(selected,"all") && i!=SMOKE && (guest || i!=TOOL)) || !strcmp(selected,names[i])) {
            scenario((enum scenario)i);
            ran++;
        }
    REQUIRE(ran>0);
    puts("AGENT_DONE");
    stop(0);
}

