/*
 * arena.c - project 20, multiplayer: POWER STATION WARS.  See arena.h.
 *
 * The city is 256 m x 256 m: a 7 x 7 grid of blocks 24 m square with 10 m
 * streets, buildings 8-22 m tall, an open square in the middle, and three
 * plazas where the stations' towers stand, 92 m from the centre.  A tower is
 * 40 m tall; its CORE, the part a bullet can hurt, is 26-34 m up.
 *
 *   altitude bands   6, 12, 18, 24, 30 m (keys 1-5, or q / e).  Bands 1-3 are
 *                    in the streets, between the buildings; 4 and 5 above the
 *                    roofs.
 *   the gun          tilted with the up / down arrows, 22 deg down to 35 up;
 *                    40 m/s for 1.1 s (44 m); a shot every 0.45 s, 8 a
 *                    magazine, 2 s to reload.
 *   the pickups      over the centre: a heal at 12 m and at 24 m, the weapon
 *                    upgrade between them at 18 m.
 *
 * The flight model and the helpers (sine table, isqrt, decay) are app.c's,
 * copied: app.c keeps them static, and this file must not change the
 * firmware.  Pure C, integers only; the server runs it as a DLL.
 */
#include <stdio.h>
#include <string.h>
#include "arena.h"

/* ---- the drone (app.c's model, a little quicker for the bigger city) ----- */
#define A_MAX        9000          /* mm/s^2 at full tilt                   */
#define TAU_TILT_MS  120
#define DRAG         600           /* per mille per second: 15 m/s at most  */
#define YAW_Q8       (341 * 256)   /* 120 deg/s                             */
#define PITCH_Q8     (171 * 256)   /* the gun: 60 deg/s                     */
#define HDG_MASK     ((1024 << 8) - 1)
#define TURN_RAMP_MS 500
#define VZ_MAX       4000          /* mm/s: 1.5 s from band to band         */
#define DR           700           /* mm: the drone's size against walls    */

/* ---- the gun ----------------------------------------------------------- */
#define BUL_V        40000         /* mm/s                                  */
#define BUL_LIFE     1100          /* ms: 44 m                              */
#define RELOAD_MS    2000
#define MUZZLE       400
#define HIT_R        1000          /* mm: a drone's size, for a bullet      */

/* ---- the stations ------------------------------------------------------ */
#define SPAWN_OUT    14000         /* a drone appears this far from its tower, toward the centre, */
#define SPAWN_BAND   3u            /* at band 4 (24 m): above every roof                          */

/* Yandex north, Beeline south-west, Ucell south-east: 92 m out, 120 deg apart */
static const int32_t TWX[AR_TEAMS] = { 0, -79674, 79674 };
static const int32_t TWY[AR_TEAMS] = { AR_TOWER_R, -46000, -46000 };
static const int32_t FACE[AR_TEAMS] = { 512, 171, 853 };   /* compass, toward the centre */

/* the pickup points, over the centre: heal 12 m, upgrade 18 m, heal 24 m */
static const int32_t PK_Z[AR_PICKS] = { 12000, 18000, 24000 };
static const uint8_t PK_KIND[AR_PICKS] = { PK_HEAL, PK_UPGRADE, PK_HEAL };

/* ---- the keys ---------------------------------------------------------- */
enum { K_W, K_A, K_S, K_D, K_UP, K_DOWN, K_LEFT, K_RIGHT, K_FIRE, K_N };
enum { P_DANCE = 1 };
#define KEY_LIVE_MS  600u          /* a held key not renewed this long: up  */
static const char *const KEY_NAME[K_N] = { "w", "a", "s", "d", "UP", "DOWN", "LEFT", "RIGHT", "ENTER" };

/* what a drone is told to do this step: by the keys, or by a bot's mind */
typedef struct {
    int32_t fwd, right, turn, aim;  /* -100..100                              */
    int32_t band;                   /* 0-4, or -1: keep                       */
    uint8_t fire, dance;
} ctl_t;

/* ---- the bots ---------------------------------------------------------- */
enum { G_NONE, G_DRONE, G_TOWER, G_PICK };
#define BOT_GUARD_R  36000         /* an enemy this close to our tower: go  */
#define BOT_SELF_R   26000         /* an enemy this close to me: fight      */
#define BOT_FIRE_R   40000
#define BOT_HEAL_HP  55            /* at or below this, go for a heal       */
#define BOT_CLOSE_R  14000         /* an attacker on its way to a tower turns only on an enemy this close */
enum { R_ATTACK, R_GUARD };        /* a station's 1st, 2nd bot */

static arena_t s;
static ar_keys_t keys[AR_SLOTS];
static uint32_t rng;

/* ============================================================================
 *  Integer helpers (app.c's)
 * ============================================================================ */
static uint32_t rand32(void)
{
    rng ^= rng << 13;
    rng ^= rng >> 17;
    rng ^= rng << 5;
    return rng;
}

static int32_t rnd_range(int32_t lo, int32_t hi)
{
    return lo + (int32_t)(rand32() % (uint32_t)(hi - lo + 1));
}

static int32_t clampi(int32_t v, int32_t lo, int32_t hi)
{
    return v < lo ? lo : v > hi ? hi : v;
}

static int32_t absi(int32_t v) { return v < 0 ? -v : v; }

static const int16_t SIN_Q[65] = {
        0,   402,   804,  1205,  1606,  2006,  2404,  2801,  3196,
     3590,  3981,  4370,  4756,  5139,  5520,  5897,  6270,  6639,
     7005,  7366,  7723,  8076,  8423,  8765,  9102,  9434,  9760,
    10080, 10394, 10702, 11003, 11297, 11585, 11866, 12140, 12406,
    12665, 12916, 13160, 13395, 13623, 13842, 14053, 14256, 14449,
    14635, 14811, 14978, 15137, 15286, 15426, 15557, 15679, 15791,
    15893, 15986, 16069, 16143, 16207, 16261, 16305, 16340, 16364,
    16379, 16384,
};

static int32_t isin(int32_t a)                 /* 1024 to a turn -> Q14 */
{
    a &= 1023;
    int32_t q = a >> 8, r = a & 255;
    if (q & 1) { r = 256 - r; }
    int32_t i = r >> 2, f = r & 3;
    int32_t v = SIN_Q[i];
    if (f) { v += (SIN_Q[i + 1] - v) * f / 4; }
    return (q & 2) ? -v : v;
}

static int32_t icos(int32_t a) { return isin(a + 256); }

static uint32_t isqrt(uint32_t v)
{
    uint32_t r = 0, bit = 1u << 30;
    while (bit > v) { bit >>= 2; }
    while (bit) {
        if (v >= r + bit) { v -= r + bit; r = (r >> 1) + bit; }
        else              { r >>= 1; }
        bit >>= 2;
    }
    return r;
}

static int32_t decay(int32_t v, int32_t k, uint32_t dt)
{
    int32_t d = v * k * (int32_t)dt;
    return d > 0 ? (d + 999999) / 1000000 : d < 0 ? (d - 999999) / 1000000 : 0;
}

/* |(dx, dy)| in mm, through centimetres so the square fits 32 bits */
static int32_t dist2d(int32_t dx, int32_t dy)
{
    int32_t cx = dx / 10, cy = dy / 10;
    return (int32_t)isqrt((uint32_t)(cx * cx + cy * cy)) * 10;
}

/* The compass heading of (dx, dy), 1024ths of a turn: 0 = north (+y),
 * clockwise.  atan(z) ~ pi/4 z + 0.273 z (1 - z) on 0..1, within 0.3 deg. */
static int32_t compass(int32_t dx, int32_t dy)
{
    if (dx == 0 && dy == 0) { return 0; }
    int32_t ax = absi(dx), ay = absi(dy), a;
    if (ax <= ay) {
        int32_t z = (int32_t)((int64_t)ax * 4096 / ay);
        a = (128 * z + 44 * (z * (4096 - z) / 4096)) / 4096;          /* from north */
    } else {
        int32_t z = (int32_t)((int64_t)ay * 4096 / ax);
        a = 256 - (128 * z + 44 * (z * (4096 - z) / 4096)) / 4096;    /* from east  */
    }
    if (dx >= 0 && dy >= 0) { return a; }
    if (dx >= 0)            { return 512 - a; }
    if (dy < 0)             { return 512 + a; }
    return (1024 - a) & 1023;
}

/* a - b as an angle, in -512..511 */
static int32_t wrap(int32_t a) { return ((a + 512) & 1023) - 512; }

/* the elevation of a rise dz over a run, 1024ths of a turn, up + */
static int32_t elevation(int32_t dz, int32_t run) { return wrap(compass(dz, run > 1 ? run : 1)); }

/* ============================================================================
 *  Events
 * ============================================================================ */
static int16_t cm(int32_t mm) { return (int16_t)clampi(mm / 10, -32000, 32000); }

static void push_ev(uint8_t type, uint32_t a, uint32_t b, uint32_t v, int32_t x, int32_t y, int32_t z)
{
    if (s.ev_n >= AR_EV) { return; }
    ar_ev_t *e = &s.ev[s.ev_n++];
    e->type = type;
    e->a = (uint8_t)a;  e->b = (uint8_t)b;  e->v = (uint8_t)(v > 255u ? 255u : v);
    e->x = cm(x);  e->y = cm(y);  e->z = cm(z);
}

/* ============================================================================
 *  The city
 * ============================================================================ */
static int32_t rect_dist(const ar_bld_t *b, int32_t x, int32_t y)
{
    int32_t dx = x < b->x0 ? b->x0 - x : x > b->x1 ? x - b->x1 : 0;
    int32_t dy = y < b->y0 ? b->y0 - y : y > b->y1 ? y - b->y1 : 0;
    return dist2d(dx, dy);
}

static void add_bld(int32_t x0, int32_t y0, int32_t x1, int32_t y1, int32_t h)
{
    if (s.nbld >= AR_BLD) { return; }
    ar_bld_t b = { x0, y0, x1, y1, h };
    for (uint32_t t = 0; t < AR_TEAMS; t++) {      /* keep the plazas clear */
        if (rect_dist(&b, TWX[t], TWY[t]) < 13000) { return; }
    }
    if (x0 < 16000 && x1 > -16000 && y0 < 16000 && y1 > -16000) { return; }   /* the central square */
    s.bld[s.nbld++] = b;
}

/* The same city every match: its own fixed seed, not the game's. */
#define BLOCK_PITCH  34000
#define BLOCK_HALF   12000
static void build_city(void)
{
    uint32_t keep = rng;
    rng = 0xC17Bu;
    s.nbld = 0;
    for (int32_t by = -3; by <= 3; by++) {
        for (int32_t bx = -3; bx <= 3; bx++) {
            int32_t cx = bx * BLOCK_PITCH, cy = by * BLOCK_PITCH;
            int32_t x0 = cx - BLOCK_HALF, x1 = cx + BLOCK_HALF, y0 = cy - BLOCK_HALF, y1 = cy + BLOCK_HALF;
            uint32_t r = rand32() % 4u;
            if (r == 0) {                          /* one tower block          */
                int32_t in = rnd_range(0, 3) * 1000;
                add_bld(x0 + in, y0 + in, x1 - in, y1 - in, rnd_range(14, 22) * 1000);
            } else if (r == 1) {                   /* two, east and west       */
                add_bld(x0, y0, cx - 1000, y1, rnd_range(8, 22) * 1000);
                add_bld(cx + 1000, y0, x1, y1, rnd_range(8, 22) * 1000);
            } else if (r == 2) {                   /* two, north and south     */
                add_bld(x0, y0, x1, cy - 1000, rnd_range(8, 22) * 1000);
                add_bld(x0, cy + 1000, x1, y1, rnd_range(8, 22) * 1000);
            } else {                               /* four small ones          */
                add_bld(x0, y0, cx - 1000, cy - 1000, rnd_range(8, 20) * 1000);
                add_bld(cx + 1000, y0, x1, cy - 1000, rnd_range(8, 20) * 1000);
                add_bld(x0, cy + 1000, cx - 1000, y1, rnd_range(8, 20) * 1000);
                add_bld(cx + 1000, cy + 1000, x1, y1, rnd_range(8, 20) * 1000);
            }
        }
    }
    rng = keep;
}

static int in_building(int32_t x, int32_t y, int32_t z, int32_t margin)
{
    for (uint32_t i = 0; i < s.nbld; i++) {
        const ar_bld_t *b = &s.bld[i];
        if (z < b->h + margin && x > b->x0 - margin && x < b->x1 + margin
            && y > b->y0 - margin && y < b->y1 + margin) {
            return 1;
        }
    }
    return 0;
}

/* ============================================================================
 *  Drones: spawn, fly, collide
 * ============================================================================ */
static int standing(uint32_t team)
{
    return s.tw[team].active && s.tw[team].hp > 0;
}

static void keys_clear(unsigned i)
{
    memset(&keys[i], 0, sizeof keys[i]);
    keys[i].band = -1;
}

static void spawn(uint32_t i)
{
    ar_drone_t *d = &s.d[i];
    uint32_t t = d->team;
    int32_t face = FACE[t];
    /* toward the centre; a station's bots to either side of its player.
     * Their order also gives each its role. */
    static const int32_t SIDE[AR_BOTS_PER_TEAM] = { -4500, 4500 };
    int32_t side = 0, out = SPAWN_OUT;
    d->role = R_ATTACK;
    if (i >= AR_HUMANS) {
        uint32_t k = 0;
        for (uint32_t j = AR_HUMANS; j < i; j++) { k += (uint32_t)(s.d[j].used && s.d[j].team == t); }
        k %= AR_BOTS_PER_TEAM;
        side = SIDE[k];
        d->role = (uint8_t)k;                      /* R_ATTACK, R_GUARD */
    }
    d->x = TWX[t] + isin(face) * out / 16384 + icos(face) * side / 16384;
    d->y = TWY[t] + icos(face) * out / 16384 - isin(face) * side / 16384;
    d->band = SPAWN_BAND;
    d->z = AR_BAND_Z(SPAWN_BAND);
    d->vx = d->vy = d->vz = 0;
    d->a_fwd = d->a_right = 0;
    d->hdg = face << 8;
    d->pitch = 0;
    d->hp = AR_HP_DRONE;
    d->lvl = 1;
    d->ammo = AR_MAG;
    d->cool_ms = d->reload_ms = d->turn_ms = d->dance_ms = 0;
    d->shield_ms = s.phase == AP_PLAY ? AR_SHIELD_MS : 0;
    d->respawn_ms = 0;
    d->alive = 1;
    d->goal_kind = G_NONE;
    d->think_ms = 0;
    d->aligned_ms = 0;
    keys[i].band = -1;
    push_ev(AE_SPAWN, i, t, 0, d->x, d->y, d->z);
}

static void collide(ar_drone_t *d, int32_t ox, int32_t oy)
{
    for (uint32_t i = 0; i < s.nbld; i++) {
        const ar_bld_t *b = &s.bld[i];
        if (d->z >= b->h + DR) { continue; }
        int in_x = d->x > b->x0 - DR && d->x < b->x1 + DR;
        int in_y = d->y > b->y0 - DR && d->y < b->y1 + DR;
        if (!in_x || !in_y) { continue; }
        int was_x = ox > b->x0 - DR && ox < b->x1 + DR;
        int was_y = oy > b->y0 - DR && oy < b->y1 + DR;
        if (was_x && was_y) {                      /* came down onto the roof */
            d->z = b->h + DR;
            if (d->vz < 0) { d->vz = 0; }
        } else {                                   /* flew into a wall: stop  */
            if (!was_x) { d->x = ox; d->vx = 0; }
            if (!was_y) { d->y = oy; d->vy = 0; }
        }
    }
    for (uint32_t t = 0; t < AR_TEAMS; t++) {      /* the towers' legs        */
        int32_t dx = d->x - TWX[t], dy = d->y - TWY[t];
        int32_t r = AR_TOWER_BODY + DR;
        if (absi(dx) >= r || absi(dy) >= r || d->z > AR_TOWER_TOP) { continue; }
        int32_t dd = dist2d(dx, dy);
        if (dd >= r) { continue; }
        if (dd == 0) { dx = 1; dy = 0; dd = 1; }
        d->x = TWX[t] + dx * r / dd;
        d->y = TWY[t] + dy * r / dd;
        d->vx = d->vy = 0;
    }
    if (d->x >  AR_LIM) { d->x =  AR_LIM; d->vx = 0; }
    if (d->x < -AR_LIM) { d->x = -AR_LIM; d->vx = 0; }
    if (d->y >  AR_LIM) { d->y =  AR_LIM; d->vy = 0; }
    if (d->y < -AR_LIM) { d->y = -AR_LIM; d->vy = 0; }
}

static void fly(ar_drone_t *d, const ctl_t *c, uint32_t dt)
{
    int32_t dts = (int32_t)dt;
    int32_t f_cmd = c->fwd * A_MAX / 100;
    int32_t r_cmd = c->right * A_MAX / 100;
    /* app.c's ramped turn: 30 % at first, full after half a second held */
    int32_t dir = c->turn > 20 ? 1 : c->turn < -20 ? -1 : 0;
    if (dir == 0 || (d->turn_ms > 0) != (dir > 0)) { d->turn_ms = 0; }
    if (dir) {
        int32_t held = absi(d->turn_ms) + dts;
        if (held > TURN_RAMP_MS) { held = TURN_RAMP_MS; }
        d->turn_ms = (int16_t)(dir * held);
    }
    int32_t pct = 30 + 70 * absi(d->turn_ms) / TURN_RAMP_MS;
    d->hdg = (d->hdg + c->turn * pct / 100 * (YAW_Q8 / 100) * dts / 1000) & HDG_MASK;
    d->pitch = clampi(d->pitch + c->aim * (PITCH_Q8 / 100) * dts / 1000, AR_PITCH_MIN * 256, AR_PITCH_MAX * 256);

    d->a_fwd   += (f_cmd - d->a_fwd)   * dts / TAU_TILT_MS;
    d->a_right += (r_cmd - d->a_right) * dts / TAU_TILT_MS;

    int32_t h = d->hdg >> 8, sn = isin(h), cs = icos(h);
    int32_t ax = (d->a_fwd * sn + d->a_right * cs) / 16384;
    int32_t ay = (d->a_fwd * cs - d->a_right * sn) / 16384;
    d->vx += ax * dts / 1000;
    d->vy += ay * dts / 1000;
    d->vx -= decay(d->vx, DRAG, dt);
    d->vy -= decay(d->vy, DRAG, dt);
    int32_t ox = d->x, oy = d->y;
    d->x += d->vx * dts / 1000;
    d->y += d->vy * dts / 1000;
    d->vz = clampi((AR_BAND_Z(d->band) - d->z) * 2, -VZ_MAX, VZ_MAX);
    d->z += d->vz * dts / 1000;
    collide(d, ox, oy);
}

static void fire(uint32_t i)
{
    ar_drone_t *d = &s.d[i];
    ar_bul_t *b = 0;
    for (uint32_t k = 0; k < AR_BUL; k++) {
        if (!s.bul[k].live) { b = &s.bul[k]; break; }
    }
    if (!b) { return; }
    int32_t h = d->hdg >> 8, sn = isin(h), cs = icos(h);
    int32_t p = d->pitch >> 8, ps = isin(p), pc = icos(p);
    int32_t across = BUL_V * pc / 16384;           /* the level part of the speed */
    b->x  = d->x + MUZZLE * sn / 16384;
    b->y  = d->y + MUZZLE * cs / 16384;
    b->z  = d->z;
    b->vx = across * sn / 16384 + d->vx;
    b->vy = across * cs / 16384 + d->vy;
    b->vz = BUL_V * ps / 16384;
    b->life_ms = BUL_LIFE;
    b->live = 1;
    b->id = s.next_id++;
    b->team = d->team;
    b->owner = (uint8_t)i;
    b->lvl = d->lvl;
    d->ammo--;
    d->cool_ms = AR_COOL_MS;
    if (d->ammo == 0) { d->reload_ms = RELOAD_MS; }
}

/* ============================================================================
 *  The match
 * ============================================================================ */
static uint32_t count_standing(void)
{
    uint32_t n = 0;
    for (uint32_t t = 0; t < AR_TEAMS; t++) { n += (uint32_t)standing(t); }
    return n;
}

static uint32_t team_tdmg(uint32_t t)
{
    uint32_t n = 0;
    for (uint32_t i = 0; i < AR_SLOTS; i++) {
        if (s.d[i].used && s.d[i].team == t) { n += s.d[i].tdmg; }
    }
    return n;
}

/* The standing stations take places 1..n: most HP first, then most damage done. */
static void game_over(void)
{
    for (uint32_t place = 1;; place++) {
        int best = -1;
        for (uint32_t t = 0; t < AR_TEAMS; t++) {
            if (!standing(t) || s.tw[t].place) { continue; }
            if (best < 0 || s.tw[t].hp > s.tw[best].hp
                || (s.tw[t].hp == s.tw[best].hp && team_tdmg(t) > team_tdmg((uint32_t)best))) {
                best = (int)t;
            }
        }
        if (best < 0) { break; }
        s.tw[best].place = (uint8_t)place;
        if (place == 1) { s.winner = (uint8_t)best; }
    }
    s.phase = AP_OVER;
    for (uint32_t k = 0; k < AR_BUL; k++) { s.bul[k].live = 0; }
    for (uint32_t k = 0; k < AR_PICKS; k++) { s.pk[k].live = 0; }
    push_ev(AE_OVER, s.winner, 0, 0, 0, 0, 0);
}

static void tower_falls(uint32_t t, uint32_t by)
{
    uint32_t left = count_standing();              /* this one is at 0 HP: not counted */
    s.tw[t].place = (uint8_t)(left + 1u);
    s.tw[t].fall_ms = s.play_ms;
    push_ev(AE_FALL, t, by, s.tw[t].place, TWX[t], TWY[t], (AR_CORE_Z0 + AR_CORE_Z1) / 2);
    for (uint32_t i = 0; i < AR_SLOTS; i++) {      /* its drones fall with it */
        ar_drone_t *d = &s.d[i];
        if (d->used && d->team == t && d->alive) {
            d->alive = 0;
            d->hp = 0;
            d->lvl = 1;
            push_ev(AE_KILL, i, AR_NOBODY, 0, d->x, d->y, d->z);
        }
    }
    if (left <= 1u) { game_over(); }
}

static void hit_drone(uint32_t j, uint32_t by)
{
    ar_drone_t *d = &s.d[j];
    if (d->shield_ms > 0) {                        /* the shield takes it    */
        push_ev(AE_HIT, j, by, (uint32_t)d->hp, d->x, d->y, d->z);
        return;
    }
    d->hp = (int16_t)(d->hp > AR_DMG_DRONE ? d->hp - AR_DMG_DRONE : 0);
    if (s.d[by].dhits < 255u) { s.d[by].dhits++; }   /* a bot earns its turn at a station */
    if (d->hp > 0) {
        push_ev(AE_HIT, j, by, (uint32_t)d->hp, d->x, d->y, d->z);
        return;
    }
    d->alive = 0;
    d->lvl = 1;                                    /* the weapon is lost with the drone */
    d->dance_ms = 0;
    d->respawn_ms = AR_RESPAWN_MS;
    d->deaths++;
    s.d[by].kills++;
    push_ev(AE_KILL, j, by, 0, d->x, d->y, d->z);
    if (s.d[by].bot && s.d[by].alive && rand32() % 4u == 0u) {
        s.d[by].dance_ms = AR_DANCE_MS;            /* a bot sometimes celebrates */
    }
}

static void hit_tower(uint32_t t, uint32_t by, const ar_bul_t *b)
{
    ar_tower_t *w = &s.tw[t];
    int16_t dmg = (int16_t)AR_DMG_TOWER(b->lvl);
    int16_t took = (int16_t)(w->hp > dmg ? dmg : w->hp);
    w->hp = (int16_t)(w->hp - took);
    s.d[by].tdmg = (uint16_t)(s.d[by].tdmg + took);
    s.d[by].dhits = 0;                             /* back to hunting drones   */
    push_ev(AE_TOWER, t, by, (uint32_t)w->hp, b->x, b->y, b->z);
    if (w->hp == 0) { tower_falls(t, by); }
}

/* Did the bullet, moving (ox, oy) -> (b->x, b->y) this step, pass within r
 * of (px, py) in the horizontal plane?  app.c's swept test. */
static int seg_near(const ar_bul_t *b, int32_t ox, int32_t oy, int32_t px, int32_t py, int32_t r)
{
    int32_t qx = px - ox, qy = py - oy;
    if (qx > 6000 || qx < -6000 || qy > 6000 || qy < -6000) { return 0; }
    int32_t dx = b->x - ox, dy = b->y - oy;
    int32_t dd = dx * dx + dy * dy;
    int32_t pd = qx * dx + qy * dy;
    int32_t cx = qx, cy = qy;
    if (dd > 0 && pd > 0) {
        if (pd >= dd) { cx = qx - dx;  cy = qy - dy; }
        else {
            cx = qx - (int32_t)((int64_t)dx * pd / dd);
            cy = qy - (int32_t)((int64_t)dy * pd / dd);
        }
    }
    return cx * cx + cy * cy <= r * r;
}

/* The same in three dimensions: the gun tilts, so a bullet climbs or dives. */
static int seg_near3(const ar_bul_t *b, int32_t ox, int32_t oy, int32_t oz, const ar_drone_t *d, int32_t r)
{
    int64_t qx = d->x - ox, qy = d->y - oy, qz = d->z - oz;
    if (qx > 6000 || qx < -6000 || qy > 6000 || qy < -6000 || qz > 6000 || qz < -6000) { return 0; }
    int64_t dx = b->x - ox, dy = b->y - oy, dz = b->z - oz;
    int64_t dd = dx * dx + dy * dy + dz * dz;
    int64_t pd = qx * dx + qy * dy + qz * dz;
    int64_t cx = qx, cy = qy, cz = qz;
    if (dd > 0 && pd > 0) {
        if (pd >= dd) { cx = qx - dx;  cy = qy - dy;  cz = qz - dz; }
        else          { cx = qx - dx * pd / dd;  cy = qy - dy * pd / dd;  cz = qz - dz * pd / dd; }
    }
    return cx * cx + cy * cy + cz * cz <= (int64_t)r * r;
}

static void bullets(uint32_t dt)
{
    int32_t dts = (int32_t)dt;
    for (uint32_t k = 0; k < AR_BUL; k++) {
        ar_bul_t *b = &s.bul[k];
        if (!b->live) { continue; }
        int32_t ox = b->x, oy = b->y, oz = b->z;
        b->x += b->vx * dts / 1000;
        b->y += b->vy * dts / 1000;
        b->z += b->vz * dts / 1000;
        b->life_ms = (int16_t)(b->life_ms - dts);
        if (b->life_ms <= 0 || absi(b->x) > AR_LIM + 8000 || absi(b->y) > AR_LIM + 8000
            || b->z < 0 || in_building(b->x, b->y, b->z, 0)) {
            b->live = 0;
            continue;
        }
        if (s.phase != AP_PLAY) { continue; }
        for (uint32_t j = 0; j < AR_SLOTS && b->live; j++) {
            const ar_drone_t *d = &s.d[j];
            if (!d->used || !d->alive || d->team == b->team) { continue; }
            if (seg_near3(b, ox, oy, oz, d, HIT_R)) {
                b->live = 0;
                hit_drone(j, b->owner);
            }
        }
        for (uint32_t t = 0; t < AR_TEAMS && b->live && s.phase == AP_PLAY; t++) {
            if (t == b->team || !standing(t)) { continue; }
            if (b->z < AR_CORE_Z0 || b->z > AR_CORE_Z1) {
                /* below or above the core: the tower's steel stops it */
                if (b->z <= AR_TOWER_TOP && seg_near(b, ox, oy, TWX[t], TWY[t], AR_TOWER_BODY)) { b->live = 0; }
                continue;
            }
            if (seg_near(b, ox, oy, TWX[t], TWY[t], AR_TOWER_HIT)) {
                b->live = 0;
                /* a bot's shot counts on a station only once it has landed its
                 * 3 hits on drones: a stray at a drone near a tower does not */
                if (!s.d[b->owner].bot || s.d[b->owner].dhits >= AR_BOT_DRONE_HITS) { hit_tower(t, b->owner, b); }
            }
        }
    }
}

/* ---- the pickups ---------------------------------------------------------- */
static void pick_spawn(uint32_t k)
{
    s.pk[k].live = 1;
    push_ev(AE_PICKUP, k, s.pk[k].kind, 0, s.pk[k].x, s.pk[k].y, s.pk[k].z);
}

static void pickups(uint32_t dt)
{
    uint32_t heals = 0, free_heal[AR_PICKS], nfree = 0;
    for (uint32_t k = 0; k < AR_PICKS; k++) {
        if (s.pk[k].kind != PK_HEAL) { continue; }
        if (s.pk[k].live) { heals++; } else { free_heal[nfree++] = k; }
    }
    if (heals < AR_HEALS) {                        /* one every 3 s, 2 at most */
        s.heal_ms -= (int32_t)dt;
        if (s.heal_ms <= 0 && nfree) {
            pick_spawn(free_heal[rand32() % nfree]);
            s.heal_ms = AR_HEAL_MS;
        }
    } else {
        s.heal_ms = AR_HEAL_MS;
    }
    if (!s.pk[1].live) {                           /* the upgrade, every 5 s, one at a time */
        s.up_ms -= (int32_t)dt;
        if (s.up_ms <= 0) {
            pick_spawn(1);
            s.up_ms = AR_UPGRADE_MS;
        }
    }
    for (uint32_t i = 0; i < AR_SLOTS; i++) {
        ar_drone_t *d = &s.d[i];
        if (!d->used || !d->alive) { continue; }
        for (uint32_t k = 0; k < AR_PICKS; k++) {
            ar_pick_t *p = &s.pk[k];
            if (!p->live || absi(d->z - p->z) > AR_PICK_R || absi(d->x - p->x) > AR_PICK_R
                || absi(d->y - p->y) > AR_PICK_R || dist2d(d->x - p->x, d->y - p->y) > AR_PICK_R) {
                continue;
            }
            if (p->kind == PK_HEAL && d->hp < AR_HP_DRONE) {
                d->hp = (int16_t)(d->hp + AR_HEAL_HP > AR_HP_DRONE ? AR_HP_DRONE : d->hp + AR_HEAL_HP);
                p->live = 0;
                d->picks++;
                push_ev(AE_HEAL, i, k, (uint32_t)d->hp, p->x, p->y, p->z);
            } else if (p->kind == PK_UPGRADE && d->lvl < AR_LVL_MAX) {
                d->lvl++;
                p->live = 0;
                d->picks++;
                push_ev(AE_UPGRADE, i, k, d->lvl, p->x, p->y, p->z);
            }
        }
    }
}

/* ---- the stations mend themselves ------------------------------------------ */
static void regen(uint32_t dt)
{
    for (uint32_t t = 0; t < AR_TEAMS; t++) {
        ar_tower_t *w = &s.tw[t];
        if (!standing(t) || w->hp >= AR_HP_TOWER) { w->regen_ms = 0; continue; }
        w->regen_ms += (int32_t)dt;
        if (w->regen_ms >= AR_REGEN_MS) {
            w->regen_ms -= AR_REGEN_MS;
            w->hp = (int16_t)(w->hp + AR_REGEN_HP > AR_HP_TOWER ? AR_HP_TOWER : w->hp + AR_REGEN_HP);
        }
    }
}

/* ============================================================================
 *  The bots
 * ============================================================================ */
static int clear_shot(const ar_drone_t *d, int32_t tx, int32_t ty, int32_t tz)
{
    int32_t dx = tx - d->x, dy = ty - d->y, dz = tz - d->z;
    int32_t n = dist2d(dx, dy) / 2000 + 1;
    for (int32_t i = 1; i < n; i++) {
        if (in_building(d->x + dx * i / n, d->y + dy * i / n, d->z + dz * i / n, 0)) { return 0; }
    }
    return 1;
}

static void bot_think(uint32_t i)
{
    ar_drone_t *d = &s.d[i];
    const ar_tower_t *home = &s.tw[d->team];
    int32_t best = 0x7fffffff;
    int guard = d->role == R_GUARD;
    /* a guard watches a wider circle round home, and never leaves it */
    int32_t guard_r = guard ? BOT_GUARD_R * 3 / 2 : BOT_GUARD_R;
    /* Drones first: an attacker lands AR_BOT_DRONE_HITS hits on enemy drones,
     * then it has earned a turn at a station, and keeps at that tower (turning
     * only on an enemy very close) until one hit lands. */
    int tower_turn = !guard && d->dhits >= AR_BOT_DRONE_HITS;
    int focus = tower_turn && d->hp > BOT_HEAL_HP;          /* on its way to a station */
    int had_tower = d->goal_kind == G_TOWER && standing(d->goal);
    uint8_t target = d->goal;
    d->goal_kind = G_NONE;
    /* 1. an enemy near our station, or near me - a player before a bot; a bot
     *    only when it is very close (a player's hunter does not stop for bots) */
    for (uint32_t j = 0; j < AR_SLOTS; j++) {
        const ar_drone_t *e = &s.d[j];
        if (!e->used || !e->alive || e->team == d->team) { continue; }
        int32_t to_home = dist2d(e->x - home->x, e->y - home->y);
        int32_t to_me = dist2d(e->x - d->x, e->y - d->y);
        int32_t near_r = e->bot && !guard ? BOT_CLOSE_R : BOT_SELF_R;
        int32_t score = to_home < guard_r ? to_home : to_me < near_r ? to_me + 10000 : 0x7fffffff;
        if (focus) { score = to_me < BOT_CLOSE_R ? to_me : 0x7fffffff; }
        if (score != 0x7fffffff && !e->bot) { score -= 8000; }
        if (score < best) { best = score; d->goal_kind = G_DRONE; d->goal = (uint8_t)j; }
    }
    if (focus && d->goal_kind == G_NONE && had_tower) {
        d->goal_kind = G_TOWER;
        d->goal = target;
    }
    /* 2. hurt: a heal, if one is out */
    if (d->goal_kind == G_NONE && d->hp <= BOT_HEAL_HP) {
        for (uint32_t k = 0; k < AR_PICKS; k++) {
            if (s.pk[k].live && s.pk[k].kind == PK_HEAL) { d->goal_kind = G_PICK; d->goal = (uint8_t)k; break; }
        }
    }
    /* 3. hunt the PLAYERS first, anywhere */
    if (d->goal_kind == G_NONE && !guard && !tower_turn) {
        for (uint32_t j = 0; j < AR_SLOTS; j++) {
            const ar_drone_t *e = &s.d[j];
            if (!e->used || !e->alive || e->team == d->team || e->bot) { continue; }
            int32_t score = dist2d(e->x - d->x, e->y - d->y);
            if (score < best) { best = score; d->goal_kind = G_DRONE; d->goal = (uint8_t)j; }
        }
    }
    /* 4. with no player to hunt: a better weapon, when the upgrade is out and not far */
    if (d->goal_kind == G_NONE && !guard && !focus && d->lvl < AR_LVL_MAX && s.pk[1].live && dist2d(d->x, d->y) < 60000) {
        d->goal_kind = G_PICK;
        d->goal = 1;
    }
    /* 4b. ... or the enemy bots */
    if (d->goal_kind == G_NONE && !guard && !tower_turn) {
        for (uint32_t j = 0; j < AR_SLOTS; j++) {
            const ar_drone_t *e = &s.d[j];
            if (!e->used || !e->alive || e->team == d->team) { continue; }
            int32_t score = dist2d(e->x - d->x, e->y - d->y);
            if (score < best) { best = score; d->goal_kind = G_DRONE; d->goal = (uint8_t)j; }
        }
    }
    /* 5. its turn at a station (or no enemy drone up): the weakest, the
     *    nearer on a tie.  A guard stays home. */
    if (d->goal_kind == G_NONE && !guard) {
        best = 0x7fffffff;
        for (uint32_t t = 0; t < AR_TEAMS; t++) {
            if (t == d->team || !standing(t)) { continue; }
            int32_t far = dist2d(s.tw[t].x - d->x, s.tw[t].y - d->y);
            int32_t score = s.tw[t].hp * 1000 + far / 100;
            if (score < best) { best = score; d->goal_kind = G_TOWER; d->goal = (uint8_t)t; }
        }
    }
    d->aim_err = (int16_t)rnd_range(-9, 9);        /* +-3 deg: bots miss too  */
    d->think_ms = (int16_t)rnd_range(400, 650);
}

static void bot_ctl(uint32_t i, ctl_t *c, uint32_t dt)
{
    ar_drone_t *d = &s.d[i];
    if (!d->alive) { return; }
    d->think_ms = (int16_t)(d->think_ms - (int32_t)dt);
    if (s.phase != AP_PLAY) {                      /* lobby, game over: stay home */
        d->goal_kind = G_NONE;
        d->aim_err = 0;
    } else if (d->think_ms <= 0
               || (d->goal_kind == G_DRONE && !s.d[d->goal].alive)
               || (d->goal_kind == G_TOWER && !standing(d->goal))
               || (d->goal_kind == G_PICK && !s.pk[d->goal].live)) {
        bot_think(i);
    }
    int32_t tx, ty, tz, band, want, fire_ok = 0;
    if (d->goal_kind == G_DRONE) {
        const ar_drone_t *e = &s.d[d->goal];
        int32_t far = dist2d(e->x - d->x, e->y - d->y);
        int32_t lead = far * 1000 / BUL_V;          /* ms the bullet needs     */
        tx = e->x + e->vx * lead / 1000;
        ty = e->y + e->vy * lead / 1000;
        tz = e->z;
        band = clampi((e->z - 3000) / 6000, 0, 4);
        want = 12000;
        fire_ok = far < BOT_FIRE_R;
    } else if (d->goal_kind == G_TOWER) {
        tx = s.tw[d->goal].x;
        ty = s.tw[d->goal].y;
        tz = (AR_CORE_Z0 + AR_CORE_Z1) / 2;
        band = 4;                                   /* the core's height       */
        want = 22000;
        fire_ok = dist2d(tx - d->x, ty - d->y) < BOT_FIRE_R;
        for (uint32_t k = 0; k < AR_BUL && fire_ok; k++) {   /* one shot at a time: its 1 hit, not a burst */
            if (s.bul[k].live && s.bul[k].owner == i) { fire_ok = 0; }
        }
    } else if (d->goal_kind == G_PICK) {
        tx = s.pk[d->goal].x;
        ty = s.pk[d->goal].y;
        tz = s.pk[d->goal].z;
        band = clampi((tz - 3000) / 6000, 0, 4);
        want = 0;
    } else {                                        /* nothing to do: guard home */
        tx = s.tw[d->team].x * 7 / 10;
        ty = s.tw[d->team].y * 7 / 10;
        if (d->role == R_GUARD) {                   /* a guard patrols to and fro */
            int32_t a = (int32_t)((s.t_ms / 40u) & 1023u);
            tx = s.tw[d->team].x * 3 / 4 + isin(a) * 12000 / 16384;
            ty = s.tw[d->team].y * 3 / 4 + icos(a) * 12000 / 16384;
        }
        tz = AR_BAND_Z(4);
        band = 4;
        want = 0;
    }
    int32_t dist = dist2d(tx - d->x, ty - d->y);
    if (dist > 30000 && d->goal_kind != G_NONE) { band = 4; }   /* travel above the roofs */
    int32_t err = wrap(compass(tx - d->x, ty - d->y) + d->aim_err - (d->hdg >> 8));
    c->turn = clampi(err * 4, -100, 100);
    if (absi(err) < 90) {
        c->fwd = dist > want + 3000 ? 100 : dist < want - 3000 ? -60 : 0;
    }
    if ((d->goal_kind == G_NONE && dist < 4000) || (d->goal_kind == G_PICK && dist < 1500)) {
        c->fwd = 0;
    }
    /* the gun: tilt it at the target */
    int32_t pwant = clampi(elevation(tz - d->z, dist), AR_PITCH_MIN, AR_PITCH_MAX);
    int32_t perr = pwant - (d->pitch >> 8);
    c->aim = clampi(perr * 8, -100, 100);
    /* a wall ahead in the streets: climb over it */
    int32_t h = d->hdg >> 8;
    if (in_building(d->x + isin(h) * 5000 / 16384, d->y + icos(h) * 5000 / 16384, d->z, DR)) { band = 4; }
    c->band = band;
    if (s.phase == AP_PLAY && fire_ok && absi(err) < 6 && absi(perr) < 5 && clear_shot(d, tx, ty, tz)) {
        d->aligned_ms = (int16_t)(d->aligned_ms + (int32_t)dt);
        if (d->aligned_ms >= 150) { c->fire = 1; }  /* a reaction time        */
    } else {
        d->aligned_ms = 0;
    }
}

/* A player's keys -> what the drone is told to do. */
static void key_ctl(uint32_t i, ctl_t *c, uint32_t now)
{
    ar_keys_t *k = &keys[i];
    for (uint32_t b = 0; b < K_N; b++) {           /* a held key the station stopped renewing */
        if ((k->held & (1u << b)) && (int32_t)(now - k->until[b]) > 0) { k->held &= (uint16_t)~(1u << b); }
    }
#define HELD(b) ((k->held >> (b)) & 1u ? 100 : 0)
    c->fwd = HELD(K_W) - HELD(K_S);
    c->right = HELD(K_D) - HELD(K_A);
    c->turn = HELD(K_RIGHT) - HELD(K_LEFT);
    c->aim = HELD(K_UP) - HELD(K_DOWN);
    c->fire = (uint8_t)((k->held >> K_FIRE) & 1u);
#undef HELD
    int32_t band = s.d[i].band;
    if (k->band >= 0) { band = k->band; }
    band += k->dband;
    c->band = clampi(band, 0, 4);
    c->dance = (uint8_t)((k->press & P_DANCE) != 0);
    k->press = 0;
    k->band = -1;
    k->dband = 0;
}

/* ============================================================================
 *  The interface
 * ============================================================================ */
const arena_t *arena_state(void) { return &s; }
int arena_phase(void) { return s.phase; }

int arena_test_place(unsigned i, int32_t x, int32_t y, unsigned band, int32_t hdg)
{
    if (i >= AR_SLOTS || !s.d[i].used || !s.d[i].alive || band > 4u) { return -1; }
    ar_drone_t *d = &s.d[i];
    d->x = x;  d->y = y;  d->z = AR_BAND_Z(band);  d->band = (uint8_t)band;
    d->vx = d->vy = d->vz = 0;  d->a_fwd = d->a_right = 0;
    d->hdg = (hdg & 1023) << 8;
    keys[i].band = -1;
    return 0;
}

int arena_test_set(unsigned i, int hp, int lvl, int pitch)
{
    if (i >= AR_SLOTS || !s.d[i].used) { return -1; }
    ar_drone_t *d = &s.d[i];
    if (hp >= 0) { d->hp = (int16_t)clampi(hp, 1, AR_HP_DRONE); }
    if (lvl > 0) { d->lvl = (uint8_t)clampi(lvl, 1, AR_LVL_MAX); }
    if (pitch >= AR_PITCH_MIN && pitch <= AR_PITCH_MAX) { d->pitch = pitch * 256; }
    return 0;
}

int arena_test_tower(unsigned t, int hp)
{
    if (t >= AR_TEAMS) { return -1; }
    s.tw[t].hp = (int16_t)clampi(hp, 1, AR_HP_TOWER);
    s.tw[t].regen_ms = 0;
    return 0;
}

static int16_t tick(int16_t v, uint32_t dt)
{
    int32_t r = (int32_t)v - (int32_t)dt;
    return (int16_t)(r < 0 ? 0 : r);
}

static void picks_reset(void)
{
    for (uint32_t k = 0; k < AR_PICKS; k++) {
        s.pk[k].x = 0;
        s.pk[k].y = 0;
        s.pk[k].z = PK_Z[k];
        s.pk[k].kind = PK_KIND[k];
        s.pk[k].live = 0;
    }
    s.heal_ms = AR_HEAL_MS;
    s.up_ms = AR_UPGRADE_MS;
}

void arena_init(uint32_t seed)
{
    rng = seed ? seed : 0x1234567u;
    memset(&s, 0, sizeof s);
    for (uint32_t i = 0; i < AR_SLOTS; i++) { keys_clear(i); }
    build_city();
    picks_reset();
    s.phase = AP_LOBBY;
    s.winner = AR_NOBODY;
    for (uint32_t t = 0; t < AR_TEAMS; t++) {
        s.tw[t].x = TWX[t];
        s.tw[t].y = TWY[t];
        s.tw[t].hp = AR_HP_TOWER;
        s.tw[t].active = 1;
    }
}

int arena_set_slot(unsigned slot, int team, int bot)
{
    if (slot >= AR_SLOTS || team >= (int)AR_TEAMS) { return -1; }
    if (s.phase == AP_COUNT || s.phase == AP_PLAY) { return -1; }   /* not mid-match */
    if (slot < AR_HUMANS && team >= 0 && (unsigned)team != slot) { return -1; }
    if (slot < AR_HUMANS && bot) { return -1; }             /* 0-2 are the players' */
    if (slot >= AR_HUMANS && team >= 0 && !bot) { return -1; }     /* 3-8 are the bots */
    if (slot >= AR_HUMANS && team >= 0) {                   /* at most 2 helper bots a station */
        uint32_t n = 0;
        for (uint32_t j = AR_HUMANS; j < AR_SLOTS; j++) {
            n += (uint32_t)(j != slot && s.d[j].used && s.d[j].team == (unsigned)team);
        }
        if (n >= AR_BOTS_PER_TEAM) { return -1; }
    }
    ar_drone_t *d = &s.d[slot];
    keys_clear(slot);
    if (team < 0) {
        memset(d, 0, sizeof *d);
        return 0;
    }
    d->used = 1;
    d->team = (uint8_t)team;
    d->bot = (uint8_t)(bot ? 1 : 0);
    d->kills = d->deaths = d->tdmg = 0;
    d->picks = 0;
    spawn(slot);
    return 0;
}

void arena_reset(void)
{
    s.phase = AP_LOBBY;
    s.test = 0;
    s.winner = AR_NOBODY;
    s.play_ms = 0;
    for (uint32_t t = 0; t < AR_TEAMS; t++) {
        s.tw[t].hp = AR_HP_TOWER;
        s.tw[t].active = 1;
        s.tw[t].place = 0;
        s.tw[t].fall_ms = 0;
        s.tw[t].regen_ms = 0;
    }
    for (uint32_t k = 0; k < AR_BUL; k++) { s.bul[k].live = 0; }
    picks_reset();
    for (uint32_t i = 0; i < AR_SLOTS; i++) {
        if (s.d[i].used) {
            s.d[i].kills = s.d[i].deaths = s.d[i].tdmg = 0;
            s.d[i].picks = 0;
            s.d[i].dhits = 0;
            spawn(i);
        }
    }
}

/* A match: the stations with a defender (a player or a bot) are in play, and
 * there must be two.  A TEST match (for trying things out): one defender is
 * enough, no bots needed, and every tower is in play - an undefended one is
 * simply a target that mends itself. */
static int start_match(int test)
{
    if (s.phase == AP_OVER) { arena_reset(); }
    if (s.phase != AP_LOBBY) { return AR_ERR_PHASE; }
    uint32_t teams = 0;
    for (uint32_t t = 0; t < AR_TEAMS; t++) {
        uint8_t has = 0;
        for (uint32_t i = 0; i < AR_SLOTS; i++) { has |= (uint8_t)(s.d[i].used && s.d[i].team == t); }
        s.tw[t].active = (uint8_t)(has || test);
        s.tw[t].hp = AR_HP_TOWER;
        s.tw[t].place = 0;
        s.tw[t].regen_ms = 0;
        teams += has;
    }
    if (teams < (test ? 1u : 2u)) {
        for (uint32_t t = 0; t < AR_TEAMS; t++) { s.tw[t].active = 1; }
        return AR_ERR_TEAMS;
    }
    s.test = (uint8_t)(test != 0);
    s.phase = AP_COUNT;
    s.count_ms = AR_COUNT_MS;
    s.play_ms = 0;
    s.winner = AR_NOBODY;
    for (uint32_t k = 0; k < AR_BUL; k++) { s.bul[k].live = 0; }
    picks_reset();
    for (uint32_t i = 0; i < AR_SLOTS; i++) {
        if (s.d[i].used) {
            s.d[i].kills = s.d[i].deaths = s.d[i].tdmg = 0;
            s.d[i].picks = 0;
            s.d[i].dhits = 0;
            spawn(i);
        }
    }
    push_ev(AE_START, teams, test ? 1u : 0u, 0, 0, 0, 0);
    return 0;
}

int arena_start(void) { return start_match(0); }
int arena_start_test(void) { return start_match(1); }

static int hexval(char c)
{
    return c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}

/* "$KEY,<key>,<1|0>*CS" - anything else, or a bad checksum, is ignored. */
int arena_key(unsigned slot, const char *line, uint32_t now)
{
    if (slot >= AR_SLOTS || !line || line[0] != '$') { return 0; }
    const char *star = strchr(line, '*');
    if (!star || star - line > 40 || hexval(star[1]) < 0 || hexval(star[2]) < 0) { return 0; }
    uint8_t cs = 0;
    for (const char *p = line + 1; p < star; p++) { cs ^= (uint8_t)*p; }
    if (cs != (uint8_t)(hexval(star[1]) * 16 + hexval(star[2]))) { return 0; }
    if (strncmp(line + 1, "KEY,", 4) != 0) { return 0; }
    const char *k = line + 5;
    const char *comma = memchr(k, ',', (size_t)(star - k));
    if (!comma || comma + 2 != star || (comma[1] != '0' && comma[1] != '1')) { return 0; }
    size_t kl = (size_t)(comma - k);
    int down = comma[1] == '1';
    ar_keys_t *ks = &keys[slot];
    for (uint32_t b = 0; b < K_N; b++) {
        if (strlen(KEY_NAME[b]) == kl && strncmp(KEY_NAME[b], k, kl) == 0) {
            if (down) { ks->held |= (uint16_t)(1u << b);  ks->until[b] = now + KEY_LIVE_MS; }
            else      { ks->held &= (uint16_t)~(1u << b); }
            return 0;
        }
    }
    if (kl != 1 || !down) { return 0; }            /* the rest act once, when pressed */
    char ch = k[0];
    if (ch >= '1' && ch <= '5') { ks->band = (int8_t)(ch - '1'); }
    else if (ch == 'q')         { ks->dband = (int8_t)clampi(ks->dband - 1, -4, 4); }
    else if (ch == 'e')         { ks->dband = (int8_t)clampi(ks->dband + 1, -4, 4); }
    else if (ch == 't')         { ks->press |= P_DANCE; }
    else if (ch == '?')         { return AR_KEY_HELP; }
    return 0;
}

void arena_release(unsigned slot)
{
    if (slot < AR_SLOTS) { keys_clear(slot); }
}

void arena_step(uint32_t dt, uint32_t now)
{
    s.t_ms += dt;
    if (s.phase == AP_COUNT) {
        s.count_ms -= (int32_t)dt;
        if (s.count_ms <= 0) {
            s.count_ms = 0;
            s.phase = AP_PLAY;
            push_ev(AE_GO, 0, 0, 0, 0, 0, 0);
        }
    } else if (s.phase == AP_PLAY) {
        s.play_ms += dt;
    }

    for (uint32_t i = 0; i < AR_SLOTS; i++) {
        ar_drone_t *d = &s.d[i];
        if (!d->used) { continue; }
        ctl_t c;
        memset(&c, 0, sizeof c);
        c.band = -1;
        if (d->bot) { bot_ctl(i, &c, dt); }
        else        { key_ctl(i, &c, now); }

        if (!d->alive) {
            if (s.phase != AP_COUNT && standing(d->team) && d->respawn_ms > 0) {
                d->respawn_ms -= (int32_t)dt;
                if (d->respawn_ms <= 0) { spawn(i); }
            }
            continue;
        }
        if (s.phase == AP_COUNT) { continue; }      /* frozen on the pad     */
        if (c.band >= 0) { d->band = (uint8_t)c.band; }
        if (c.dance && d->dance_ms == 0) { d->dance_ms = AR_DANCE_MS; }
        if (d->dance_ms > 0) {                      /* dancing: no flying, no shooting */
            d->dance_ms = tick(d->dance_ms, dt);
            memset(&c, 0, sizeof c);
        }
        fly(d, &c, dt);
        d->cool_ms   = tick(d->cool_ms, dt);
        d->shield_ms = tick(d->shield_ms, dt);
        if (d->reload_ms > 0) {
            d->reload_ms = tick(d->reload_ms, dt);
            if (d->reload_ms == 0) { d->ammo = AR_MAG; }
        }
        if (s.phase == AP_PLAY && c.fire && d->cool_ms == 0 && d->reload_ms == 0 && d->ammo > 0) {
            fire(i);
        }
    }
    bullets(dt);
    if (s.phase == AP_PLAY) {
        pickups(dt);
        regen(dt);
        if (s.play_ms >= AR_MATCH_MS) { game_over(); }
    }
}

/* ============================================================================
 *  Telemetry
 * ============================================================================ */
static struct {
    uint8_t nd, nb, nev;
    uint8_t d[AR_SLOTS];
    uint8_t b[AR_BUL];
    ar_ev_t ev[AR_EV];
} q;

void arena_snapshot(void)
{
    q.nd = q.nb = 0;
    for (uint32_t i = 0; i < AR_SLOTS; i++) {
        if (s.d[i].used) { q.d[q.nd++] = (uint8_t)i; }
    }
    for (uint32_t k = 0; k < AR_BUL; k++) {
        if (s.bul[k].live) { q.b[q.nb++] = (uint8_t)k; }
    }
    q.nev = s.ev_n;
    memcpy(q.ev, s.ev, sizeof(ar_ev_t) * s.ev_n);
    s.ev_n = 0;
}

static const char *const EV_NAME[] = { "?", "HIT", "KILL", "TOWER", "FALL", "SPAWN", "START", "GO", "OVER", "HEAL",
                                       "UPGRADE", "PICKUP" };
#define BUL_PER_FRAME 3u

/* One cycle:  ARN, TWR x 3, PIK, DRN x drones, AEV x events, ABL x ceil(n/3), AEN.
 *   ARN,ms,phase,count_ds,play_ds,standing,winner,test
 *   TWR,team,active,hp,place
 *   PIK,live0,live1,live2,heal_ds,upgrade_ds          the pickups: heal, upgrade, heal
 *   DRN,slot,team,bot,alive,x,y,z,hdg,af,ar,hp,flags,band,respawn_ds,ammo,kills,deaths,tdmg,
 *       lvl,pitch,dance_ds,cool_cs
 *   AEV,type,a,b,v,x,y,z
 *   ABL,id,team,x,y,z,lvl[,id,team,x,y,z,lvl ...]
 *   AEN,ms
 * cm, 0.1 deg, cm/s^2; flags 2 reloading, 4 shielded, 8 dancing. */
int arena_telemetry(unsigned k, char *body, size_t n)
{
    if (k == 0) {
        return snprintf(body, n, "ARN,%lu,%u,%ld,%lu,%lu,%u,%u", (unsigned long)s.t_ms, s.phase,
                        (long)((s.count_ms + 99) / 100), (unsigned long)(s.play_ms / 100),
                        (unsigned long)count_standing(), s.winner, s.test);
    }
    k--;
    if (k < AR_TEAMS) {
        const ar_tower_t *w = &s.tw[k];
        return snprintf(body, n, "TWR,%u,%u,%d,%u", k, w->active, w->hp, w->place);
    }
    k -= AR_TEAMS;
    if (k == 0) {
        return snprintf(body, n, "PIK,%u,%u,%u,%ld,%ld", s.pk[0].live, s.pk[1].live, s.pk[2].live,
                        (long)((s.heal_ms + 99) / 100), (long)((s.up_ms + 99) / 100));
    }
    k--;
    if (k < q.nd) {
        const ar_drone_t *d = &s.d[q.d[k]];
        unsigned flags = (d->reload_ms > 0 ? 2u : 0u) | (d->shield_ms > 0 ? 4u : 0u) | (d->dance_ms > 0 ? 8u : 0u);
        return snprintf(body, n, "DRN,%u,%u,%u,%u,%d,%d,%d,%d,%d,%d,%d,%u,%u,%ld,%u,%u,%u,%u,%u,%ld,%d,%d",
                        q.d[k], d->team, d->bot, d->alive, cm(d->x), cm(d->y), cm(d->z),
                        (int)((d->hdg >> 8) * 3600 / 1024), cm(d->a_fwd), cm(d->a_right), d->hp, flags,
                        d->band, (long)((d->respawn_ms + 99) / 100), d->ammo, d->kills, d->deaths, d->tdmg,
                        d->lvl, (long)(d->pitch / 256 * 3600 / 1024), (d->dance_ms + 99) / 100, (d->cool_ms + 9) / 10);
    }
    k -= q.nd;
    if (k < q.nev) {
        const ar_ev_t *e = &q.ev[k];
        return snprintf(body, n, "AEV,%s,%u,%u,%u,%d,%d,%d", EV_NAME[e->type <= AE_PICKUP ? e->type : 0u],
                        e->a, e->b, e->v, e->x, e->y, e->z);
    }
    k -= q.nev;
    unsigned nb = (q.nb + BUL_PER_FRAME - 1u) / BUL_PER_FRAME;
    if (k < nb) {
        int len = snprintf(body, n, "ABL");
        for (unsigned i = k * BUL_PER_FRAME; i < q.nb && i < (k + 1u) * BUL_PER_FRAME; i++) {
            const ar_bul_t *b = &s.bul[q.b[i]];
            if (len < 0 || (size_t)len >= n) { break; }
            len += snprintf(body + len, n - (size_t)len, ",%u,%u,%d,%d,%d,%u", b->id, b->team, cm(b->x), cm(b->y),
                            cm(b->z), b->lvl);
        }
        return len;
    }
    if (k == nb) { return snprintf(body, n, "AEN,%lu", (unsigned long)s.t_ms); }
    return 0;
}

/* The map, for a station that has just joined:
 *   CITY,i,n,x0,y0,x1,y1,h            one per building, cm
 *   TWP,team,x,y,body,hit,z0,z1,top   one per tower, cm
 *   PKP,i,kind,x,y,z                  one per pickup point (kind 0 heal, 1 upgrade), cm */
int arena_city(unsigned k, char *body, size_t n)
{
    if (k < s.nbld) {
        const ar_bld_t *b = &s.bld[k];
        return snprintf(body, n, "CITY,%u,%u,%d,%d,%d,%d,%d", k, s.nbld, cm(b->x0), cm(b->y0), cm(b->x1), cm(b->y1),
                        cm(b->h));
    }
    k -= s.nbld;
    if (k < AR_TEAMS) {
        return snprintf(body, n, "TWP,%u,%d,%d,%d,%d,%d,%d,%d", k, cm(TWX[k]), cm(TWY[k]), cm(AR_TOWER_BODY),
                        cm(AR_TOWER_HIT), cm(AR_CORE_Z0), cm(AR_CORE_Z1), cm(AR_TOWER_TOP));
    }
    k -= AR_TEAMS;
    if (k < AR_PICKS) {
        return snprintf(body, n, "PKP,%u,%u,%d,%d,%d", k, s.pk[k].kind, cm(s.pk[k].x), cm(s.pk[k].y), cm(s.pk[k].z));
    }
    return 0;
}

/* active, hp, place, fall time (0.1 s), kills, damage to stations */
int arena_team_info(unsigned t, int32_t *out)
{
    if (t >= AR_TEAMS) { return -1; }
    uint32_t kills = 0;
    for (uint32_t i = 0; i < AR_SLOTS; i++) {
        if (s.d[i].used && s.d[i].team == t) { kills += s.d[i].kills; }
    }
    out[0] = s.tw[t].active;  out[1] = s.tw[t].hp;  out[2] = s.tw[t].place;
    out[3] = (int32_t)(s.tw[t].fall_ms / 100);  out[4] = (int32_t)kills;  out[5] = (int32_t)team_tdmg(t);
    return 0;
}

/* used, team, bot, alive, hp, kills, deaths, damage to stations, weapon level, pickups taken */
int arena_slot_info(unsigned i, int32_t *out)
{
    if (i >= AR_SLOTS) { return -1; }
    const ar_drone_t *d = &s.d[i];
    out[0] = d->used;  out[1] = d->team;  out[2] = d->bot;  out[3] = d->alive;
    out[4] = d->hp;  out[5] = d->kills;  out[6] = d->deaths;  out[7] = d->tdmg;
    out[8] = d->lvl;  out[9] = d->picks;
    return 0;
}
