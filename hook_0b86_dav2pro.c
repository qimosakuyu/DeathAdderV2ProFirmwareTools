/* DeathAdder V2 Pro (007D/007C, v2.05.01_r1 Dev2, PAW3399) combined 0B:86 livehook + replay.
 * Compacted into single INIT cave (0x28004..0x282F8, 544 B) by sharing SPI bank-switch helper.
 * Note: SPI_BUSY_FLAG symbol is not yet isolated on v2.05.01_r1; 0B:86 runs on main HID dispatch.
 * Offline Unicorn simulation only. No hardware/flashing claims.
 */
#include <stdint.h>

#define PKT_BUF          ((volatile uint8_t *)0x20003B64u)
#define PERSIST_RAM_BASE ((volatile uint32_t *)0x2003F000u)
#define PERSIST_MAGIC1   0x44325032u /* "D2P2" */
#define PERSIST_MAX      16u

typedef void (*void_fn)(void);
typedef uint32_t (*spi_read_fn)(uint32_t reg);
typedef void (*spi_write_fn)(uint32_t reg, uint32_t val);

#define STOCK_0B_HANDLER ((void_fn)0x00049A61u)
#define STOCK_SPI_READ   ((spi_read_fn)0x00050791u)
#define STOCK_SPI_WRITE  ((spi_write_fn)0x000507E5u)

__attribute__((noinline))
static uint32_t persist_cnt(volatile uint32_t *ram) {
    uint32_t m = PERSIST_MAGIC1;
    uint32_t c = ram[2];
    return (ram[0] == m && ram[1] == ((~m) ^ 0x200u) && c <= PERSIST_MAX) ? c : 0u;
}

__attribute__((noinline))
static uint8_t spi_op(uint8_t bank, uint8_t reg, uint8_t val, uint32_t mode) {
    /* mode: 0=write+readback, 1=read, 2=replay(with 0D:48 bit0 RMW) */
    if (bank) STOCK_SPI_WRITE(0x7Fu, bank);
    if (mode == 0u) goto do_w;
    if (mode == 1u || (bank == 0x0Du && reg == 0x48u)) {
do_r:
        {
            uint8_t cur = (uint8_t)STOCK_SPI_READ(reg);
            val = (mode == 2u) ? (uint8_t)((cur & 0xFEu) | (val & 0x01u)) : cur;
        }
    }
    if (mode == 2u) {
do_w:
        STOCK_SPI_WRITE(reg, val);
        if (mode == 0u) goto do_r;
    }
    if (bank) STOCK_SPI_WRITE(0x7Fu, 0u);
    return val;
}

void overlay(void) {
    volatile uint8_t *pkt = PKT_BUF;
    if (*(volatile uint16_t *)(pkt + 6) != 0x860Bu) {
        STOCK_0B_HANDLER();
        return;
    }

    uint8_t op = pkt[8];
    if (op == 0x1Fu && pkt[5] >= 17u) {
        const uint8_t *t;
        __asm__ volatile(".align 2\n\tmov %0, pc\n\t.short 0xE007\n\t.byte 0x09,0x03,0x5B,0x18,0x2B,0x33,0x37,0x35,0x29,0x3B,0x31,0x2F,0x23,0x2F,0xAC,0x1D" : "=l"(t));
        pkt[8] = 0xAAu;
        for (uint32_t i = 0u; i < 16u; ++i) pkt[9u + i] = (uint8_t)(t[i] ^ 0x5Au);
        return;
    }

    if (pkt[5] != 4u || (uint8_t)(op - 1u) > 3u) goto err5;

    volatile uint32_t *ram = PERSIST_RAM_BASE;
    __asm__ volatile("" : "+r"(ram));
    uint32_t cnt = persist_cnt(ram);
    uint8_t val = (uint8_t)cnt;
    uint32_t stamp = 0u, new_cnt = 0u;
    if (op >= 3u) {
        *(volatile uint16_t *)(pkt + 9) = 0u;
        if (op == 3u) { stamp = 1u; val = 0u; }
    } else {
        uint8_t bank = pkt[9], reg = pkt[10];
        val = pkt[11];
        if (bank > 0x18u || reg >= 0x7Fu || (op == 2u && val)) goto err5;
        uint32_t key = ((uint32_t)bank << 8) | (uint32_t)reg;
        uint32_t slot = cnt;
        if (op == 1u) {
            for (uint32_t i = 0u; i < cnt; i++) {
                if ((ram[3u + i] >> 8) == key) { slot = i; break; }
            }
            if (slot >= PERSIST_MAX) { val = 0xEEu; goto err3; }
        }
        uint8_t rb = spi_op(bank, reg, val, op - 1u);
        if (op == 1u) {
            if (rb != val) { val = 0xDDu; goto err3; }
            ram[3u + slot] = (key << 8) | (uint32_t)val;
            new_cnt = (slot == cnt) ? (cnt + 1u) : cnt;
            stamp = 1u;
        }
        val = rb;
    }
    if (stamp) {
        uint32_t m = PERSIST_MAGIC1;
        ram[2] = new_cnt;
        __asm__ volatile("" ::: "memory");
        ram[0] = m; ram[1] = (~m) ^ 0x200u;
    }
    pkt[8] = 0xAAu; pkt[11] = val;
    return;
err3:
    pkt[0] = 3u; pkt[8] = val;
    return;
err5:
    pkt[0] = 5u;
}

void post_mode_tail(uint32_t tail_reg, uint32_t tail_val) {
    STOCK_SPI_WRITE(tail_reg, tail_val);
    volatile uint32_t *ram = PERSIST_RAM_BASE;
    uint32_t cnt = persist_cnt(ram);
    for (uint32_t i = 0u; i < cnt; i++) {
        uint32_t e = ram[3u + i];
        uint8_t bank = (uint8_t)(e >> 16), reg = (uint8_t)(e >> 8);
        if (bank <= 0x18u && reg < 0x7Fu) spi_op(bank, reg, (uint8_t)e, 2u);
    }
}
