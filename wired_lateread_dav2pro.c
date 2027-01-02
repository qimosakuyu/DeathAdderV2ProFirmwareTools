/*
 * wired_lateread_dav2pro.c (R2)
 *
 * Razer DeathAdder V2 Pro (PID 007D/007C, nRF52840 + S140 + PAW3399)
 * Tail-Flash XIP Wired USB 1 kHz SOF + EPDATA Adaptive Late-Read Engine.
 *
 * R2 Fixes (addressing Independent Audit R1 P0-01 / R2-01 / R2-04):
 * - Fixed wrong USBD register offset (0x40027108 ENDEPIN[0] -> 0x4002710C ENDEPIN[1]).
 * - Switched PPI CH12 capture source to USBD.EVENTS_EPDATA (0x40027160), which
 *   signals actual host USB IN data transfer completion (not EasyDMA load).
 * - Gated phase updates on frames where a motion burst actually fired and
 *   epdata_us > last_burst_us, preventing idle/control traffic from corrupting phase.
 * - Added USBD_ENABLE & TIMER3_PRESCALER sleep/wake re-arm check (R2-04).
 */

#include <stdint.h>

#define RAM_MODE_ADDR            0x2000305Cu /* 4 = wired USB, 1 = 2.4G, 2 = BLE */
#define RAM_WIRED_DIV_ADDR       0x20003BBEu
#define RAM_TICK_CNT_ADDR        0x20003148u
#define RAM_TRIG_FLAG_ADDR       0x20003026u
#define STOCK_MOTION_POLL_ADDR   0x000425F1u

/* Nordic nRF52840 USBD (0x40027000) — verified against nRF52840 PS v1.5 */
#define USBD_BASE                0x40027000u
#define USBD_EVENTS_ENDEPIN1_ADDR (USBD_BASE + 0x10Cu) /* EVENTS_ENDEPIN[1] */
#define USBD_EVENTS_SOF_ADDR     (USBD_BASE + 0x154u)  /* EVENTS_SOF */
#define USBD_EVENTS_EPDATA_ADDR  (USBD_BASE + 0x160u)  /* EVENTS_EPDATA (host ACK) */
#define USBD_EPDATASTATUS        (*(volatile uint32_t *)(USBD_BASE + 0x46Cu))
#define USBD_EPDATA_EPIN1_MASK   (1u << 1)
#define USBD_EPDATA_ALL_MASK     0x00FE00FEu /* EPIN1..7 | EPOUT1..7 */
#define USBD_ENABLE              (*(volatile uint32_t *)(USBD_BASE + 0x500u))

/* Nordic nRF52840 TIMER3 (0x4001A000) */
#define TIMER3_BASE              0x4001A000u
#define TIMER3_TASKS_START       (*(volatile uint32_t *)(TIMER3_BASE + 0x000u))
#define TIMER3_TASKS_STOP        (*(volatile uint32_t *)(TIMER3_BASE + 0x004u))
#define TIMER3_TASKS_CLEAR       (*(volatile uint32_t *)(TIMER3_BASE + 0x00Cu))
#define TIMER3_TASKS_CAPTURE0    (*(volatile uint32_t *)(TIMER3_BASE + 0x040u))
#define TIMER3_TASKS_CAPTURE1    (*(volatile uint32_t *)(TIMER3_BASE + 0x044u))
#define TIMER3_SHORTS            (*(volatile uint32_t *)(TIMER3_BASE + 0x200u))
#define TIMER3_INTENCLR          (*(volatile uint32_t *)(TIMER3_BASE + 0x308u))
#define TIMER3_MODE              (*(volatile uint32_t *)(TIMER3_BASE + 0x504u))
#define TIMER3_BITMODE           (*(volatile uint32_t *)(TIMER3_BASE + 0x508u))
#define TIMER3_PRESCALER         (*(volatile uint32_t *)(TIMER3_BASE + 0x510u))
#define TIMER3_CC0               (*(volatile uint32_t *)(TIMER3_BASE + 0x540u))
#define TIMER3_CC1               (*(volatile uint32_t *)(TIMER3_BASE + 0x544u))

/* Nordic nRF52840 PPI (0x4001F000) — CH11 & CH12 */
#define PPI_BASE                 0x4001F000u
#define PPI_CHENSET              (*(volatile uint32_t *)(PPI_BASE + 0x504u))
#define PPI_CHENCLR              (*(volatile uint32_t *)(PPI_BASE + 0x508u))
#define PPI_CH11_EEP             (*(volatile uint32_t *)(PPI_BASE + 0x568u))
#define PPI_CH11_TEP             (*(volatile uint32_t *)(PPI_BASE + 0x56Cu))
#define PPI_CH12_EEP             (*(volatile uint32_t *)(PPI_BASE + 0x570u))
#define PPI_CH12_TEP             (*(volatile uint32_t *)(PPI_BASE + 0x574u))
#define PPI_FORK11_TEP           (*(volatile uint32_t *)(PPI_BASE + 0x93Cu))
#define PPI_CH11_CH12_MASK       ((1u << 11) | (1u << 12))

/* Adaptive late-read timing (us) */
#define DEFAULT_DELAY_US         740u
#define MIN_DELAY_US             450u
#define MAX_DELAY_US             860u
#define SPI_READ_MARGIN_US       140u
#define FAILSAFE_US              920u
#define EPDATA_MIN_VALID_US      250u
#define EPDATA_MAX_VALID_US      995u

#define STATE_MAGIC              0x44325232u /* "D2R2" */
#define STATE_RAM_ADDR           0x20020000u

typedef struct {
    uint32_t magic;
    uint32_t armed;
    uint32_t target_delay_us;
    uint32_t last_epdata_us;
    uint32_t last_now_us;
    uint32_t last_burst_us;
    uint32_t burst_pending_ack;
    uint32_t deferred_cnt;
    uint32_t lateread_cnt;
    uint32_t failsafe_cnt;
    uint32_t bypass_cnt;
    uint32_t disarm_cnt;
} dav2pro_lateread_state_t;

static inline dav2pro_lateread_state_t *get_state(void) {
    dav2pro_lateread_state_t *st = (dav2pro_lateread_state_t *)STATE_RAM_ADDR;
    if (st->magic != STATE_MAGIC) {
        st->magic = STATE_MAGIC;
        st->armed = 0u;
        st->target_delay_us = DEFAULT_DELAY_US;
        st->last_epdata_us = 0u;
        st->last_now_us = 0u;
        st->last_burst_us = 0u;
        st->burst_pending_ack = 0u;
        st->deferred_cnt = 0u;
        st->lateread_cnt = 0u;
        st->failsafe_cnt = 0u;
        st->bypass_cnt = 0u;
        st->disarm_cnt = 0u;
    }
    return st;
}

static void arm_wired_timer3_ppi(dav2pro_lateread_state_t *st) {
    PPI_CHENCLR = PPI_CH11_CH12_MASK;
    TIMER3_TASKS_STOP = 1u;
    TIMER3_INTENCLR = 0xFFFFFFFFu;
    TIMER3_SHORTS = 0u;
    TIMER3_MODE = 0u;
    TIMER3_BITMODE = 3u;   /* 32-bit */
    TIMER3_PRESCALER = 4u; /* 1 MHz (1 us/tick) */
    TIMER3_TASKS_CLEAR = 1u;
    TIMER3_CC0 = 0u;
    TIMER3_CC1 = 0u;

    /* PPI CH11: USBD.EVENTS_SOF -> TIMER3.TASKS_CLEAR + FORK -> TIMER3.TASKS_START */
    PPI_CH11_EEP = USBD_EVENTS_SOF_ADDR;
    PPI_CH11_TEP = TIMER3_BASE + 0x00Cu;
    PPI_FORK11_TEP = TIMER3_BASE + 0x000u;

    /* PPI CH12: USBD.EVENTS_EPDATA (host IN ACK) -> TIMER3.TASKS_CAPTURE[0] */
    PPI_CH12_EEP = USBD_EVENTS_EPDATA_ADDR;
    PPI_CH12_TEP = TIMER3_BASE + 0x040u;

    PPI_CHENSET = PPI_CH11_CH12_MASK;
    TIMER3_TASKS_START = 1u;
    st->armed = 1u;
}

static void disarm_wired_timer3_ppi(dav2pro_lateread_state_t *st) {
    if (st->armed) {
        PPI_CHENCLR = PPI_CH11_CH12_MASK;
        TIMER3_TASKS_STOP = 1u;
        st->armed = 0u;
        st->burst_pending_ack = 0u;
        st->disarm_cnt++;
    }
}

__attribute__((section(".text.entry"), used))
void dav2pro_wired_lateread_hook(void) {
    typedef void (*stock_fn_t)(void);
    stock_fn_t stock_motion_poll = (stock_fn_t)STOCK_MOTION_POLL_ADDR;
    dav2pro_lateread_state_t *st = get_state();

    uint8_t mode = *(volatile uint8_t *)RAM_MODE_ADDR;
    if (mode != 4u || USBD_ENABLE == 0u) {
        disarm_wired_timer3_ppi(st);
        st->bypass_cnt++;
        stock_motion_poll();
        return;
    }

    /* Re-arm if not armed or if sleep/power-cycle reset TIMER3 prescaler */
    if (!st->armed || TIMER3_PRESCALER != 4u) {
        arm_wired_timer3_ppi(st);
    }

    uint8_t div = *(volatile uint8_t *)RAM_WIRED_DIV_ADDR;
    if (div == 0u) {
        div = 1u;
    } else if (div > 10u) {
        div = 8u;
    }

    /* R2-03: non-1000 Hz (500/125 Hz) bypasses late-read gate directly to stock */
    uint8_t trig = *(volatile uint8_t *)RAM_TRIG_FLAG_ADDR;
    if (div > 1u || trig != 0u) {
        st->bypass_cnt++;
        stock_motion_poll();
        return;
    }

    uint8_t tick_cnt = *(volatile uint8_t *)RAM_TICK_CNT_ADDR;
    if (tick_cnt < div) {
        stock_motion_poll();
        return;
    }

    /* R3.1-01: Clear TIMER3_CC0 sentinel on burst & after consume/reject so:
     * (1) consecutive identical-phase exclusive EP1_IN ACKs converge smoothly to desired delay,
     * (2) stale/old CC0 values can NEVER be reused, and
     * (3) non-EP1 / concurrent multi-EP / zero-status events are rejected without altering target_delay_us. */
    uint32_t epdata_us = TIMER3_CC0;
    uint32_t epds = USBD_EPDATASTATUS & USBD_EPDATA_ALL_MASK;
    if (epdata_us >= EPDATA_MIN_VALID_US) {
        if (st->burst_pending_ack &&
            epds == USBD_EPDATA_EPIN1_MASK &&
            epdata_us <= EPDATA_MAX_VALID_US &&
            epdata_us > st->last_burst_us) {
            st->last_epdata_us = epdata_us;
            st->burst_pending_ack = 0u;
            TIMER3_CC0 = 0u;
            uint32_t desired = (epdata_us > SPI_READ_MARGIN_US) ? (epdata_us - SPI_READ_MARGIN_US) : MIN_DELAY_US;
            if (desired < MIN_DELAY_US) desired = MIN_DELAY_US;
            if (desired > MAX_DELAY_US) desired = MAX_DELAY_US;
            st->target_delay_us = ((st->target_delay_us * 3u) + desired) >> 2;
        } else if (epds != 0u && epds != USBD_EPDATA_EPIN1_MASK) {
            /* Non-EP1 or concurrent multi-EP event: discard CC0 without touching target_delay_us */
            st->last_epdata_us = epdata_us;
            st->burst_pending_ack = 0u;
            TIMER3_CC0 = 0u;
        } else if (!st->burst_pending_ack) {
            /* Unsolicited event without a pending burst: clear sentinel */
            TIMER3_CC0 = 0u;
        }
    }

    TIMER3_TASKS_CAPTURE1 = 1u;
    uint32_t now_us = TIMER3_CC1;
    st->last_now_us = now_us;

    /* R2-02: 920 us failsafe (also fires unconditionally if SOF stops & timer exceeds 920 us) */
    if (now_us >= FAILSAFE_US) {
        st->failsafe_cnt++;
        st->burst_pending_ack = 0u;
        stock_motion_poll();
        return;
    }

    if (now_us < st->target_delay_us) {
        st->deferred_cnt++;
        return;
    }

    st->lateread_cnt++;
    TIMER3_CC0 = 0u;
    st->last_burst_us = now_us;
    st->burst_pending_ack = 1u;
    stock_motion_poll();
}
