// AArch64 Linux, static freestanding process. No argv, files, clock or libc.
typedef unsigned int u32;
typedef unsigned long u64;
_Static_assert(sizeof(u32)==4 && sizeof(u64)==8, "LP64 required");

#if SLOT < 0 || SLOT > 7
#error "SLOT must be in 0..7"
#endif
#if KIND == 'M'
# define N 2048u
#elif KIND == 'L'
# define N 8192u
#elif KIND == 'C'
# define N 1u
#elif KIND == 'S'
# define N (1u+1024u+32u)
#else
# error "unknown KIND"
#endif

// An ELF NOBITS region. All tasks use the same addresses but private contents.
static volatile u64 arena[N][8] __attribute__((section(".bss.arena"), aligned(4096)));
static char msg[] = { KIND, '0'+SLOT, ' ', '0','0','0','0','0','0','0','0','\n' };
#define SEED (0x6d2b79f5u ^ (0x9e3779b9u * (1u+SLOT)) ^ ((u32)KIND<<24))

static inline u32 rol(u32 x, int n) { return (x<<n)|(x>>(32-n)); }

#if KIND == 'M' || KIND == 'L'
// Full-period LCG links. A single dependent 64-bit read yields both key and next index.
static u32 run(void) {
    for (u32 i=0; i<N; i++) {
        u32 next=(109u*i+17u+12u*SLOT)&(N-1u);
        u32 value=(i*0x7feb352du)^SEED;
        arena[i][0]=((u64)value<<32)|next;
    }
    u32 pos=0, hash=SEED;
    for (u32 i=0; i<2*N; i++) {
        u64 entry=arena[pos][0];
        pos=(u32)entry;
        hash=rol(hash,5) ^ (u32)(entry>>32);
        hash+=pos+i;
    }
    return hash^(u32)(arena[0][0]>>32)^pos;
}
#elif KIND == 'S'
// 256 bucket heads, 1024 shuffled 64-byte symbol records and 768 queries.
// In this model the immutable symbol key is an interned integer, not text.
static u32 run(void) {
    arena[0][0]=SEED;
    for (u32 key=0; key<1024; key++) {
        u32 bucket=key&255u;
        u32 row=1025u+(bucket>>3), col=bucket&7u;
        u32 prior=(u32)arena[row][col];
        u32 idx=1u+((((key^(key>>4))*573u)+37u+7u*SLOT)&1023u);
        u32 metadata=(key*0x7feb352du)^SEED;
        arena[idx][0]=((u64)metadata<<32)|(key<<16)|prior;
        arena[row][col]=idx;
    }
    u32 result=0;
    for (u32 q=0; q<768; q++) {
        u32 target=((233u*q+17u*SLOT)&1023u)+((q&3u)==3u?1024u:0u);
        u32 bucket=target&255u;
        u32 idx=(u32)arena[1025u+(bucket>>3)][bucket&7u];
        u32 value=0xffffffffu;
        while (idx!=0) {
            u64 entry=arena[idx][0];
            if ((((u32)entry)>>16)==target) {
                value=(u32)(entry>>32);
                break;
            }
            idx=(u32)entry&65535u;
        }
        result=rol(result,9)^value^q;
    }
    return result^(u32)arena[0][0];
}
#else
// Register arithmetic with independent chains. Only a marker spans the loop.
static u32 run(void) {
    arena[0][0]=SEED;
    u32 a=SEED, b=~SEED, c=SEED+1u, d=SEED-1u;
    for (u32 i=0; i<4096; i++) {
        a=rol(a+i,5)^0x468ace13u;
        b=rol(b^i,13)+0x01234567u;
        c=(c+i)*0x7feb352du;
        d=rol(d,17)^(i+0xff51afd7u);
    }
    return (a+b)^(c+d)^(u32)arena[0][0];
}
#endif

void _start(void) {
    u32 value=run();
    for (int j=10; j>=3; j--) {
        msg[j]="0123456789abcdef"[value&15u];
        value>>=4;
    }
    register u64 status asm("x0")=1, addr asm("x1")=(u64)msg;
    register u64 len asm("x2")=sizeof(msg), nr asm("x8")=64;
    asm volatile("svc 0" : "+r"(status) : "r"(addr),"r"(len),"r"(nr) : "memory");
    status=(status!=sizeof(msg));
    nr=93;
    asm volatile("svc 0" : : "r"(status),"r"(nr) : "memory");
    __builtin_unreachable();
}
