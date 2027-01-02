// The QEMU test engine pauses immediately before returning to pytest.
.text
.balign 4
.global checkpoint
.type checkpoint,%function
checkpoint:
    mov x0, #0
    mrs x9, tpidr_el0
    brk #0x321
    ret
