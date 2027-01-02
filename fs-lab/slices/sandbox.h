/* Only fixed argv is executed. Trace strings never enter an interpreter. */
static struct mailbox {
    int turn;
    unsigned char bytes[65536];
} *box;
static int channel; /* 0 pipe, 1 loopback TCP, 2 shared futex mailbox */
static void send_bytes(void *p,size_t n,int server)
{
    if (!box) { transfer(send_fd,p,n,1); return; }
    until(&box->turn,server ? 2 : 0);
    memcpy(box->bytes,p,n);
    publish(&box->turn,server ? 3 : 1);
}
static void receive_bytes(void *p,size_t n,int server)
{
    if (!box) { transfer(recv_fd,p,n,0); return; }
    until(&box->turn,server ? 1 : 3);
    memcpy(p,box->bytes,n);
    publish(&box->turn,server ? 2 : 0);
}
static unsigned char output[65536];
static U read_digest(int fd,U *len)
{
    U hash=14695981039346656037UL;
    *len=0;
    for (;;) {
        ssize_t n=read(fd,scratch,sizeof scratch);
        if (n<0 && errno==EINTR) continue;
        CHECK(n);
        if (!n) return hash;
        REQUIRE(*len+n<=sizeof output);
        memcpy(output+*len,scratch,n);
        *len+=n;
        for (int j=0;j<n;j++) hash=(hash^scratch[j])*1099511628211UL;
    }
}
static void run_tool(void)
{
    char src[64],dst[64],obj[64];
    snprintf(src,sizeof src,"/repo/test%d.py",slot);
    snprintf(dst,sizeof dst,"/tmp/test%d.py",slot);
    snprintf(obj,sizeof obj,"/tmp/path%d.o",slot);
    int input=open(src,O_RDONLY);
    CHECK(input);
    int out=open(dst,O_CREAT|O_TRUNC|O_WRONLY,0600);
    CHECK(out);
    U size=0;
    for (;;) {
        ssize_t n=read(input,scratch,sizeof scratch);
        CHECK(n);
        if (!n) break;
        transfer(out,scratch,n,1);
        size+=n;
    }
    char edit[]="\n# sandbox regression check\n";
    transfer(out,edit,sizeof edit-1,1);
    close(input); close(out);
    int pipefd[2]; CHECK(pipe(pipefd));
    int kind=(slot==1 || slot==5) ? 2 : (slot==4 || slot==14) ? 3 :
             (slot==3 || slot==7 || slot==10 || slot==13) ? 1 : 0;
    pid_t child=fork(); CHECK(child);
    if (!child) {
        close(pipefd[0]); CHECK(dup2(pipefd[1],1)); close(pipefd[1]);
        if (kind==0) execl("/bin/busybox","busybox","sed","-n","1,40p;40q",dst,(char*)0);
        if (kind==1) execl("/bin/busybox","busybox","grep","-F","-c","def ",dst,(char*)0);
        if (kind==2) execl("/bin/git","git","diff","--no-index","--numstat","--",src,dst,(char*)0);
        if (kind==3) execl("/bin/tcc","tcc","-nostdinc","-c","/repo/path.c","-o",obj,(char*)0);
        _exit(127);
    }
    close(pipefd[1]);
    U bytes,hash=read_digest(pipefd[0],&bytes);
    close(pipefd[0]);
    int status;
    REQUIRE(waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==(kind==2));
    if (kind==3) {
        int fd=open(obj,O_RDONLY); CHECK(fd);
        hash=read_digest(fd,&bytes); close(fd);
    }
    REQUIRE(bytes && size);
    details[slot].tool=kind;
    details[slot].channel=channel;
    details[slot].source=size;
    details[slot].bytes=bytes;
    details[slot].hash=hash;
}

static void live_call(int server)
{
    U key=slot;
    if (server) {
        receive_bytes(&key,sizeof key,1);
        REQUIRE(key==(U)slot);
        run_tool();
        U n=details[slot].bytes;
        memcpy(scratch,&n,sizeof n);
        REQUIRE(n<=sizeof scratch-sizeof n);
        memcpy(scratch+sizeof n,output,n);
        send_bytes(scratch,n+sizeof n,1);
    } else {
        send_bytes(&key,sizeof key,0);
        U n;
        if (box) {
            until(&box->turn,3);
            memcpy(&n,box->bytes,sizeof n);
            REQUIRE(n && n<=sizeof scratch-sizeof n);
            receive_bytes(scratch,n+sizeof n,0);
        } else {
            receive_bytes(&n,sizeof n,0);
            REQUIRE(n && n<=sizeof scratch-sizeof n);
            receive_bytes(scratch+sizeof n,n,0);
        }
        U hash=14695981039346656037UL;
        for (U i=0;i<n;i++) hash=(hash^scratch[sizeof n+i])*1099511628211UL;
        REQUIRE(n==details[slot].bytes && hash==details[slot].hash);
    }
}
