/* DeathAdder V2 Pro (007D/007C, v2.05.01_r1 Dev2, PAW3399) post-mode-switch persistent replay.
 * Installed right after hook_0b86_dav2pro in compacted C1 cave (0x22004..0x222F8).
 * Replaces the 3 final Bank-0 restore calls (bl 0x4A7E4 at 0x22DDE, 0x22E0A, 0x22E36) inside
 * mode switcher 0x22DBC.
 * 1. Executes STOCK_SPI_WRITE(tail_reg, tail_val) first (exact stock Bank 0 restore).
 * 2. Replays PERSIST_RAM overrides with masked RMW on 0D:48 bit 0 (Motion Sync, verified in 0x22DD2/0x22E2A)
 *    and restores Bank 0 after every non-zero bank write.
 * Offline Unicorn simulation only. No hardware/flashing claims.
 */
#include <stdint.h>

#define PERSIST_RAM_BASE ((volatile uint32_t *)0x2003F000u)
#define PERSIST_MAGIC1   0x44325032u /* "D2P2" */
#define PERSIST_MAGIC2   0xBBCDADCDu /* ~PERSIST_MAGIC1 */
#define PERSIST_MAX      16u

typedef uint32_t (*spi_read_fn)(uint32_t reg);
typedef void (*spi_write_fn)(uint32_t reg, uint32_t val);

#define STOCK_SPI_READ   ((spi_read_fn)0x0004A791u)
#define STOCK_SPI_WRITE  ((spi_write_fn)0x0004A7E5u)

void post_mode_tail(uint32_t tail_reg, uint32_t tail_val) {
    STOCK_SPI_WRITE(tail_reg, tail_val);

    volatile uint32_t *ram = PERSIST_RAM_BASE;
    if (ram[0] != PERSIST_MAGIC1 || ram[1] != PERSIST_MAGIC2) {
        return;
    }
    uint32_t cnt = ram[2];
    if (cnt == 0u || cnt > PERSIST_MAX) {
        return;
    }

    for (uint32_t i = 0u; i < cnt; i++) {
        uint32_t entry = ram[3u + i];
        uint8_t bank = (uint8_t)((entry >> 16) & 0xFFu);
        uint8_t reg  = (uint8_t)((entry >> 8) & 0xFFu);
        uint8_t val  = (uint8_t)(entry & 0xFFu);

        if (bank > 0x18u || reg >= 0x7Fu) {
            continue;
        }
        if (bank != 0u) {
            STOCK_SPI_WRITE(0x7Fu, bank);
        }
        if (bank == 0x0Du && reg == 0x48u) {
            uint8_t cur = (uint8_t)STOCK_SPI_READ(reg);
            STOCK_SPI_WRITE(reg, (uint8_t)((cur & 0xFEu) | (val & 0x01u)));
        } else {
            STOCK_SPI_WRITE(reg, val);
        }
        if (bank != 0u) {
            STOCK_SPI_WRITE(0x7Fu, 0u);
        }
    }
}
