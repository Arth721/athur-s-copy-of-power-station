/*
 * Main.c - SOC3050 project 20: POWER STATION WARS, on the board
 *          ST Nucleo-C031C6, STM32C031C6, Cortex-M0+ at 48 MHz, app board
 *
 * Lesson 19's final-project template, copied, with the game in app.c (see
 * app.h): the board runs the whole match - the city, every drone, the bots,
 * the bullets, the lobby - and the station on the PC only draws it.  What
 * changed from the template, and why:
 *   - telemetry sends a whole CYCLE of frames (the roster, a slice of the
 *     map, then ARN TWR PIK DRN... AEN) from one snapshot taken under
 *     app_lock: the station draws every drone and bullet from one instant;
 *   - $SYS is sent as $ASY.  The station picks a view by frame name; lesson
 *     19's view claims SYS and the range's view claims RSY;
 *   - the shell is the THIRD most urgent task, not the least: it carries the
 *     players' keys, and a key that waits behind the OLED is a drone that
 *     does not turn.  It sleeps in uart_getc() until a byte comes, so this
 *     costs nothing when nobody types.  It is below app, not above: a key
 *     line holds app_lock, and in Wokwi that made app's wake-up 1-3 ms late
 *     against requirement R1's 2 ms; now a key waits at most one app step
 *     (~8 ms in Wokwi), and uart.c's receive queue holds 128 bytes for it;
 *   - app has an OVERRUN GUARD (lesson 13): a pass that took longer than its
 *     period sleeps as long as it took.  In Wokwi, whose CPU is several times
 *     slower than silicon, the match then runs in slow motion instead of
 *     starving telemetry, the shell and the watchdog.  (The display, the
 *     lowest task, skips missed periods instead: see task_display);
 *   - telemetry is written without printf, the OLED redraws at most once a
 *     second and only when its numbers change, and in a match the map goes
 *     out 1 frame a cycle: measured in Wokwi (2026-12-01), a bots' match went
 *     from ~6 cycles a second at 0-5 % idle to ~10 at 20-40 % idle;
 *   - no OLED mirror and no kbd.c: the station has its own picture of the
 *     match, and arena.c reads the $KEY frames itself (two players' keys).
 *
 *   task      rate     prio  does                                   beats?
 *   input     100 Hz    6    buttons + stick + knob; owns the buzzer  yes
 *   app        50 Hz    5    app_step(): the match                    yes
 *   shell     on input  4    $KEY frames, lobby commands, stats ...   -
 *   telem      10 Hz    3    the frames; $ASY once a second           yes
 *   display    ~7 Hz    2    OLED: redrawn <= 1/s, and only on a change  yes
 *   health      4 Hz    1    refresh the watchdog if ALL beat; LD4    -
 *   idle      always    0    (the kernel's) - whatever is left over
 *
 * Shared data and who protects it:
 *   controls   input -> app        2-line critical section, sticky edges
 *   sound      app -> input        a one-slot mailbox; input owns TIM3
 *   app state  app, shell, display, telem   app_lock (a mutex)
 *   I2C1       display, shell      bus_lock
 *   the UART   everyone            print_lock, whole lines (say())
 *   quiet      shell -> telem      one byte, one writer: the shell
 *   heartbeats each task -> health one counter per task, one writer each
 *
 * THE STATION.  uv run tools/station/station.py, on the PC, connects to
 * Wokwi (rfc2217://localhost:4000) and is player 0's screen and keyboard.
 * With --host it also lets two more laptops join (join_game.bat there) and
 * passes their lines on, each starting "@1 " or "@2 " (app.h).
 *
 * Build:     build.bat          (LIBS=retarget os uart proto i2c oled adc pad beep)
 * Run:       host_game.bat (builds, VS Code + the Wokwi extension, the station).
 * Host:      host\run.bat       (tests app.c on the PC)
 */

#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include "stm32c031xx.h"
#include "gpio.h"
#include "os.h"
#include "uart.h"
#include "proto.h"
#include "i2c.h"
#include "oled.h"
#include "adc.h"
#include "pad.h"
#include "beep.h"
#include "wdog.h"
#include "health.h"
#include "prof.h"
#include "app.h"
#include "sys.h"

#define BAUD            115200u     /* 230 400 was tried for R7 (2026-12-01): Wokwi then lost
                                       received bytes ("who" came in as "wo") - its slow CPU
                                       reads the UART too late at twice the rate */
#define LED_PIN         5u          /* PA5 = LD4: blinks while the watchdog is fed */

/* ---- THE TABLE.  Rates in ms, priorities (higher = more urgent). -------- */
#define INPUT_MS        10u
#define TEL_MS          100u        /* 10 Hz asked; ~1 KB a cycle, so the UART paces it to ~8 Hz */
#define DISPLAY_MS      150u        /* the OLED is the board's summary; the picture is the station's */
#define OLED_EVERY_MS   1000u       /* ... so it is redrawn at most once a second (Wokwi: CPU) */
#define OLED_PAGES_PER_PASS 2       /* Wokwi's I2C: ~12.5 ms a page; all 8 at once overran the
                                       150 ms pass, and the overrun guard's sleep then cost the
                                       health check its beat ("missing: display") */
#define HEALTH_MS       250u        /* 4 refreshes per 1000 ms IWDG timeout   */
#define FORCE_AFTER_MS  1100u       /* the IWDG (1000 ms, LSI +-2 %) should have reset us by
                                       now; Wokwi has none, so health does it (R8: <= 1.6 s) */

enum { PRIO_HEALTH = 1, PRIO_DISPLAY = 2, PRIO_TEL = 3, PRIO_SHELL = 4,
       PRIO_APP = 5, PRIO_INPUT = 6 };

#define STACK(name, words) static uint32_t name[words] __attribute__((aligned(8)))
/* Stack sizes, in 32-bit words, from -fstack-usage plus newlib's printf
 * frames read from the disassembly (README, "Memory budget").  A task that
 * prints needs ~650 bytes for printf alone.  Check with `stats`. */
#define W_INPUT   160u
#define W_APP     192u      /* app_step -> arena_step -> spawn/in_building: ~450 B (-fstack-usage); `stats` */
#define W_TEL     288u
#define W_DISP    256u      /* R6: high water 176 words in a match (79 % of 224) */
#define W_HEALTH  272u      /* R6: 186 words seen (73 % of 256) */
#define W_SHELL   368u      /* R6: 256 words seen (80 % of 320); the RAM: link.ld, no heap */
STACK(stk_input, W_INPUT);  STACK(stk_app, W_APP);        STACK(stk_tel, W_TEL);
STACK(stk_disp, W_DISP);    STACK(stk_health, W_HEALTH);  STACK(stk_shell, W_SHELL);

/* ---- shared state (declared in sys.h) ------------------------------------ */
os_mutex_t print_lock, bus_lock, app_lock;
health_t   health;
prof_t     prof[T_WATCHED] = {
    [T_INPUT]   = { .name = "input",   .period_ms = INPUT_MS },
    [T_APP]     = { .name = "app",     .period_ms = APP_PERIOD_MS },
    [T_DISPLAY] = { .name = "display", .period_ms = DISPLAY_MS },
    [T_TEL]     = { .name = "telem",   .period_ms = TEL_MS },
};
volatile uint32_t fault_hang, fault_spin, i2c_errors, oled_redraws;
uint8_t           oled_ok;
uint32_t          boot_flags;
volatile uint8_t  tel_quiet;    /* 1 after `quiet`: no telemetry until `loud` */
volatile uint32_t shell_lines;  /* lines the shell has handled: in $ASY, so a deaf board shows */

/* controls: written by input, consumed by app */
static pad_t shared_pad;

/* sound: a one-slot mailbox, app -> input.  The newest request wins. */
static volatile uint16_t snd_hz, snd_ms;
static volatile uint8_t  snd_req;

/* ============================================================================
 *  Printing: whole lines, and checksummed frames (lessons 08 and 09)
 *
 *  Not printf(): stdout's FILE machinery (buffering, malloc, fflush) costs
 *  ~1.5 KB of flash and ~400 B of RAM, and this game needs both.  A line is
 *  formatted with vsnprintf() - which the frames need anyway - into the
 *  caller's stack, then goes straight into the UART ring (_write, uart.c).
 * ============================================================================ */
int _write(int fd, const char *buf, int len);           /* uart.c */

static void put_line(const char *fmt, va_list ap, int lock)
{
    char buf[SAY_MAX];
    int n = vsnprintf(buf, sizeof buf, fmt, ap);
    if (n < 0) { return; }
    if (n >= (int)sizeof buf) { n = (int)sizeof buf - 1; }   /* cut, never overrun */
    if (lock) { os_mutex_lock(&print_lock); }
    _write(1, buf, n);
    if (lock) { os_mutex_unlock(&print_lock); }
}

void say(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    put_line(fmt, ap, 1);
    va_end(ap);
}

/* Before os_start(): there is no scheduler to take a mutex with. */
static void boot(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    put_line(fmt, ap, 0);
    va_end(ap);
}

void say_text(const char *text)                      /* a long fixed text, e.g. help */
{
    os_mutex_lock(&print_lock);
    _write(1, text, (int)strlen(text));
    os_mutex_unlock(&print_lock);
}

/* $body*CS - written in three pieces, not formatted again: printf over the
 * whole body a second time cost the telemetry task as much as making it. */
void send_body(const char *body, int len)
{
    static const char HEX[] = "0123456789ABCDEF";
    if (len <= 0) { return; }
    unsigned cs = (unsigned)proto_checksum(body, (size_t)len);
    char tail[4] = { '*', HEX[(cs >> 4) & 15u], HEX[cs & 15u], '\n' };
    os_mutex_lock(&print_lock);
    _write(1, "$", 1);
    _write(1, body, len);
    _write(1, tail, 4);
    os_mutex_unlock(&print_lock);
}

/* ============================================================================
 *  The platform half of app.h
 * ============================================================================ */
uint32_t app_ms(void) { return os_ticks(); }

void app_sound(uint32_t hz, uint32_t ms)
{
    snd_hz  = (uint16_t)(hz > 20000u ? 20000u : hz);
    snd_ms  = (uint16_t)(ms > 2000u ? 2000u : ms);
    snd_req = 1;                     /* last: input sees hz and ms complete */
}

/* ============================================================================
 *  Fault injection - the shell's `hang` and `spin` set these bits.  Every
 *  watched task passes through here once per loop, holding no lock.
 * ============================================================================ */
static void fault_point(uint32_t t)
{
    if (fault_spin & (1u << t)) { for (;;) { } }           /* starves the lower */
    if (fault_hang & (1u << t)) { for (;;) { os_delay(1000); } }  /* stuck alone */
}

/* The overrun guard (lesson 13).  os_delay_until() never sleeps while a task
 * is behind its schedule, so a pass longer than its period would run back to
 * back forever and starve every task below.  Instead: sleep as long as the
 * pass took, and start the schedule again from now - slow motion, not a
 * frozen board.  On silicon a pass is far shorter than its period, and this
 * never fires; `stats` counts it in the `over` column either way. */
static void overrun_guard(uint32_t *last, uint32_t t0, uint32_t period)
{
    uint32_t took = os_ticks() - t0;
    if (took >= period) {
        os_delay(took);
        *last = os_ticks();
    }
}

/* ============================================================================
 *  input - 100 Hz.  The only task that touches the buttons, the ADC and TIM3.
 * ============================================================================ */
static void task_input(void *arg)
{
    (void)arg;
    uint32_t last = os_ticks();
    for (;;) {
        os_delay_until(&last, INPUT_MS);
        prof_begin(&prof[T_INPUT], last, os_ticks());
        fault_point(T_INPUT);

        pad_t p;
        pad_read(&p);

        /* STICKY EDGES.  Input runs twice per app step.  If it simply
         * overwrote shared_pad, a press seen on the first run would be gone
         * by the second - the app would miss it.  So edges accumulate until
         * the app takes them; levels (stick, knob, down) are just replaced. */
        __disable_irq();
        p.pressed  |= shared_pad.pressed;
        p.released |= shared_pad.released;
        shared_pad  = p;
        __enable_irq();

        uint32_t now = os_ticks();
        if (snd_req) { snd_req = 0; beep(snd_hz, snd_ms, now); }
        beep_poll(now);

        prof_end(&prof[T_INPUT]);
        health_beat(&health, T_INPUT);
    }
}

/* ============================================================================
 *  app - APP_PERIOD_MS.  Your logic runs here, at a fixed step.
 * ============================================================================ */
static void task_app(void *arg)
{
    (void)arg;
    uint32_t last = os_ticks();
    for (;;) {
        os_delay_until(&last, APP_PERIOD_MS);
        prof_begin(&prof[T_APP], last, os_ticks());
        fault_point(T_APP);

        pad_t p;
        __disable_irq();                         /* take the controls ...     */
        p = shared_pad;
        shared_pad.pressed = shared_pad.released = 0;   /* ... and the edges */
        __enable_irq();

        uint32_t t0 = os_ticks();
        os_mutex_lock(&app_lock);
        app_step(APP_PERIOD_MS, &p);             /* fixed dt: deterministic   */
        os_mutex_unlock(&app_lock);

        prof_end(&prof[T_APP]);
        health_beat(&health, T_APP);
        overrun_guard(&last, t0, APP_PERIOD_MS);
    }
}

/* ============================================================================
 *  display - ~7 Hz, low priority.  Copy what the OLED shows under app_lock
 *  (fast), and redraw only when that changed: at most once a second, or at
 *  once when the phase changes; drawn in one pass and sent 2 pages a pass in
 *  the next ones.  The drawing and the
 *  I2C transfer hold no app_lock.  Measured in Wokwi (2026-12-01): drawing
 *  every 150 ms under the lock cost ~27 % of the CPU and held the app off for
 *  up to ~40 ms.  The task still wakes every DISPLAY_MS: the health check
 *  wants its beat.
 * ============================================================================ */
static void task_display(void *arg)
{
    (void)arg;
    app_oled_t now, shown;
    memset(&shown, 0xFF, sizeof shown);
    uint32_t last = os_ticks(), drawn = last - OLED_EVERY_MS;
    int left = 0;                                /* pages drawn but not yet sent */
    for (;;) {
        os_delay_until(&last, DISPLAY_MS);
        prof_begin(&prof[T_DISPLAY], last, os_ticks());
        fault_point(T_DISPLAY);

        uint32_t t0 = os_ticks();
        memset(&now, 0, sizeof now);             /* the padding too: memcmp below */
        os_mutex_lock(&app_lock);
        app_oled_take(&now);
        os_mutex_unlock(&app_lock);

        if (left == 0 && memcmp(&now, &shown, sizeof now) != 0 &&
            (t0 - drawn >= OLED_EVERY_MS || now.phase != shown.phase)) {
            oled_clear();
            app_oled_draw(&now);
            oled_redraws++;
            shown = now;
            drawn = t0;
            left  = 1;                           /* sent from the next pass on */
        } else if (left > 0 && oled_ok) {        /* a few pages a pass: no pass overruns */
            os_mutex_lock(&bus_lock);
            int rc = oled_flush_some(OLED_PAGES_PER_PASS);
            os_mutex_unlock(&bus_lock);
            if (rc < 0) { i2c_errors++; rc = 0; }
            left = rc;
        } else if (!oled_ok) {
            left = 0;
        }

        prof_end(&prof[T_DISPLAY]);
        health_beat(&health, T_DISPLAY);
        /* No overrun guard here (app has one).  This is the lowest task but
         * health: it can starve nobody, and the guard's sleep - as long as the
         * pass took - pushed its next beat past the health check's 250 ms
         * (Wokwi, 2026-12-01: 1 check in 4 missed in a match).  A late pass
         * just skips the periods it missed and comes back within 50 ms. */
        if (os_ticks() - last >= DISPLAY_MS) { last = os_ticks() - (DISPLAY_MS - 50u); }
    }
}

/* ============================================================================
 *  telemetry - 10 Hz: one cycle of the app's frames (app.h); once a second
 *  $ASY,... for the system itself (lesson 19's $SYS, renamed - see the top):
 *      $ASY,<ms>,<idle per mille>,<switches>,<i2c err>,<oled bytes>,<feeds>,
 *           <rx bytes>,<rx errors>,<rx dropped>,<shell lines>
 *  A cycle is ~0.7-1.2 KB and 115 200 baud carries ~11.5 KB/s, so printing
 *  it waits for the UART (uart.c sleeps 1 ms while its ring is full, letting
 *  the tasks below run): the cycle rate settles where the line allows.
 * ============================================================================ */
static os_task_t *idle_task(void)
{
    for (uint32_t i = 0; i < os_task_count(); i++) {
        os_task_t *t = os_task(i);
        if (t && strcmp(t->name, "idle") == 0) { return t; }
    }
    return 0;
}

static void task_tel(void *arg)
{
    (void)arg;
    char body[120];                       /* the longest, DRN or ABL, is ~95 characters */
    uint32_t last = os_ticks(), n = 0, idle_prev = 0, t_prev = last;
    for (;;) {
        os_delay_until(&last, TEL_MS);
        prof_begin(&prof[T_TEL], last, os_ticks());
        fault_point(T_TEL);

        os_mutex_lock(&app_lock);               /* one instant, copied fast  */
        app_snapshot();
        os_mutex_unlock(&app_lock);
        int len;
        for (unsigned k = 0; (len = app_telemetry(k, body, sizeof body)) > 0; k++) {
            if (len >= (int)sizeof body) { len = (int)sizeof body - 1; }   /* truncated */
            if (!tel_quiet) { send_body(body, len); }       /* `quiet` stops it */
        }

        if (++n % 10u == 0u) {
            os_task_t *idle = idle_task();
            uint32_t now = os_ticks(), it = idle ? idle->ticks : 0;
            uint32_t permille = (now != t_prev) ? (it - idle_prev) * 1000u / (now - t_prev) : 0;
            idle_prev = it;  t_prev = now;
            /* ...,rx bytes,rx errors (FE/NE/PE/ORE),rx dropped,shell lines: sent
             * without any input, so a board that stops hearing the PC shows
             * whether bytes still reach its UART (2026-12-02). */
            const volatile uart_stats_t *u = uart_stats();
            len = snprintf(body, sizeof body, "ASY,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu",
                           (unsigned long)now, (unsigned long)permille,
                           (unsigned long)os_switches(), (unsigned long)i2c_errors,
                           (unsigned long)oled_bytes_sent(), (unsigned long)health.feeds,
                           (unsigned long)u->rx_bytes, (unsigned long)(u->rx_errors + u->rx_overruns),
                           (unsigned long)u->rx_dropped, (unsigned long)shell_lines);
            if (!tel_quiet) { send_body(body, len); }
        }

        prof_end(&prof[T_TEL]);
        health_beat(&health, T_TEL);
    }
}

/* ============================================================================
 *  health - 4 Hz, LOWEST priority on purpose.  If anything above it hogs the
 *  CPU, this task starves too, the refreshes stop, and the IWDG resets the
 *  chip.  A watchdog fed from a high-priority task would hide exactly that.
 * ============================================================================ */
static void task_health(void *arg)
{
    (void)arg;
    uint32_t last = os_ticks(), reported = 0;
    for (;;) {
        os_delay_until(&last, HEALTH_MS);
        int verdict = health_check(&health, os_ticks());

        if (verdict == HEALTH_FEED) {
            wdog_feed();
            GPIOA->ODR ^= 1u << LED_PIN;            /* only this task writes PA5 */
            if (reported) { say("health: all tasks beating again\n"); reported = 0; }
            continue;
        }
        if (health.missing != reported) {
            char names[48] = "";                    /* one line, one say()       */
            for (uint32_t i = 0; i < T_WATCHED; i++) {
                if (health.missing & (1u << i)) {
                    strncat(names, " ", sizeof names - strlen(names) - 1u);
                    strncat(names, prof[i].name, sizeof names - strlen(names) - 1u);
                }
            }
            say("health: NOT feeding the watchdog - missing:%s (IWDG resets within %u ms on silicon)\n",
                names, WDOG_TIMEOUT_MS);
            reported = health.missing;
        }
        if (verdict == HEALTH_FORCE) {
            /* Still alive 1.1 s after the last refresh.  The IWDG should have
             * reset us at 1.0 s; it did not, so there is no IWDG here - which
             * is Wokwi's documented case.  Do its job in software. */
            say("health: no IWDG reset after %u ms - no hardware watchdog here?"
                " NVIC_SystemReset()\n", FORCE_AFTER_MS);
            os_delay(50);                           /* let the UART drain        */
            board_reset();
        }
    }
}

/* ============================================================================
 *  main - bring everything up, report it, start the scheduler
 * ============================================================================ */
/* A system reset, from a task.  Tasks run on PSP (CONTROL.SPSEL = 1).  On
 * silicon the reset clears CONTROL and reloads MSP from the vector table.  In
 * Wokwi (2026-12-01) the board stopped two lines into the next boot, as if
 * Reset_Handler ran on the old task stack - which it then zeroes with .bss.
 * So go back to MSP first (main()'s old stack, idle since os_start), then
 * reset: the same on silicon, and nothing left to lose in a simulator. */
void board_reset(void)
{
    __disable_irq();
    __set_CONTROL(0);                    /* thread mode on MSP again */
    __ISB();
    __enable_irq();                      /* a reset leaves PRIMASK clear, too */
    NVIC_SystemReset();
}

/* What a reset gives on silicon, done again by hand: SysTick off, no
 * interrupt enabled or pending, every peripheral this firmware uses back at
 * its reset values.  Wokwi, 2026-12-01: after health's NVIC_SystemReset()
 * (requirement R8's fault demo) the board printed two banner lines and then
 * crawled or stopped - the core restarted, the peripherals had not.  The
 * likely one is TIM3: a note still playing leaves it counting at 1 MHz, and a
 * counting timer slows Wokwi's CPU ~800x (projects2026_arm/README.md).  On
 * silicon this changes nothing. */
static void clean_start(void)
{
    __disable_irq();
    SysTick->CTRL = 0;
    SCB->ICSR = SCB_ICSR_PENDSTCLR_Msk | SCB_ICSR_PENDSVCLR_Msk;
    NVIC->ICER[0] = 0xFFFFFFFFu;
    NVIC->ICPR[0] = 0xFFFFFFFFu;
    /* The ADC, switched off by the book (RM0490 15.3.4): calibration refuses
     * an enabled ADC, and Wokwi's ADC survived its reset enabled - "pad:
     * buttons only - ADC failed" after R8's reset (2026-12-01). */
    RCC->APBENR2 |= RCC_APBENR2_ADCEN;
    if (ADC1->CR & ADC_CR_ADSTART) {
        ADC1->CR |= ADC_CR_ADSTP;
        for (uint32_t i = 0; i < 2000u && (ADC1->CR & ADC_CR_ADSTP); i++) { }
    }
    if (ADC1->CR & ADC_CR_ADEN) {
        ADC1->CR |= ADC_CR_ADDIS;
        for (uint32_t i = 0; i < 2000u && (ADC1->CR & ADC_CR_ADEN); i++) { }
    }
    ADC1->CR = 0;                                  /* the regulator off too */
    const uint32_t io = RCC_IOPRSTR_GPIOARST | RCC_IOPRSTR_GPIOBRST | RCC_IOPRSTR_GPIOCRST
                      | RCC_IOPRSTR_GPIODRST | RCC_IOPRSTR_GPIOFRST;
    const uint32_t apb1 = RCC_APBRSTR1_TIM3RST | RCC_APBRSTR1_USART2RST | RCC_APBRSTR1_I2C1RST;
    const uint32_t apb2 = RCC_APBRSTR2_TIM14RST | RCC_APBRSTR2_ADCRST;
    RCC->IOPRSTR  |= io;    RCC->IOPRSTR  &= ~io;
    RCC->APBRSTR1 |= apb1;  RCC->APBRSTR1 &= ~apb1;
    RCC->APBRSTR2 |= apb2;  RCC->APBRSTR2 &= ~apb2;
    __enable_irq();
}

static uint32_t ctl_at_boot, sp_at_boot;

int main(void)
{
    boot_flags = wdog_reset_flags();           /* first: before anything resets */
    ctl_at_boot = __get_CONTROL();             /* (board_reset(): which stack?) */
    sp_at_boot  = (ctl_at_boot & 2u) ? __get_PSP() : __get_MSP();
    clean_start();
    uart_init(SystemCoreClock, BAUD);
    boot("\n=== SOC3050 project 20 - %s: Yandex vs Beeline vs Ucell ===\n", APP_NAME);
    boot("  reset    : %s (CSR2 0x%08lX; booted on %s, sp 0x%08lX)\n", wdog_reset_cause(boot_flags),
           (unsigned long)boot_flags, (ctl_at_boot & 2u) ? "PSP - a stale CONTROL" : "MSP",
           (unsigned long)sp_at_boot);

    int a = pad_init();
    boot("  pad      : %s\n", a == 0 ? "buttons + ADC ready" : "buttons only - ADC failed");
    pin_mode(GPIOA, LED_PIN, MODE_OUTPUT);     /* pad_init() opened GPIOA's gate */

    i2c_init();
    int o = oled_init();
    oled_ok = (uint8_t)(o == 0);
    boot("  oled     : %s\n", o == 0 ? "SSD1306 at 0x3C" : o == I2C_NACK ? "no ACK at 0x3C"
                                     : "bus timeout");

    beep_init();
    prof_init();

    /* Seed the app's RNG from things that differ between boards and runs:
     * the internal reference's noise and the knob.  In a simulator both are
     * steady, so the game repeats - which is what a test wants anyway. */
    uint32_t seed = (uint32_t)adc_read(ADC_CH_VREFINT) * 2654435761u
                  ^ (uint32_t)adc_read(ADC_CH_PA4);
    app_init(seed);

    health_init(&health, T_WATCHED, FORCE_AFTER_MS, 0);
    int w = wdog_start();
    boot("  watchdog : IWDG %u ms%s, fed by health every %u ms if all %u tasks beat\n",
           WDOG_TIMEOUT_MS, w == 0 ? "" : " (update flags stuck)", HEALTH_MS, (unsigned)T_WATCHED);
    boot("  station  : uv run tools/station/station.py [--host] - the city in 3D; type help there\n");
    boot("  you      : player 0 (the host), flying for YANDEX.  start: a match (2-3 players); test: alone\n");
    beep(660, 60, 0);

    os_task_create("input",   task_input,   0, stk_input,  W_INPUT,  PRIO_INPUT);
    os_task_create("app",     task_app,     0, stk_app,    W_APP,    PRIO_APP);
    os_task_create("telem",   task_tel,     0, stk_tel,    W_TEL,    PRIO_TEL);
    os_task_create("display", task_display, 0, stk_disp,   W_DISP,   PRIO_DISPLAY);
    os_task_create("health",  task_health,  0, stk_health, W_HEALTH, PRIO_HEALTH);
    os_task_create("shell",   task_shell,   0, stk_shell,  W_SHELL,  PRIO_SHELL);
    os_start();
}
