/*
 * app.h - THE PLUG-IN INTERFACE, project 20: POWER STATION WARS on the board.
 *
 * Lesson 19's template (Main.c owns the hardware, the tasks, the locks and
 * the watchdog); this app.c is the project.  The match - three power stations
 * on towers above a city, drones, bots, pickups - is arena/arena.c, which
 * app.c #includes, so the board plays by exactly the rules arena/test_arena.py
 * checks.  app.c adds what a server used to: the LOBBY.
 *
 *   three players player 0 is whoever sits at the board: the station plugged
 *                 into Wokwi (its keys), and the board's own joystick, button
 *                 A and knob.  Player 0 is also the ADMINISTRATOR.
 *                 Players 1 and 2 are two more laptops on the same network.
 *                 They reach the board through player 0's station
 *                 (station.py --host), which puts "@1 " or "@2 " in front of
 *                 everything each sends.
 *   bots          none on the board (AR_BOTS_PER_TEAM 0, app.c; 2026-12-01).
 *                 arena.c keeps them for the PC (test_arena.py, server.py).
 *   the stations  Yandex, Beeline, Ucell: a player takes one with `team`.
 *
 * Called from:
 *   app_init()        once, before the scheduler starts
 *   app_step()        APP task, every APP_PERIOD_MS, under app_lock
 *   app_line()        SHELL task, for each line the system shell did not
 *                     take, under app_lock: $KEY frames and lobby commands
 *   app_oled_take()   DISPLAY task, under app_lock: copy what the OLED shows
 *   app_oled_draw()   DISPLAY task, WITHOUT the lock: draw that copy (slow)
 *   app_snapshot()    TELEMETRY task, under app_lock: fix this cycle's content
 *   app_telemetry(k)  TELEMETRY task, WITHOUT the lock: the k-th frame body
 *                     of this cycle, 0 when there is no more.  One cycle is
 *                       ARN TWR PIK DRN AEV ABL AEN - the match (arena.h),
 *                       then the roster (PLY PLR LOB RES: when it changes,
 *                       else every 2 s) and the map (CITY TWP PKP, round and
 *                       round: 3 a cycle in the lobby, 1 every 3rd in a match).
 *
 * RULES (lesson 19's): no registers, no os_*(), no clock but dt_ms, all state
 * static, integers only - Wokwi runs this CPU several times slower than
 * silicon, and soft float costs ~50-100 cycles an operation.
 */
#ifndef APP_H
#define APP_H

#include <stddef.h>
#include <stdint.h>
#include "pad.h"

#define APP_NAME       "Power Station Wars"   /* printed in the banner       */
#define APP_PERIOD_MS  20u         /* app_step() rate: 50 Hz                 */
#define APP_PLAYERS    3u          /* player 0 at the board, players 1 and 2 via --host */

void app_init(uint32_t seed);
void app_step(uint32_t dt_ms, const pad_t *pad);
/* What the OLED shows, copied in one go (memcmp'd to skip a redraw). */
typedef struct {
    uint8_t  phase, test, winner, count;
    uint16_t left;                       /* s left in the match */
    int8_t   hp[3], holder[3];           /* hp -1: "--"; holder -1: nobody */
    uint8_t  bots[3];
    uint8_t  me, me_hp, ammo, lvl, alt_m;   /* me: 0 watching, 1 shot down, 2 reloading, 3 flying */
    uint8_t  p2, p3;                     /* players 1, 2 online */
} app_oled_t;
void app_oled_take(app_oled_t *o);
void app_oled_draw(const app_oled_t *o);
uint32_t app_bad_frames(void);           /* damaged or unknown $ lines received (stats) */
void app_draw(void);                     /* both at once (the host tests) */
void app_snapshot(void);
int  app_telemetry(unsigned k, char *body, size_t n);

/* One line from the station.  Returns APP_LINE_NO if it is not the app's
 * (the shell then says so), APP_LINE_OK if handled - with a reply in `reply`
 * when reply[0] != 0 - or APP_LINE_HELP when the shell should print APP_HELP. */
enum { APP_LINE_NO = 0, APP_LINE_OK, APP_LINE_HELP };
int  app_line(const char *line, char *reply, size_t n);

#define APP_HELP \
    "game: name <you>  team <yandex|beeline|ucell>  who  help\n" \
    "host (player 0) only: start  test  reset\n" \
    "keys: W A S D fly, arrows turn / tilt the gun, Enter fire, 1-5 Q E altitude, T dance\n" \
    "board: joystick fly + turn, A fire, knob altitude\n" \
    "system: stats health scan hang/spin <task> reboot quiet loud\n"

/* ---- provided BY THE PLATFORM, called by the app ------------------------ */
void app_sound(uint32_t hz, uint32_t ms);     /* a tone; returns at once     */
uint32_t app_ms(void);                        /* a ms clock (R4's measurement) */

/* R4 on the board: a $KEY line in -> the first DRN that shows it, written out.
 * max, average and count since the last call with clear = 1 (`stats`). */
void app_key_latency(uint32_t *max_ms, uint32_t *avg_ms, uint32_t *n, int clear);

/* ---- for the host tests ------------------------------------------------- */
typedef struct {
    uint8_t slot;                  /* 0-2 the station flown; 255 watching    */
    uint8_t online;
    char    name[13];
} app_player_t;
const app_player_t *app_player(unsigned p);

#endif
