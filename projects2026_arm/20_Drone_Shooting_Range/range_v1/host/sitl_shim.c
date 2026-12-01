/*
 * host/sitl_shim.c - the board's pure-C half, as a DLL for host/sitl.py.
 *
 * sitl.py plays the BOARD to the station when there is no simulator: it
 * loads sitl.dll (this file + app.c + _lib's oled, kbd, keys, mirror, proto)
 * and calls it on the same schedule Main.c's tasks run.  So the station sees
 * the very game the firmware plays, with the same key decoder ($KEY -> pad)
 * and the same OLED mirror ($FB) - only the RTOS, the UART and the pins are
 * Python's.  Nothing here is compiled into the firmware.
 */
#include <string.h>
#include "app.h"
#include "i2c.h"
#include "kbd.h"
#include "mirror.h"
#include "oled.h"

/* ---- the platform half app.c and oled.c call --------------------------- */
static uint32_t snd_hz, snd_ms, snd_n;
void app_sound(uint32_t hz, uint32_t ms) { snd_hz = hz; snd_ms = ms; snd_n++; }

int i2c_write_read(uint8_t addr, const uint8_t *w, size_t wn, uint8_t *r, size_t rn)
{
    (void)addr; (void)w; (void)wn; (void)r; (void)rn;
    return I2C_OK;                          /* no panel: the mirror is the screen */
}

/* ---- what Main.c's tasks do, one call each ----------------------------- */
static kbd_t kbd;
static pad_t pins;                          /* what the board's pins would read */

void sitl_init(uint32_t seed)
{
    kbd_init(&kbd);
    memset(&pins, 0, sizeof pins);
    pins.knob = 100;                        /* the knob at "1": band 1 until a digit */
    pins.adc_ok = 1;
    app_init(seed);
}

/* One line from the station, as the shell routes it: $KEY to the keyboard,
 * $MIRROR to the mirror.  Returns kbd's command code (KBD_HELP for '?'). */
int sitl_line(const char *line, uint32_t now)
{
    if (kbd_is_key(line)) { return kbd_frame(&kbd, line, now); }
    if (line[0] == '$') { mirror_frame(line, now); }
    return 0;
}

/* input (the pad from the keys) + app, every APP_PERIOD_MS */
void sitl_step(uint32_t now)
{
    pad_t p = pins;                         /* the "pins": nothing pressed     */
    kbd_apply(&kbd, &p, now);               /* the station's keys on top       */
    app_step(APP_PERIOD_MS, &p);
}

/* display: draw, then at most `most` $FB lines into buf (each \n-ended) */
size_t sitl_display(char *buf, size_t size, uint32_t now, int most)
{
    oled_clear();
    app_draw();
    size_t used = 0;
    for (int i = 0; i < most && size - used > MIRROR_FRAME_MAX; i++) {
        size_t n = mirror_next(buf + used, size - used, now);
        if (n == 0) { break; }
        used += n;
    }
    return used;
}

void sitl_snapshot(void) { app_snapshot(); }
int  sitl_telemetry(unsigned k, char *body, size_t n) { return app_telemetry(k, body, n); }

/* the last tone asked for since the previous call; 0 if none */
uint32_t sitl_sound(uint32_t *ms)
{
    static uint32_t seen;
    if (snd_n == seen) { return 0; }
    seen = snd_n;
    *ms = snd_ms;
    return snd_hz;
}
