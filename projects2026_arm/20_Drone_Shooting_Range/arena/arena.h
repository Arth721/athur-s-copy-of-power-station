/*
 * arena.h - project 20, multiplayer: POWER STATION WARS.
 *
 * Three power stations - Yandex, Beeline and Ucell - stand on tall towers
 * above a modern city.  Each is defended by at most one human player and
 * 0 to 2 bots, placed by the administrator in the lobby - so a station nobody
 * joined can still play, flown by bots alone.  Every drone
 * flies like the range's (lesson 14's model: tilt to travel, drag, altitude
 * bands), and its gun can be tilted up and down to aim.
 *
 *   a drone          100 HP; a hit costs it 15, whatever the shooter's weapon.
 *                    Shot down, it comes back at its station 2 s later - while
 *                    its station still stands - with its weapon back at level 1.
 *   a weapon         level 1 at the start.  An UPGRADE appears at the centre of
 *                    the city every 5 s (one at a time): pick it up for level 2,
 *                    again for level 3.  A hit on a station's core costs it
 *                    10 / 15 / 20 HP at level 1 / 2 / 3.
 *   a heal           every 3 s one appears, at most 2 at once, at the two heal
 *                    points over the centre (the only points equally far from
 *                    every station): +40 HP to the drone that takes it.
 *   a station        100 HP, and it mends itself: +5 HP every 1.5 s.  At 0 it
 *                    falls: its team is out, and its drones fall with it.
 *   the winner       the last station standing.  (After 10 minutes, the
 *                    standing stations are ranked by their HP.)
 *
 * ONE set of rules, two hosts:
 *   the BOARD     ../app.c #includes arena.c: the STM32C031 in Wokwi runs the
 *                 match, and station.py draws it (and relays a 2nd laptop:
 *                 station.py --host).  This is the course's route.
 *   the PC        arena/server.py compiles it into a DLL - the old LAN server,
 *                 kept for arena/test_arena.py and for trying rules quickly.
 * So it is sized for the board: 12 KB of RAM in all, ~2 KB for this.  Integers
 * only - mm, 1024ths of a turn, a sine table - all state static, the pools
 * small (AR_BUL, AR_EV), the drone packed into int16s where the range allows,
 * and the city kept as 49 blocks of 5 bytes, not as 140 boxes.
 *
 * Slots: 0, 1, 2 are the human players of station 0, 1, 2 (slot = team);
 * 3-8 are the bots, each on any team, at most AR_BOTS_PER_TEAM a team.
 * BOTS hunt drones first, players before bots: an attacking bot lands 3 hits
 * on enemy drones, then goes for 1 hit on a station, and so on.  Frame: x east, y north, z up, mm,
 * origin in the middle of the city.  Headings are compass headings; the gun's
 * pitch is up from level, both in 1024ths of a turn.
 *
 * KEYS (the station sends $KEY,<key>,<1|0>*CS; arena_key() reads them):
 *   w a s d   fly: forward, left, back, right      arrows  aim: turn / gun up-down
 *   Space     fire (hold)                          1-5     altitude 6-30 m
 *   q e       one altitude band down / up          t       dance (the lezginka)
 *   ?         the server prints the help
 */
#ifndef ARENA_H
#define ARENA_H

#include <stddef.h>
#include <stdint.h>

#define AR_TEAMS       3u
#define AR_HUMANS      3u          /* slots 0-2: slot n is station n's player */
#ifndef AR_BOTS_PER_TEAM
#define AR_BOTS_PER_TEAM 2u        /* 0-2 bots a station; the board builds with 0 (app.c) */
#endif
#define AR_BOT_DRONE_HITS 3u       /* a bot's hits on drones before it goes for a station */
#define AR_MAX_BOTS    (AR_TEAMS * AR_BOTS_PER_TEAM)   /* slots 3-8           */
#define AR_SLOTS       (AR_HUMANS + AR_MAX_BOTS)
#ifndef AR_BUL
#define AR_BUL         24u         /* bullets in flight, all drones (8 drones x ~2.4) */
#endif
#ifndef AR_EV
#define AR_EV          12u         /* events between two telemetry cycles   */
#endif
#define AR_BLOCKS      49u         /* the city: 7 x 7 blocks, 1-4 buildings each */
#define AR_KEYS        9u          /* held keys: w a s d, 4 arrows, Space   */
#define AR_PICKS       3u          /* pickup points: heal, upgrade, heal    */
#define AR_NOBODY      255u

/* The rules, in one place */
#define AR_HP_TOWER    100
#define AR_HP_DRONE    100
#define AR_DMG_DRONE   15          /* a hit on a drone, any weapon level    */
#define AR_DMG_TOWER(l) (5 + 5 * (int32_t)(l))   /* level 1, 2, 3: 10, 15, 20 */
#define AR_LVL_MAX     3u
#define AR_REGEN_HP    5           /* a station mends this much ...         */
#define AR_REGEN_MS    1500        /* ... this often                        */
#define AR_HEAL_HP     40
#define AR_HEAL_MS     3000        /* a heal appears this often ...         */
#define AR_HEALS       2u          /* ... while fewer than this are out     */
#define AR_UPGRADE_MS  5000        /* an upgrade appears this often (one at a time) */
#define AR_PICK_R      2500        /* mm: how close a drone must come, across and up */
#define AR_RESPAWN_MS  2000
#define AR_SHIELD_MS   1500        /* after a respawn: no spawn-killing     */
#define AR_DANCE_MS    2600        /* t: transform, dance, transform back   */
#define AR_COUNT_MS    3000        /* 3, 2, 1, GO                           */
#define AR_MATCH_MS    600000      /* 10 minutes at most                    */
#define AR_MAG         8u          /* rounds a magazine                     */
#define AR_COOL_MS     450         /* after each shot, before the next      */

enum { AP_LOBBY, AP_COUNT, AP_PLAY, AP_OVER };
enum { AE_HIT = 1, AE_KILL, AE_TOWER, AE_FALL, AE_SPAWN, AE_START, AE_GO, AE_OVER, AE_HEAL, AE_UPGRADE,
       AE_PICKUP };
enum { PK_HEAL, PK_UPGRADE };

/* ---- what the server calls -------------------------------------------- */
void arena_init(uint32_t seed);              /* the city, and an empty lobby  */
int  arena_set_slot(unsigned slot, int team, int bot);   /* team -1 = empty   */
int  arena_start(void);                      /* lobby -> countdown; <0: why not */
int  arena_start_test(void);                 /* the same, for testing: one player is enough, no
                                                bots needed, and every tower is a target */
void arena_reset(void);                      /* back to the lobby, slots kept */
int  arena_key(unsigned slot, const char *line, uint32_t now_ms);   /* $KEY; 3 = '?' */
void arena_release(unsigned slot);           /* the player left: let go of keys */
void arena_step(uint32_t dt_ms, uint32_t now_ms);
void arena_snapshot(void);                   /* take the events for this cycle */
int  arena_telemetry(unsigned k, char *body, size_t n);   /* 0: cycle done  */
unsigned arena_frames(void);                 /* frames this cycle, after arena_snapshot() */
int  arena_city(unsigned k, char *body, size_t n);        /* the map frames */
int  arena_team_info(unsigned team, int32_t *out);       /* 6 values       */
int  arena_slot_info(unsigned slot, int32_t *out);       /* 10 values      */
/* The board's own controls for a player's drone (joystick, buttons, knob),
 * added to the keys: fwd/right/turn/aim -100..100, fire 0/1, band 0-4 or -1. */
void arena_pad(unsigned slot, int fwd, int right, int turn, int aim, int fire, int band);
int  arena_phase(void);                       /* AP_*                         */

#define AR_KEY_HELP    3           /* arena_key(): the player pressed ?     */
#define AR_KEY_BAD     (-1)        /* arena_key(): not a well-formed $KEY frame (counted) */

/* For the tests only (arena/test_arena.py): put a live drone somewhere, at a
 * band, facing a compass heading in 1024ths of a turn; set a drone's HP and
 * weapon level; a station's HP. */
int  arena_test_place(unsigned slot, int32_t x, int32_t y, unsigned band, int32_t hdg);
int  arena_test_set(unsigned slot, int hp, int lvl, int pitch);
int  arena_test_tower(unsigned team, int hp);

/* arena_start() refusals */
#define AR_ERR_PHASE   -1          /* not in the lobby                      */
#define AR_ERR_TEAMS   -2          /* fewer than two stations have a defender (a test: none) */

/* ---- the state, read-only, for tests ---------------------------------- */
typedef struct {
    int32_t  x0, y0, x1, y1, h;     /* mm: footprint and roof height          */
} ar_bld_t;

typedef struct {
    int32_t  x, y;                  /* mm: the tower's axis                   */
    int16_t  hp;
    uint8_t  active;                /* has a defender: in this match          */
    uint8_t  place;                 /* 0 = standing; 1..3 its final place     */
    uint32_t fall_ms;               /* match time when it fell                */
    int32_t  regen_ms;              /* time towards the next +5 HP            */
} ar_tower_t;

typedef struct {                    /* the city: one block of 1-4 buildings  */
    uint8_t  kind;                  /* bits 0-1 layout, 2-3 inset (m), 4-7 which buildings stand */
    uint8_t  h[4];                  /* roof heights, m                        */
} ar_blk_t;

typedef struct {                    /* a human player's keys (slots 0-2 only) */
    uint16_t held;                  /* K_* bits held down                     */
    uint32_t until[AR_KEYS];        /* ... each until then, unless renewed    */
    uint8_t  press;                 /* P_* one-shot presses since the last step */
    int8_t   band;                  /* a digit pressed: 0-4; -1 none          */
    int8_t   dband;                 /* q / e presses since the last step: -n..+n */
} ar_keys_t;

typedef struct {                    /* packed for the board's RAM: 64 bytes */
    uint8_t  used, team, bot, alive, band, ammo, lvl;
    uint8_t  picks;                 /* pickups taken this match               */
    uint8_t  dhits;                 /* a bot's hits on drones since its last on a station */
    uint8_t  role;                  /* a bot's mind: 0 attacker, 1 guard      */
    uint8_t  goal_kind, goal;
    int16_t  hp;
    int16_t  vx, vy, vz;            /* mm/s: 15 m/s at most (drag)            */
    int32_t  x, y, z;               /* mm                                     */
    int32_t  hdg;                   /* compass, Q8 of 1024ths of a turn       */
    int16_t  pitch;                 /* the gun, Q8 of 1024ths of a turn, up + */
    int16_t  a_fwd, a_right;        /* mm/s^2: the tilt, 9000 at most         */
    int16_t  cool_ms, reload_ms, shield_ms, turn_ms, dance_ms, respawn_ms;
    uint16_t kills, deaths, tdmg;   /* tdmg: HP taken off enemy stations      */
    int16_t  think_ms, aligned_ms, aim_err;
} ar_drone_t;

typedef struct {
    int32_t  x, y, z;               /* mm                                     */
    int16_t  vx, vy, vz;            /* cm/s (55 m/s at most: gun + drone)     */
    int16_t  life_ms;
    uint8_t  live, id, team, owner, lvl;
} ar_bul_t;

typedef struct {
    int32_t  x, y, z;
    uint8_t  kind, live;
} ar_pick_t;

typedef struct {
    uint8_t  type, a, b, v;
    int16_t  x, y, z;               /* cm                                     */
} ar_ev_t;

typedef struct {
    uint8_t    phase, winner, nbld, ev_n, next_id;
    uint8_t    test;                /* a test match: every tower in play, defended or not */
    int32_t    count_ms, heal_ms, up_ms;   /* heal_ms, up_ms: to the next pickup */
    uint32_t   t_ms, play_ms;
    ar_tower_t tw[AR_TEAMS];
    ar_drone_t d[AR_SLOTS];
    ar_bul_t   bul[AR_BUL];
    ar_blk_t   blk[AR_BLOCKS];
    ar_pick_t  pk[AR_PICKS];
    ar_ev_t    ev[AR_EV];
} arena_t;

const arena_t *arena_state(void);
int  arena_bld(unsigned i, ar_bld_t *out);   /* building i of s.nbld; 0 if none */

/* Geometry the view and the tests share (mm) */
#define AR_LIM         128000      /* the city's edge, every side: 256 m across */
#define AR_TOWER_R     92000       /* the towers stand this far from the centre */
#define AR_BAND_Z(b)   (6000 + 6000 * (int32_t)(b))   /* 6, 12, 18, 24, 30 m */
#define AR_TOWER_BODY  2500        /* the tower's solid radius              */
#define AR_TOWER_HIT   3500        /* a bullet this close to its axis ...   */
#define AR_CORE_Z0     26000       /* ... between these heights hits the core */
#define AR_CORE_Z1     34000
#define AR_TOWER_TOP   40000
#define AR_PITCH_MIN   (-64)       /* the gun: 22.5 deg down ...            */
#define AR_PITCH_MAX   100         /* ... to 35 deg up, 1024ths of a turn   */

#endif
