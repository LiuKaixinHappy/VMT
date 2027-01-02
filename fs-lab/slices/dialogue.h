/* Replay opaque request and observation bytes. Never interpret a command.
 * The helper forks before snapshot mapping and never joins the RMS group. */
static int send_fd, recv_fd, helper;
static unsigned char *script, scratch[65536];
static size_t script_len;

#ifdef SANDBOX_TOOLS
#include "sandbox.h"
#else
#define send_bytes(p,n,s) transfer(send_fd,p,n,1)
#define receive_bytes(p,n,s) transfer(recv_fd,p,n,0)
#endif
static void exchange(int server)
{
#ifdef SANDBOX_TOOLS
    live_call(server);
#endif
    size_t off=0;
    U count=0, payload=0;
    while (off<script_len) {
        uint32_t lens[2];
        REQUIRE(script_len-off>=sizeof lens);
        memcpy(lens,script+off,sizeof lens);
        off+=sizeof lens;
        for (int direction=0;direction<2;direction++) {
            size_t n=lens[direction];
            REQUIRE(n && n<=sizeof scratch && n<=script_len-off);
            if (direction==server)
                send_bytes(script+off,n,server);
            else {
                receive_bytes(scratch,n,server);
                REQUIRE(memcmp(scratch,script+off,n)==0);
            }
            off+=n;
            payload+=n;
        }
        count++;
    }
    REQUIRE(count>0);
    if (!server) {
        details[slot].calls=count;
        details[slot].payload=payload;
    }
}

static void setup_dialogue(void)
{
    char file[32];
    snprintf(file,sizeof file,"/ipc%d",slot);
    int fd=open(file,O_RDONLY);
    CHECK(fd);
    off_t bytes=lseek(fd,0,SEEK_END);
    REQUIRE(bytes>0 && bytes<=2*1024*1024);
    script_len=bytes;
    script=mmap(NULL,script_len,PROT_READ,MAP_PRIVATE,fd,0);
    if (script==MAP_FAILED) die("tool-map");
    close(fd);
    int req[2],reply[2];
#ifdef SANDBOX_TOOLS
    channel=slot%3;
    if (channel==1) tcp_pair(0);
    if (channel==2) {
        box=mmap(NULL,sizeof *box,3,MAP_SHARED|MAP_ANONYMOUS,-1,0);
        REQUIRE(box!=MAP_FAILED);
    }
    if (channel==0)
#endif
    { CHECK(pipe(req)); CHECK(pipe(reply)); }
    CHECK(signal(SIGCHLD,SIG_DFL)==SIG_ERR ? -1 : 0);
    helper=fork();
    CHECK(helper);
#ifdef SANDBOX_TOOLS
    if (channel==1) {
        int side=helper==0;
        close(in_fd[1-side]);
        send_fd=recv_fd=in_fd[side];
    } else if (!channel)
#endif
    if (!helper) {
        close(req[1]); close(reply[0]);
        send_fd=reply[1]; recv_fd=req[0];
    } else {
        close(req[0]); close(reply[1]);
        send_fd=req[1]; recv_fd=reply[0];
    }
    if (!helper) {
        exchange(1);
        until(&ctl->finish,1);
        _exit(0);
    }
}
