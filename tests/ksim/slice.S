// SPDX-License-Identifier: BSD-3-Clause
// Synthetic entry-marked ELF. No Linux exit or loader. Only .text is in PT_LOAD.
.global _start
.text
_start:
    .inst 0xff410110
.ifdef CHASE
    adrp x4, links
    add  x4, x4, :lo12:links
    mov  x2, #256
1:  ldr  x4, [x4]
    subs x2, x2, #1
    b.ne 1b
.else
.ifdef RECOVER
    // A supplied x16 must point to the saved code. Without the state,
    // mapping the extra page alone cannot replay this program.
    br x16
.else
    mov x2, #0
1:  add x2, x2, #1
    cmp x2, #128
    b.ne 1b
    add x4, x2, x1
.endif
.endif
2:  b 2b

.ifdef CHASE
.balign 64
links:
    .set idx, 0
    .rept 256
        .quad links + ((idx + 47) % 256) * 64
        .zero 56
        .set idx, idx + 1
    .endr
.endif

.section .saved,"ax",%progbits
.ifdef RECOVER
    // The entry marker must be transparent to x0, x1 and flags.
    b.ne 9f
    cmp x0, #85
    b.ne 9f
    cmp x1, #86
    b.ne 9f
    mov x4, sp
    cmp x4, #0x600
    b.ne 9f
    mrs x5, tpidr_el0
    cmp x5, #0x321
    b.ne 9f
    cmp x30, #0xabc
    b.ne 9f
    mov x2, #64
3:  add x3, x3, #1
    subs x2, x2, #1
    b.ne 3b
.else
    add x4, x2, x1
.endif
    .inst 0xff400110
    brk #1
9:  brk #2
