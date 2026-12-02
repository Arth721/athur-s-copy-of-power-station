/*
 * uart.c - shared copy of lesson 08's interrupt-driven USART2.  LIBS=uart
 *
 * PROJECT 20's COPY of _lib/uart.c (build.bat leaves `uart` out of LIBS).
 * Two fixes, both in tx_put(): a compiler barrier, and a kick of the ISR
 * before waiting on a full ring - see there.  _lib/uart.c and lesson 08's
 * uart.c have the same two bugs; they are left as they are.
 *
 * Lesson 08 is where this file is written and taken apart; keep this copy in
 * step with 08_UART_And_Python_Host/uart.c.  Needs LIBS=os as well.
 *
 * The UART is the Part 0 peripheral model once more:
 *   clock gate  RCC->APBENR1 USART2EN
 *   control     CR1 (enable, TE, RE, and the two interrupt enables used here)
 *   status      ISR (RXNE: a byte arrived; TXE: room to send; ORE: overrun)
 *   data        RDR (in), TDR (out)
 * and its rendezvous is, for the first time in this course, an interrupt in
 * BOTH directions.
 *
 * Two different buffers, on purpose:
 *   RX  - a kernel queue (lesson 07).  The ISR produces with the ISR-safe put;
 *         a task consumes and BLOCKS while it is empty.  Locking inside.
 *   TX  - a lock-free single-producer / single-consumer ring.  Tasks write
 *         head, the ISR writes tail, nobody writes both: lesson 03 slide 7's
 *         one-writer rule, applied to each index separately.  No lock at all.
 */

#include "stm32c031xx.h"
#include "gpio.h"
#include "os.h"
#include "uart.h"

#define TX_PIN      2u            /* PA2 - USART2 TX, AF1 */
#define RX_PIN      3u            /* PA3 - USART2 RX, AF1 */
#define AF_USART2   1u

#define RX_DEPTH    128u          /* project 20: 64 in _lib; the shell now waits behind app */
#define RX_SIZE     RX_DEPTH      /* a power of two */
#define TX_SIZE     256u          /* a power of two: % becomes a mask */

static volatile uart_stats_t stats;

/* ---- RX: interrupt -> queue -> task --------------------------------------- */
/* Project 20: the ISR puts each byte in a lock-free ring (as TX does) and
 * wakes the shell only once a line, through a 1-slot queue.  Calling
 * os_queue_put_from_isr() for every byte - _lib's way - costs ~200
 * instructions with interrupts masked (the wake-up and the scheduler loop
 * over every task); on Wokwi's slow CPU that is longer than a byte's 87 us,
 * and the next byte overwrote the last: `unknown: KEY,w,1*1`, ~1 key line in
 * 10 damaged (2026-12-01).  Now a byte costs ~15 instructions. */
static uint8_t           rx_ring[RX_SIZE];
static volatile uint16_t rx_head;      /* written ONLY by the ISR   */
static volatile uint16_t rx_tail;      /* written ONLY by the shell */
static volatile uint8_t  rx_wake_pending;
static uint8_t           rx_wake_store[1];
static os_queue_t        rx_queue;     /* the wake-up: one token a line */

/* ---- TX: task -> lock-free ring -> interrupt ------------------------------- */
static uint8_t           tx_ring[TX_SIZE];
static volatile uint16_t tx_head;      /* written ONLY by the producer (tasks)   */
static volatile uint16_t tx_tail;      /* written ONLY by the consumer (the ISR) */

void uart_init(uint32_t pclk, uint32_t baud)
{
    RCC->IOPENR  |= RCC_IOPENR_GPIOAEN;
    RCC->APBENR1 |= RCC_APBENR1_USART2EN;
    pin_af(GPIOA, TX_PIN, AF_USART2);
    pin_af(GPIOA, RX_PIN, AF_USART2);

    os_queue_init(&rx_queue, rx_wake_store, 1, 1);

    USART2->BRR = (pclk + baud / 2u) / baud;             /* 48 MHz / 115200 = 417 */
    USART2->CR1 = USART_CR1_TE | USART_CR1_RE
                | USART_CR1_RXNEIE_RXFNEIE               /* interrupt per byte in  */
                | USART_CR1_UE;                          /* TXEIE: only when needed */

    /* Above the kernel (SysTick and PendSV are 3).  At 115200 baud a byte
     * arrives every 87 us, and the UART holds only one: miss the window and
     * the next byte overwrites it (ORE). */
    NVIC_SetPriority(USART2_IRQn, 1);
    NVIC_EnableIRQ(USART2_IRQn);
}

uint8_t uart_getc(void)
{
    uint8_t c;
    for (;;) {
        uint16_t tail = rx_tail;
        if (tail != rx_head) {
            c = rx_ring[tail];
            __asm volatile ("" ::: "memory");              /* read, THEN free the slot */
            rx_tail = (uint16_t)((tail + 1u) % RX_SIZE);
            return c;
        }
        rx_wake_pending = 0;                               /* then wait for a line end */
        if (rx_tail != rx_head) { continue; }              /* (one came in meanwhile)  */
        uint8_t token;
        os_queue_get(&rx_queue, &token);                   /* blocks: no CPU used      */
    }
    return c;
}

const volatile uart_stats_t *uart_stats(void) { return &stats; }

/* Free slots in the transmit ring (one is always kept empty).  A caller that
 * must never wait - the OLED mirror - checks this before it prints.  Each
 * '
' becomes two bytes on the way in: count it twice. */
uint32_t uart_tx_room(void)
{
    return (uint32_t)((tx_tail + TX_SIZE - tx_head - 1u) % TX_SIZE);
}

/* ---- the one interrupt, three jobs ----------------------------------------- */
void USART2_IRQHandler(void)
{
    uint32_t isr = USART2->ISR;

    /* Overrun: a second byte arrived before we read the first.  The flag
     * must be cleared - through ICR, write 1 - or it blocks further reception
     * and, with RXNEIE set, keeps the interrupt asserted. */
    if (isr & USART_ISR_ORE) {
        USART2->ICR = USART_ICR_ORECF;
        stats.rx_overruns++;
    }
    /* Framing, noise and parity errors (2026-12-02).  On silicon they do not
     * stop reception, but nothing cleared them either.  In Wokwi the board
     * twice stopped receiving while still sending: a flag left set is one way
     * a UART model can do that.  Clear them (write 1 to ICR) and count them. */
    if (isr & (USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) {
        USART2->ICR = USART_ICR_FECF | USART_ICR_NECF | USART_ICR_PECF;
        stats.rx_errors++;
    }

    if (isr & USART_ISR_RXNE_RXFNE) {
        uint8_t c = (uint8_t)USART2->RDR;                /* reading RDR clears RXNE */
        stats.rx_bytes++;
        uint16_t next = (uint16_t)((rx_head + 1u) % RX_SIZE);
        if (next == rx_tail) {
            stats.rx_dropped++;                          /* the ring is full        */
        } else {
            rx_ring[rx_head] = c;
            __asm volatile ("" ::: "memory");            /* the byte, THEN the index */
            rx_head = next;
        }
        if ((c == '\n' || c == '\r' || next == rx_tail) && !rx_wake_pending) {
            rx_wake_pending = 1;                         /* the shell's turn: once a line */
            uint8_t token = 1;
            (void)os_queue_put_from_isr(&rx_queue, &token);
        }
    }

    if ((USART2->CR1 & USART_CR1_TXEIE_TXFNFIE) && (isr & USART_ISR_TXE_TXFNF)) {
        if (tx_tail != tx_head) {
            USART2->TDR = tx_ring[tx_tail];              /* writing TDR clears TXE */
            tx_tail = (uint16_t)((tx_tail + 1u) % TX_SIZE);
            stats.tx_bytes++;
        } else {
            /* Nothing left.  TXE stays set while the UART is idle, so leave
             * TXEIE on and this handler runs forever - lesson 05's endless
             * interrupt, in a new form.  Switch it off until there is data. */
            USART2->CR1 &= ~USART_CR1_TXEIE_TXFNFIE;
        }
    }
}

/* One byte into the ring.  The data is written BEFORE head moves, so the ISR
 * can never see an index pointing at a byte that is not there yet. */
/* Make sure the ISR is draining.  CR1 is also written by the ISR (which
 * clears TXEIE when the ring runs empty), so the read-modify-write is a
 * critical section. */
static void tx_kick(void)
{
    __disable_irq();
    USART2->CR1 |= USART_CR1_TXEIE_TXFNFIE;
    __enable_irq();
}

static void tx_put(uint8_t c)
{
    uint16_t next = (uint16_t)((tx_head + 1u) % TX_SIZE);
    while (next == tx_tail) {                  /* full: one slot is kept empty */
        stats.tx_waits++;
        /* Kick the ISR before waiting.  _write() used to do it only after
         * its last byte: a text longer than the ring (the `help` text),
         * written while the ring was empty and TXEIE off, filled the ring
         * and waited here for an interrupt nobody had enabled - holding
         * print_lock, so every printing task froze with it (Wokwi,
         * 2026-12-01: the board went silent after `help`). */
        tx_kick();
        if (os_current_task()) { os_delay(1); }   /* let the ISR drain it       */
    }                                              /* (before os_start: just spin) */
    tx_ring[tx_head] = c;
    /* A compiler barrier.  tx_ring is not volatile, so without it GCC -O2
     * stored tx_head FIRST and the byte second (Main.elf, 2026-12-01:
     * strh tx_head, then strb tx_ring).  An interrupt between the two sent
     * the slot's stale byte: 1 frame in ~8 000 came out as $,RN or $4KP. */
    __asm volatile ("" ::: "memory");
    tx_head = next;
}

/* The C library's single door to the outside (lesson 04's retarget.c).  This
 * strong definition replaces retarget.c's weak, polled one at link time. */
int _write(int fd, const char *buf, int len)
{
    (void)fd;
    for (int i = 0; i < len; i++) {
        if (buf[i] == '\n') { tx_put('\r'); }
        tx_put((uint8_t)buf[i]);
    }
    tx_kick();
    return len;
}
