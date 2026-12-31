// SPDX-License-Identifier: BSD-3-Clause
// EL1 test of Linux's AArch64 STP/LDP sequence. No scheduler or syscalls.
.text
.global _start, cpu_switch_to, __udelay, __const_udelay, unflatten_device_tree
.macro phase
    .rept 100
    nop
    .endr
    mov x0, #0
    .inst 0xff210110
.endm
_start:
    mrs x0, CurrentEL
    cmp x0, #4
    beq enter
    mov x0, #0x80000000
    msr hcr_el2, x0
    mov x0, #0x3c5
    msr spsr_el2, x0
    adr x0, enter
    msr elr_el2, x0
    eret
enter:
    msr daifset, #0xf
    adr x0, pagetable
    msr ttbr0_el1, x0
    msr ttbr1_el1, x0
    mov x0, #0xff
    msr mair_el1, x0
    ldr x0, =0x2b5193519
    msr tcr_el1, x0
    isb
    tlbi vmalle1
    dsb sy
    isb
    mrs x0, sctlr_el1
    orr x0, x0, #1
    orr x0, x0, #4
    orr x0, x0, #0x1000
    msr sctlr_el1, x0
    isb
    adr x0, high
    orr x0, x0, #0xffffff8000000000
    br x0
high:
    phase
    adr x12, images
    add x13, x12, #256
    mov x15, #40
    mov x19, #0
    stp xzr, xzr, [x12]
    stp xzr, xzr, [x13]
    stp xzr, xzr, [x12, #64]
    stp xzr, xzr, [x13, #64]
    adr x8, resume
    str x8, [x13, #96]
    dsb sy
    phase
loop:
    mov x0, x12
    mov x1, x13
    mov x12, x1
    mov x13, x0
    add x19, x19, #1
    bl cpu_switch_to
resume:
    dsb sy
    .rept 128
    nop
    .endr
    subs x15, x15, #1
    bne loop
    cmp x19, #20
    bne failed
    phase
    phase
failed:
    b failed
__udelay:
__const_udelay:
unflatten_device_tree:
    ret
.org 4096
.type cpu_switch_to,%function
cpu_switch_to:
    mov x10, #0
    add x8, x0, x10
    mov x9, sp
    stp x19, x20, [x8], #16
    stp x21, x22, [x8], #16
    stp x23, x24, [x8], #16
    stp x25, x26, [x8], #16
    stp x27, x28, [x8], #16
    stp x29, x9, [x8], #16
    str lr, [x8]
    add x8, x1, x10
    ldp x19, x20, [x8], #16
    ldp x21, x22, [x8], #16
    ldp x23, x24, [x8], #16
    ldp x25, x26, [x8], #16
    ldp x27, x28, [x8], #16
    ldp x29, x9, [x8], #16
    ldr lr, [x8]
    mov sp, x9
    ret
.size cpu_switch_to, .-cpu_switch_to
.ltorg
.align 12
pagetable:
    .quad 0,0,0x80000701
    .space 4096-24
images:
    .space 512
