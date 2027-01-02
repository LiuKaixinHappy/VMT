/* Trusted lab ABI. Each task gets a private page at the same VA.
 * No EL1 call between save and resume. x16 temporarily uses TPIDR_EL0.
 * Group workloads must not change TLS, take syscalls or use SVE/SME. */
static int group;
static U frame[512] __attribute__((used,aligned(4096)));
extern void enter_group(void), save_group(void), restore_group(void);
asm(
".text\n.global save_group,restore_group,enter_group,finished\n.balign 64\n"
/* Only a borrowed task dispatched while its carrier is parked falls
 * through the gate. Yield in its own mm, then retry before restoring. */
"enter_group: .inst 0xaa00b7ff\n mov x8,#124\n svc #0\n b enter_group\n"
"save_group: msr tpidr_el0,x16\n"
"adrp x16,frame\n"
".irp n,0,2,4,6,8,10,12,14,18,20,22,24,26,28\n"
"str x\\n,[x16,#(8*\\n)]\n"
".endr\n"
".irp n,1,3,5,7,9,11,13,15,17,19,21,23,25,27,29,30\n"
"str x\\n,[x16,#(8*\\n)]\n"
".endr\n"
"mrs x17,tpidr_el0\n str x17,[x16,#128]\n"
"mov x17,sp\n str x17,[x16,#248]\n"
"mrs x17,nzcv\n str x17,[x16,#256]\n"
"mrs x17,fpcr\n str x17,[x16,#272]\n"
"mrs x17,fpsr\n str x17,[x16,#280]\n"
".irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31\n"
"str q\\n,[x16,#(288+16*\\n)]\n"
".endr\n"
"dsb ish\n .inst 0xaa00b3ff\n brk #0\n"
"restore_group: adrp x16,frame\n"
"ldr x17,[x16,#248]\n mov sp,x17\n"
"ldr x17,[x16,#256]\n msr nzcv,x17\n"
"ldr x17,[x16,#264]\n msr tpidr_el0,x17\n"
"ldr x17,[x16,#272]\n msr fpcr,x17\n"
"ldr x17,[x16,#280]\n msr fpsr,x17\n"
".irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31\n"
"ldr q\\n,[x16,#(288+16*\\n)]\n"
".endr\n"
".irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,17,18,19,20,21,22,23,24,25,26,27,28,29,30,16\n"
"ldr x\\n,[x16,#(8*\\n)]\n"
".endr\n"
".inst 0xaa00afff\n brk #0\n");
