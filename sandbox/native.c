/* Exercise the same IPC code and real tools on one native Linux CPU.
 * No snapshot, simulated time or EEVDF customization in this check. */
#define TOOL_DIALOGUE
#define SANDBOX_TOOLS
/* init.c defines main locally, so isolate it by renaming at build time. */
#include "native_init.c"
#undef main
int main(void)
{
    workers=16;
    ctl=mmap(NULL,sizeof *ctl,3,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    details=mmap(NULL,sizeof *details*workers,3,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    REQUIRE(ctl!=MAP_FAILED && details!=MAP_FAILED);
    for (slot=0;slot<workers;slot++) {
        pid_t pid=fork(); CHECK(pid);
        if (!pid) {
            is_child=1;
            setup_dialogue();
            increment(&ctl->ready);
            until(&ctl->run,1);
            exchange(0);
            increment(&ctl->completed);
            until(&ctl->finish,1);
            int status;
            REQUIRE(waitpid(helper,&status,0)==helper && WIFEXITED(status) && !WEXITSTATUS(status));
            _exit(0);
        }
        children[nchildren++]=pid;
    }
    until(&ctl->ready,workers);
    publish(&ctl->run,1);
    until(&ctl->completed,workers);
    publish(&ctl->finish,1);
    for (int i=0;i<workers;i++) {
        int status;
        REQUIRE(waitpid(children[i],&status,0)==children[i] && WIFEXITED(status) && !WEXITSTATUS(status));
        struct detail r=details[i];
        printf("TOOL_RESULT %d %lu %lu %lu %lu %lu\n",i,r.tool,r.channel,r.source,r.bytes,r.hash);
        printf("TOOL_DONE %d %lu %lu\n",i,r.calls,r.payload);
    }
    return 0;
}
