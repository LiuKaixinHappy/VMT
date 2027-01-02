/* Replay opaque request and observation bytes. Never interpret a command.
 * The helper forks before snapshot mapping and never joins the RMS group. */
static int send_fd, recv_fd, helper;
static unsigned char *script, scratch[65536];
static size_t script_len;

static void exchange(int server)
{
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
                transfer(send_fd,script+off,n,1);
            else {
                transfer(recv_fd,scratch,n,0);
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
    CHECK(pipe(req));
    CHECK(pipe(reply));
    CHECK(signal(SIGCHLD,SIG_DFL)==SIG_ERR ? -1 : 0);
    helper=fork();
    CHECK(helper);
    if (!helper) {
        close(req[1]); close(reply[0]);
        send_fd=reply[1]; recv_fd=req[0];
        exchange(1);
        until(&ctl->finish,1);
        _exit(0);
    }
    close(req[0]); close(reply[1]);
    send_fd=req[1]; recv_fd=reply[0];
}
