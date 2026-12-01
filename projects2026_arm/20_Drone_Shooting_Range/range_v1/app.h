/*
 * app.h - THE PLUG-IN INTERFACE, project 20: the DRONE SHOOTING RANGE.
 *
 * A copy of lesson 19's template (Main.c owns the hardware, the tasks, the
 * locks and the watchdog); this app.c is the project.  It is lesson 14's
 * drone - a point mass that TILTS to travel, a = g tan(tilt), with drag -
 * flown by hand over a shooting range full of enemy drones you shoot down.
 *
 * Called from exactly four places, always under the template's app_lock
 * except app_telemetry(), which reads only the snapshot app_snapshot() took:
 *
 *   app_init()        once, before the scheduler starts
 *   app_step()        APP task, every APP_PERIOD_MS: flight, targets, bullets
 *   app_draw()        DISPLAY task, ~20 Hz: the range from above on the OLED
 *   app_snapshot()    TELEMETRY task, 10 Hz, under app_lock: copy what the
 *                     station needs, and take the events queued since
 *   app_telemetry(k)  TELEMETRY task, after the snapshot, WITHOUT the lock:
 *                     the k-th frame body of this cycle, 0 when there is no
 *                     more.  One cycle is
 *                         RNG   the player and the round
 *                         TGT   one per live target
 *                         REV   one per event (hit, ram, wave, start, over)
 *                         BUL   the live bullets - always last: it ends the cycle
 *
 * RULES (lesson 19's): no registers, no os_*(), no clock but dt_ms, all state
 * static.  No floats either: positions are integer millimetres, angles 1024
 * to a turn with a sine table - Wokwi runs this CPU several times slower than
 * silicon (lesson 13's freeze), and soft float is ~50-100 cycles an operation.
 *
 * Frame: x = east, y = north, z = up, millimetres, origin on the firing line.
 * Heading is a COMPASS heading: 0 = north, clockwise positive.
 */
#ifndef APP_H
#define APP_H

#include <stddef.h>
#include <stdint.h>
#include "pad.h"

#define APP_NAME       "range"     /* printed in the banner                  */
#define APP_PERIOD_MS  20u         /* app_step() rate: 50 Hz                 */

#define N_TGT          8u          /* enemy drone slots                      */
#define N_BUL          6u          /* bullets in flight at once              */
#define N_EV           6u          /* events kept between two telemetry cycles */

enum { ST_READY, ST_PLAY, ST_OVER };                       /* the round     */
enum { K_HOVER, K_PATROL, K_ORBIT, K_HUNTER, K_KINDS };    /* enemy drones  */
enum { E_HIT = 1, E_RAM, E_WAVE, E_START, E_OVER };        /* events        */

void app_init(uint32_t seed);
void app_step(uint32_t dt_ms, const pad_t *pad);
void app_draw(void);
void app_snapshot(void);
int  app_telemetry(unsigned k, char *body, size_t n);

/* ---- provided BY THE PLATFORM, called by the app ------------------------ */
void app_sound(uint32_t hz, uint32_t ms);     /* a tone; returns at once     */

/* ---- the state, read-only, for tests ------------------------------------ */
typedef struct {
    int32_t  x, y, z;          /* mm                                         */
    int32_t  cx, cy, zb;       /* anchor: hover point, patrol / orbit centre */
    int32_t  speed, radius;    /* mm/s; patrol half-length or orbit radius   */
    uint32_t phase;            /* angle, 1/256 of a 1024th of a turn         */
    int16_t  respawn_ms;       /* dead: time until it comes back             */
    int8_t   dir;              /* patrol: +1 east, -1 west                   */
    uint8_t  kind, alive;
} target_t;

typedef struct {
    int32_t  x, y, z;          /* mm                                         */
    int32_t  vx, vy;           /* mm/s (bullets fly level)                   */
    int16_t  life_ms;
    uint8_t  live, id;
} bullet_t;

typedef struct {               /* one event, already in telemetry units      */
    uint8_t  type, slot, kind, pts;
    int16_t  x, y, z;          /* cm                                         */
} event_t;

typedef struct {
    uint8_t  state;            /* ST_*                                       */
    uint8_t  hp, ammo, wave, band, strafe;
    int32_t  x, y, z;          /* the player, mm                             */
    int32_t  vx, vy, vz;       /* mm/s                                       */
    int32_t  hdg;              /* compass heading, Q8 of 1024ths of a turn   */
    int32_t  a_fwd, a_right;   /* actual acceleration (= the tilt), mm/s^2   */
    int16_t  cool_ms, reload_ms, invuln_ms, over_ms;
    int16_t  turn_ms;          /* how long the stick has been held to one side */
    uint32_t t_ms;             /* app time since boot                        */
    int32_t  left_ms;          /* round time left                            */
    uint32_t score, best, kills, shots;
    uint8_t  next_id;          /* bullet ids, so the station can follow one  */
    uint8_t  ev_n;
    target_t tgt[N_TGT];
    bullet_t bul[N_BUL];
    event_t  ev[N_EV];
} app_state_t;

const app_state_t *app_state(void);

/* Units the tests and the view share */
#define ROUND_MS       120000      /* a round: two minutes                   */
#define HP_START       3u
#define MAG            12u         /* rounds in a magazine                   */
#define BAND_Z(b)      (2000 + 2000 * (int32_t)(b))   /* altitude band b, mm */

#endif
