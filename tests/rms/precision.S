// AArch64 same virtual addresses, different physical data, TLS and vectors.
.global _start
.text
_start:
    .inst 0xff410110
    adr x4, lines
    mov x2, #128
    dup v7.2d,x1
    mov x29,x1
    add x30,x29,#1
1:  mov x6,x2
    // A long chain in the ROB before an independent load. Alternating
    // conditional path trains and then invalidates speculative transfers.
    .rept 14
    mul x6,x6,x1
    .endr
    tbz x6,#0,2f
    ldr x8,[x4]
    b 3f
2:  ldr x8,[x4]
3:  cmp x8,x1
    b.ne 9f
    cmp x29,x1
    b.ne 9f
    sub x11,x30,#1
    cmp x11,x1
    b.ne 9f
    umov x9,v7.d[1]
    cmp x9,x1
    b.ne 9f
    mrs x10,tpidr_el0
    cmp x10,x1
    b.ne 9f
    add x4,x4,#64
    subs x2,x2,#1
    b.ne 1b
    .inst 0xff400110
9:  brk #2
.balign 4096
lines:
    .rept 128
    .quad COOKIE
    .zero 56
    .endr
