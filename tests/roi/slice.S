// SPDX-License-Identifier: BSD-3-Clause
// Static AArch64 test slices. There is deliberately no Linux exit syscall.
// Build on Linux/AArch64 with tests/roi/build.sh.
.text
.global _start
.type _start, %function
_start:
    mov x0, #23
    mov x1, #29
    mov x2, #1
    cbnz x2, .Lwarm
    // Fetch may see an END down the wrong path. It must never retire.
    .inst 0xff400110
    brk #1
.Lwarm:
#ifdef CHASE
    // One dependent link per cache line, with a stride coprime to 8192.
    adrp x4, links
    add x4, x4, :lo12:links
    mov w2, #0
    mov w3, #8192
.Lbuild:
    add w5, w2, #3008
    and w5, w5, #0x7ffff
    str w5, [x4, w2, uxtw]
    add w2, w2, #64
    subs w3, w3, #1
    b.ne .Lbuild
#else
    mov w2, #64
.Lprepare:
    subs w2, w2, #1
    b.ne .Lprepare
#endif
    .inst 0xff410110
    // The marker is transparent even with nonzero m5ops ABI arguments.
    cmp x0, #23
    b.ne .Lfail
    cmp x1, #29
    b.ne .Lfail
    mov w2, #0
#ifdef CHASE
    mov w3, #8192
.Lread:
    ldr w2, [x4, w2, uxtw]
    subs w3, w3, #1
    b.ne .Lread
    cbnz w2, .Lfail
#else
    mov w3, #1024
.Lcalc:
    add w2, w2, #1
    subs w3, w3, #1
    b.ne .Lcalc
    cmp w2, #1024
    b.ne .Lfail
#endif
    .inst 0xff400110
.Ltail:
    b .Ltail
.Lfail:
    brk #2
.size _start, .-_start
#ifdef CHASE
.bss
.balign 4096
links:
    .skip 524288
#endif
