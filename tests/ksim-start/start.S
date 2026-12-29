// SPDX-License-Identifier: BSD-3-Clause
// Each variant checks state set by the first real instruction after entry.
.global _start
.text
_start:
.ifdef DIRECT
    .inst 0xff410110
.endif
    mov x23, #0x400000      // 0xd2a00817
.ifdef LAUNCHER
    cbnz x23, 1f
    .inst 0xff410110        // Decoy. May be fetched, never committed.
    brk #3
1:
.endif
    mov x2, #0
    str x23, [sp, #-16]!
.ifdef LAUNCHER
    .inst 0xff410110        // Actual START at 0x401288.
.endif
    ldr x3, [sp], #16
    cmp x3, x23
    b.ne 9f
    cmp x23, #0x400, lsl #12
    b.ne 9f
2:  add x2, x2, #1
    cmp x2, #128
    b.ne 2b
.ifdef DIRECT
    .inst 0xff400110
.endif
3:  b 3b
9:  brk #4

// The raw reset bytes do not belong to PT_LOAD.
.section .saved,"ax",%progbits
    .inst 0xff400110
