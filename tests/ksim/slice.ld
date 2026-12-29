/* The GNU ld warning about .saved outside segments is intentional. */
ENTRY(_start)
PHDRS { live PT_LOAD FILEHDR PHDRS FLAGS(5); }
SECTIONS {
  .text 0x401270 : { *(.text) } :live
  .saved 0x7f12345000 : { *(.saved) } :NONE
}
