// Linux AArch64 SE test. Print argv[1][0:2], two stdin bytes, then
// the first two bytes of record.txt opened relative to each process cwd.
// clang -target aarch64-unknown-linux-gnu -c -o input.o input.S
// aarch64-linux-gnu-ld -static -e _start -z max-page-size=4096 -o input.elf input.o
.text
.global _start
_start:
  ldr x1, [sp, #16]
  mov x0,#1
  mov x2,#2
  mov x8,#64
  svc #0
  sub sp,sp,#16
  mov x0,#0
  mov x1,sp
  mov x2,#2
  mov x8,#63
  svc #0
  cmp x0,#2
  b.ne fail
  mov x0,#-100
  adr x1, filename
  mov x2,#0
  mov x3,#0
  mov x8,#56
  svc #0
  cmp x0,#0
  b.lt fail
  add x1,sp,#2
  mov x2,#2
  mov x8,#63
  svc #0
  cmp x0,#2
  b.ne fail
  mov x0,#1
  mov x1,sp
  mov x2,#4
  mov x8,#64
  svc #0
  mov x0,#0
  b done
fail:
  mov x0,#23
done:
  mov x8,#93
  svc #0
filename:
  .asciz "record.txt"
