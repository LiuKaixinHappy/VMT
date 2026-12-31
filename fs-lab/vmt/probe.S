// SPDX-License-Identifier: BSD-3-Clause
// Bare-metal ARM FS functional test. No Linux scheduler or speedup estimate.
// Synthetic address aliases are intentionally shared in this test only.
.text
.global _start,unflatten_device_tree,__udelay,__const_udelay
.macro mark
.rept 64
nop
.endr
mov x0,#0
.inst 0xff210110
.endm
_start:
mrs x0,CurrentEL
cmp x0,#4
b.eq el1
mov x0,#0x80000000
msr hcr_el2,x0
mov x0,#0x3c5
msr spsr_el2,x0
adr x0,el1
msr elr_el2,x0
eret
el1:
// 39-bit VA, 40-bit PA. Map the same 1 GiB via EL1 and EL0 aliases.
adr x0,pt
msr ttbr0_el1,x0
msr ttbr1_el1,x0
ldr x0,=0x2b5193519
msr tcr_el1,x0
mov x0,#255
msr mair_el1,x0
dsb sy
isb
tlbi vmalle1
dsb sy
isb
ldr x0,=0x30d01805
msr sctlr_el1,x0
isb
adr x0,high
mov x1,#0xffffff8000000000
orr x0,x0,x1
br x0
high:
adr x0,vector
msr vbar_el1,x0
isb
mark // atomic -> O3
mark // begin ROI
// Register two tags on behalf of an artificial scheduler.
ldr x0,=0xf50c000100000001
orr xzr,xzr,x0,lsl #47
ldr x0,=0xf50c000100000002
orr xzr,xzr,x0,lsl #47
mov x15,#0
mov x0,#0x3c0
msr spsr_el1,x0
ldr x0,=user-0x40000000
msr elr_el1,x0
eret
user:
adr x11,first
ldr x10,[x11]
second_load:
// Cold pointer chase. The trap must return to this exact instruction.
ldr x12,[x10]
svc #1
b fail
.ltorg
.balign 2048
vector:
.space 1024
b sync
sync:
mrs x0,esr_el1
ldr x1,=0x56000001
cmp x0,x1
b.eq done
// Private VMT syndrome with peer 1. Any other exception fails the test.
ldr x1,=0x57c00001
cmp x0,x1
b.ne fail
mrs x0,elr_el1
ldr x1,=second_load-0x40000000
cmp x0,x1
b.ne fail
cbnz x15,fail
// Admit the request, retain current and ensure the load completes.
mov x15,#1
ldr x0,=0xf50c000500000001
orr xzr,xzr,x0,lsl #47
ldr x0,=0xf50c000700000002
orr xzr,xzr,x0,lsl #47
eret
done:
cmp x12,#0x561
b.ne fail
mark // end ROI
mark // done
b .
fail:
mov x0,#0
mov x1,#1
.inst 0xff220110
b .
__udelay:
nop
__const_udelay:
nop
unflatten_device_tree:
ret
.ltorg
.balign 4096
pt:
.quad 0,0x80000741,0x80000701
.balign 4096
first:
.quad second-0x40000000
.balign 4096
second:
.quad 0x561
