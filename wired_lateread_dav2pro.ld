/* Linker script for DeathAdder V2 Pro (007D/007C, nRF52840 + S140) Tail-Flash XIP Wired Late-Read Engine */
MEMORY
{
    TAIL_FLASH (rx) : ORIGIN = 0x00057000, LENGTH = 0x00001000
}

SECTIONS
{
    .text 0x00057000 : {
        KEEP(*(.text.entry))
        *(.text*)
        *(.rodata*)
        . = ALIGN(4);
    } > TAIL_FLASH

    /DISCARD/ : {
        *(.ARM.exidx*)
        *(.ARM.attributes*)
        *(.comment*)
    }
}
