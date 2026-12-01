/*
 * host/sitl_shim.c - the board's pure-C half, as a DLL for host/sitl.py and
 * host/test_app.py.
 *
 * sitl.py plays the BOARD to the station when there is no simulator: it
 * loads sitl.dll (this file + app.c, which #includes arena/arena.c, + _lib's
 * oled) and calls it on the same schedule Main.c's tasks run.  So the station
 * sees the very match the firmware plays, with the same lobby and the same
 * key handling - only the RTOS, the UART and the pins are Python's.
 * Nothing here is compiled into the firmware.
 */
#include <string.h>
#include "app.h"
#include "i2c.h"
#include "oled.h"

/* ---- the platform half app.c and oled.c call --------------------------- */
static uint32_t snd_hz, snd_ms, snd_n;
void app_sound(uint32_t hz, uint32_t ms) { snd_hz = hz; snd_ms = ms; snd_n++; }

int i2c_write_read(uint8_t addr, const uint8_t *w, size_t wn, uint8_t *r, size_t rn)
{
    (void)addr; (void)w; (void)wn; (void)r; (void)rn;
    return I2C_OK;                          /* no panel                         */
}

/* ---- what Main.c's tasks do, one call each ----------------------------- */
static pad_t pins;                          /* what the board's pins would read */

void sitl_init(uint32_t seed)
{
    memset(&pins, 0, sizeof pins);
    pins.knob = 0;
    pins.adc_ok = 1;
    app_init(seed);
}

/* The board's own controls, for the tests: stick -100..100, buttons, knob */
void sitl_pins(int x, int y, int down, int knob)
{
    pins.x = (int16_t)x;
    pins.y = (int16_t)y;
    pins.down = (uint8_t)down;
    pins.knob = (int16_t)knob;
}

/* One line, as the shell hands it on: APP_LINE_* and the reply */
int sitl_line(const char *line, char *reply, size_t n) { return app_line(line, reply, n); }
const char *sitl_help(void) { return APP_HELP; }

/* input + app, every APP_PERIOD_MS */
static uint32_t clock_ms;
uint32_t app_ms(void) { return clock_ms; }
void sitl_step(void) { clock_ms += APP_PERIOD_MS; app_step(APP_PERIOD_MS, &pins); }

/* display: draw into the framebuffer (the tests read it back) */
void sitl_display(void)
{
    oled_clear();
    app_draw();
}
const uint8_t *sitl_page(int page) { return oled_page(page); }

void sitl_snapshot(void) { app_snapshot(); }
int  sitl_telemetry(unsigned k, char *body, size_t n) { return app_telemetry(k, body, n); }

/* the player table, for the tests: slot, online, name */
int sitl_player(unsigned p, char *name, size_t n)
{
    const app_player_t *pl = app_player(p);
    if (!pl) { return -1; }
    strncpy(name, pl->name, n - 1);
    name[n - 1] = 0;
    return pl->slot | (pl->online << 8);
}

/* the last tone asked for since the previous call; 0 if none */
uint32_t sitl_sound(uint32_t *ms)
{
    static uint32_t seen;
    if (snd_n == seen) { return 0; }
    seen = snd_n;
    *ms = snd_ms;
    return snd_hz;
}
