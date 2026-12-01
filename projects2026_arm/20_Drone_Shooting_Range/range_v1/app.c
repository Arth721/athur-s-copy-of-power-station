/*
 * app.c - project 20: the DRONE SHOOTING RANGE.  See app.h for the contract.
 *
 * You fly lesson 14's drone over a range 80 m wide and 52 m deep.  Enemy
 * drones appear downrange at five altitude bands; shoot them down before the
 * two-minute clock runs out.  Every 8 kills is a new wave: more drones, faster
 * ones, and from wave 3 HUNTERS that fly at you - one that reaches you costs
 * a life.
 *
 *   stick up/down   tilt forward/back: a = g tan(tilt), so the drone TRAVELS
 *   stick left/right   turn (30 % rate at first, 120 deg/s once held 0.5 s)
 *                   - or slide sideways in STRAFE mode
 *   SEL  (s)        TURN <-> STRAFE
 *   knob (1-5)      the altitude band: 2, 4, 6, 8 or 10 m.  Bullets fly level,
 *                   so you must be at a target's band to hit it.
 *   A    (a)        start a round; hold to fire (12 rounds, then a reload)
 *   B    (b)        restart the round
 *
 * The flight model is lesson 14's, cut down to what a pilot feels: the
 * commanded tilt is reached through a first-order lag (tau 120 ms, lesson 13's
 * attitude loop as a lag), drag 0.7 /s, so full stick (6 m/s^2, ~31 deg) tops
 * out near 8.6 m/s.  Altitude is held by a P loop on the chosen band.
 *
 * Integers only.  Positions are millimetres in int32, so the range (+-40 m)
 * and a bullet's flight fit with room to spare; angles are 1024 to a turn and
 * go through a 65-entry quarter-wave sine table (Q14).  Two places need more
 * than 32 bits and say so: the bullet's closest approach (int64) and the
 * hunter's distance (computed in centimetres so the square fits).
 *
 * Pure C: host/test_app.c compiles this exact file with the PC's gcc.
 */
#include <stdio.h>
#include "oled.h"
#include "app.h"

/* ---- the range -------------------------------------------------------- */
#define X_LIM        40000         /* mm: the fence, east and west          */
#define Y_MIN       -12000         /* mm: behind the firing line            */
#define Y_MAX        40000         /* mm: the far fence                     */
#define PAD_Y        -6000         /* mm: where a round starts              */
#define SPAWN_X      34000         /* targets appear inside +-34 m ...      */
#define SPAWN_Y0     10000         /* ... and 10-36 m downrange             */
#define SPAWN_Y1     36000

/* ---- the drone (lesson 14's model, integer) ---------------------------- */
#define A_MAX        6000          /* mm/s^2 at full stick: tan(31 deg) g   */
#define TAU_TILT_MS  120           /* the attitude loop, as a lag           */
#define DRAG         700           /* per mille per second: 0.7 /s          */
#define YAW_Q8       (341 * 256)   /* 120 deg/s, in Q8 1024ths of a turn    */
#define HDG_MASK     ((1024 << 8) - 1)
#define TURN_RAMP_MS 500           /* full turn rate after this long held   */
#define VZ_MAX       3000          /* mm/s climb or sink                    */

/* ---- the gun ----------------------------------------------------------- */
#define BUL_V        30000         /* mm/s muzzle speed                     */
#define BUL_LIFE     900           /* ms: 27 m of range                     */
#define COOL_MS      160           /* ms between rounds: 6 a second         */
#define RELOAD_MS    1200
#define MUZZLE       400           /* mm ahead of the centre                */
#define HIT_R        900           /* mm: a target's size, generously       */

/* ---- the enemy --------------------------------------------------------- */
#define RAM_R        1300          /* mm: a hunter this close hits you      */
#define INVULN_MS    1500          /* after a hit, a moment to get away     */
#define RESPAWN_MS   1500
#define KILLS_PER_WAVE 8u
#define OVER_LOCK_MS 1500          /* GAME OVER ignores buttons this long   */

static const uint8_t PTS[K_KINDS] = { 10, 20, 30, 50 };

static app_state_t s;
static uint32_t    rng;            /* xorshift32 - never 0                  */

/* ============================================================================
 *  Integer helpers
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

/* sin(i * 90 deg / 64) * 16384 */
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

/* sin of a (1024 to a turn), Q14.  The table holds a quarter wave every
 * 4 units; the other three quarters are mirror images, and in between it
 * interpolates - worst error ~0.0003, far below anything drawn. */
static int32_t isin(int32_t a)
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

/* v * k_permille_per_s * dt, rounded AWAY from zero: plain division would
 * leave every speed under ~70 mm/s undamped forever (lesson 19's trap). */
static int32_t decay(int32_t v, int32_t k, uint32_t dt)
{
    int32_t d = v * k * (int32_t)dt;
    return d > 0 ? (d + 999999) / 1000000 : d < 0 ? (d - 999999) / 1000000 : 0;
}

/* ============================================================================
 *  Events: queued here, taken by app_snapshot(), sent as $REV
 * ============================================================================ */
static int16_t cm(int32_t mm) { return (int16_t)clampi(mm / 10, -32000, 32000); }

static void push_ev(uint8_t type, uint8_t slot, uint8_t kind, uint32_t pts,
                    int32_t x, int32_t y, int32_t z)
{
    if (s.ev_n >= N_EV) { return; }          /* lost: an explosion not drawn */
    event_t *e = &s.ev[s.ev_n++];
    e->type = type;  e->slot = slot;  e->kind = kind;
    e->pts  = (uint8_t)(pts > 255u ? 255u : pts);
    e->x = cm(x);  e->y = cm(y);  e->z = cm(z);
}

/* ============================================================================
 *  The enemy
 * ============================================================================ */
static uint32_t hunters(void)
{
    uint32_t n = 0;
    for (uint32_t i = 0; i < N_TGT; i++) {
        n += (s.tgt[i].alive && s.tgt[i].kind == K_HUNTER);
    }
    return n;
}

static uint8_t pick_kind(void)
{
    uint32_t r = rand32() % 100u;
    if (s.wave <= 1) { return r < 60 ? K_HOVER : K_PATROL; }
    if (s.wave == 2) { return r < 35 ? K_HOVER : r < 70 ? K_PATROL : K_ORBIT; }
    uint8_t k = r < 25 ? K_HOVER : r < 55 ? K_PATROL : r < 80 ? K_ORBIT : K_HUNTER;
    if (k == K_HUNTER && hunters() >= 2u) { k = K_ORBIT; }
    return k;
}

/* Speeds grow 15 % a wave, up to wave 8. */
static int32_t scaled(int32_t base)
{
    int32_t w = s.wave > 8 ? 8 : (int32_t)s.wave;
    return base * (85 + 15 * w) / 100;
}

static void move_target(target_t *t, uint32_t dt)
{
    int32_t dts = (int32_t)dt;
    switch (t->kind) {
    case K_HOVER:                                /* bobs 0.3 m, every 2 s     */
        t->phase += 131072u * dt / 1000u;
        t->x = t->cx;  t->y = t->cy;
        t->z = t->zb + isin((int32_t)(t->phase >> 8)) * 300 / 16384;
        break;
    case K_PATROL:                               /* east-west across the range */
        t->x += t->dir * t->speed * dts / 1000;
        if (t->x > t->cx + t->radius) { t->x = t->cx + t->radius; t->dir = -1; }
        if (t->x < t->cx - t->radius) { t->x = t->cx - t->radius; t->dir = 1; }
        t->phase += 98304u * dt / 1000u;
        t->y = t->cy;
        t->z = t->zb + isin((int32_t)(t->phase >> 8)) * 150 / 16384;
        break;
    case K_ORBIT: {                              /* angular rate = v / r      */
        uint32_t w = (uint32_t)t->speed * 163u / (uint32_t)t->radius;   /* 1024ths/s */
        t->phase += w * 256u * dt / 1000u;
        int32_t a = (int32_t)(t->phase >> 8);
        t->x = t->cx + icos(a) * t->radius / 16384;
        t->y = t->cy + isin(a) * t->radius / 16384;
        t->z = t->zb;
        break; }
    case K_HUNTER: {                             /* straight at the player    */
        int32_t dx = s.x - t->x, dy = s.y - t->y;
        int32_t dcx = dx / 10, dcy = dy / 10;    /* cm: the square fits int32 */
        int32_t d = (int32_t)isqrt((uint32_t)(dcx * dcx + dcy * dcy)) * 10;
        int32_t step = t->speed * dts / 1000;
        if (d > step && d > 0) {
            t->x += dx * step / d;
            t->y += dy * step / d;
        } else {
            t->x = s.x;  t->y = s.y;
        }
        int32_t sz = 1200 * dts / 1000;          /* and to the player's height */
        t->z += clampi(s.z - t->z, -sz, sz);
        break; }
    default:
        break;
    }
}

static void spawn(target_t *t)
{
    t->kind  = pick_kind();
    t->dir   = (rand32() & 1u) ? 1 : -1;
    t->phase = rand32() & 0x3FFFFu;
    t->zb    = BAND_Z(rand32() % 5u);
    t->radius = 0;
    t->speed  = 0;
    for (int tries = 0; tries < 8; tries++) {    /* not on top of the player  */
        t->cx = rnd_range(-SPAWN_X, SPAWN_X);
        t->cy = rnd_range(SPAWN_Y0, SPAWN_Y1);
        int32_t dx = (t->cx - s.x) / 10, dy = (t->cy - s.y) / 10;
        if (dx * dx + dy * dy >= 1500 * 1500) { break; }
    }
    switch (t->kind) {
    case K_PATROL:
        t->radius = rnd_range(4000, 9000);
        t->cx = clampi(t->cx, -38000 + t->radius, 38000 - t->radius);
        t->speed = scaled(2500);
        break;
    case K_ORBIT:
        t->radius = rnd_range(3500, 6000);
        t->cx = clampi(t->cx, -38000 + t->radius, 38000 - t->radius);
        t->cy = clampi(t->cy, 8000 + t->radius, 38000 - t->radius);
        t->speed = scaled(3000);
        break;
    case K_HUNTER:
        t->cy = SPAWN_Y1;                        /* from the far end          */
        t->speed = scaled(2600);
        break;
    default:
        break;
    }
    t->x = t->cx;  t->y = t->cy;  t->z = t->zb;
    move_target(t, 0);                           /* place it on its path      */
    t->alive = 1;
}

/* ============================================================================
 *  The round
 * ============================================================================ */
static void end_round(void)
{
    s.state = ST_OVER;
    s.over_ms = 0;
    if (s.score > s.best) { s.best = s.score; }
    push_ev(E_OVER, 0, 0, s.kills, s.x, s.y, s.z);
    app_sound(330, 600);
}

static void start_round(void)
{
    s.state = ST_PLAY;
    s.hp = HP_START;  s.ammo = MAG;  s.wave = 1;
    s.score = s.kills = s.shots = 0;
    s.left_ms = ROUND_MS;
    s.cool_ms = s.reload_ms = s.invuln_ms = 0;
    s.x = 0;  s.y = PAD_Y;  s.vx = s.vy = 0;
    s.hdg = 0;  s.a_fwd = s.a_right = 0;
    for (uint32_t i = 0; i < N_BUL; i++) { s.bul[i].live = 0; }
    for (uint32_t i = 0; i < N_TGT; i++) {
        s.tgt[i].alive = 0;
        s.tgt[i].respawn_ms = (int16_t)(400 + 250 * i);   /* they arrive in turn */
    }
    push_ev(E_START, 0, 0, 0, s.x, s.y, s.z);
    app_sound(880, 120);
}

static void kill(uint8_t i)
{
    target_t *t = &s.tgt[i];
    uint32_t pts = PTS[t->kind] + 5u * (s.wave - 1u);
    s.score += pts;
    s.kills++;
    push_ev(E_HIT, i, t->kind, pts, t->x, t->y, t->z);
    t->alive = 0;
    t->respawn_ms = RESPAWN_MS;
    app_sound(1320, 70);
    uint8_t w = (uint8_t)(1u + s.kills / KILLS_PER_WAVE);
    if (w > s.wave) {
        s.wave = w;
        push_ev(E_WAVE, 0, 0, w, s.x, s.y, s.z);
        app_sound(990, 200);
    }
}

static void rammed(uint8_t i)
{
    target_t *t = &s.tgt[i];
    s.hp--;
    push_ev(E_RAM, i, t->kind, 0, t->x, t->y, t->z);
    t->alive = 0;
    t->respawn_ms = RESPAWN_MS;
    s.invuln_ms = INVULN_MS;
    app_sound(160, 300);
    if (s.hp == 0) { end_round(); }
}

/* ============================================================================
 *  The player's drone
 * ============================================================================ */
static void fly(uint32_t dt, const pad_t *pad)
{
    int32_t dts = (int32_t)dt;
    int32_t f_cmd = (int32_t)pad->y * A_MAX / 100;      /* stick up = forward */
    int32_t r_cmd = 0;
    if (s.strafe) {
        r_cmd = (int32_t)pad->x * A_MAX / 100;
    } else {
        /* The turn rate ramps from 30 % to 100 % over the first TURN_RAMP_MS
         * a turn is held.  A keyboard arrow is all or nothing, and at full
         * rate the shortest tap turned ~7 deg - more than a target at 15 m
         * allows (+-3.4 deg).  Now a tap nudges ~2 deg; a held key still turns
         * at 120 deg/s.  An analog stick keeps its proportional feel too. */
        int32_t dir = pad->x > 20 ? 1 : pad->x < -20 ? -1 : 0;
        if (dir == 0 || (s.turn_ms > 0) != (dir > 0)) { s.turn_ms = 0; }
        if (dir) {
            int32_t held = (s.turn_ms < 0 ? -s.turn_ms : s.turn_ms) + dts;
            if (held > TURN_RAMP_MS) { held = TURN_RAMP_MS; }
            s.turn_ms = (int16_t)(dir * held);
        }
        int32_t held = s.turn_ms < 0 ? -s.turn_ms : s.turn_ms;
        int32_t pct = 30 + 70 * held / TURN_RAMP_MS;
        s.hdg = (s.hdg + (int32_t)pad->x * pct / 100 * (YAW_Q8 / 100) * dts / 1000) & HDG_MASK;
    }
    /* the tilt follows its command through a lag: lesson 13's loop, abstracted */
    s.a_fwd   += (f_cmd - s.a_fwd)   * dts / TAU_TILT_MS;
    s.a_right += (r_cmd - s.a_right) * dts / TAU_TILT_MS;

    /* body -> world.  Compass heading h: forward (sin h, cos h), right (cos h, -sin h) */
    int32_t h = s.hdg >> 8, sn = isin(h), cs = icos(h);
    int32_t ax = (s.a_fwd * sn + s.a_right * cs) / 16384;
    int32_t ay = (s.a_fwd * cs - s.a_right * sn) / 16384;
    s.vx += ax * dts / 1000;
    s.vy += ay * dts / 1000;
    s.vx -= decay(s.vx, DRAG, dt);
    s.vy -= decay(s.vy, DRAG, dt);
    s.x += s.vx * dts / 1000;
    s.y += s.vy * dts / 1000;

    /* altitude: a P loop onto the band the knob picks, 2 /s, +-3 m/s */
    s.vz = clampi((BAND_Z(s.band) - s.z) * 2, -VZ_MAX, VZ_MAX);
    s.z += s.vz * dts / 1000;

    /* the fence stops you dead */
    if (s.x >  X_LIM) { s.x =  X_LIM; s.vx = 0; }
    if (s.x < -X_LIM) { s.x = -X_LIM; s.vx = 0; }
    if (s.y >  Y_MAX) { s.y =  Y_MAX; s.vy = 0; }
    if (s.y <  Y_MIN) { s.y =  Y_MIN; s.vy = 0; }
}

static void fire(void)
{
    bullet_t *b = 0;
    for (uint32_t i = 0; i < N_BUL; i++) {
        if (!s.bul[i].live) { b = &s.bul[i]; break; }
    }
    if (!b) { return; }
    int32_t h = s.hdg >> 8, sn = isin(h), cs = icos(h);
    b->x  = s.x + MUZZLE * sn / 16384;
    b->y  = s.y + MUZZLE * cs / 16384;
    b->z  = s.z;
    b->vx = BUL_V * sn / 16384 + s.vx;            /* the drone's speed adds    */
    b->vy = BUL_V * cs / 16384 + s.vy;
    b->life_ms = BUL_LIFE;
    b->live = 1;
    b->id = s.next_id++;
    s.shots++;
    s.ammo--;
    s.cool_ms = COOL_MS;
    if (s.ammo == 0) { s.reload_ms = RELOAD_MS; }
    app_sound(1800, 20);
}

/* Did bullet b, which moved from (ox, oy) to where it is now this step, pass
 * within HIT_R of target t?  The closest point of the SEGMENT, not of the
 * bullet's new position: at ~40 m/s a bullet moves 0.8 m a step and would
 * otherwise jump over half the targets it should hit. */
static int seg_hits(const bullet_t *b, int32_t ox, int32_t oy, const target_t *t)
{
    int32_t px = t->x - ox, py = t->y - oy, pz = t->z - b->z;
    if (px > 3000 || px < -3000 || py > 3000 || py < -3000) { return 0; }
    if (pz > HIT_R || pz < -HIT_R) { return 0; }
    int32_t dx = b->x - ox, dy = b->y - oy;
    int32_t dd = dx * dx + dy * dy;
    int32_t pd = px * dx + py * dy;
    int32_t cx = px, cy = py;
    if (dd > 0 && pd > 0) {
        if (pd >= dd) { cx = px - dx;  cy = py - dy; }
        else {                                  /* dx * pd can pass 2^31     */
            cx = px - (int32_t)((int64_t)dx * pd / dd);
            cy = py - (int32_t)((int64_t)dy * pd / dd);
        }
    }
    return cx * cx + cy * cy + pz * pz <= HIT_R * HIT_R;
}

static void bullets(uint32_t dt)
{
    int32_t dts = (int32_t)dt;
    for (uint32_t i = 0; i < N_BUL; i++) {
        bullet_t *b = &s.bul[i];
        if (!b->live) { continue; }
        int32_t ox = b->x, oy = b->y;
        b->x += b->vx * dts / 1000;
        b->y += b->vy * dts / 1000;
        b->life_ms = (int16_t)(b->life_ms - dts);
        if (b->life_ms <= 0 || b->x > 55000 || b->x < -55000 || b->y > 55000 || b->y < -25000) {
            b->live = 0;
            continue;
        }
        if (s.state != ST_PLAY) { continue; }
        for (uint8_t k = 0; k < N_TGT; k++) {
            if (s.tgt[k].alive && seg_hits(b, ox, oy, &s.tgt[k])) {
                b->live = 0;
                kill(k);
                break;
            }
        }
    }
}

static void targets(uint32_t dt)
{
    uint32_t active = 3u + s.wave;
    if (active > N_TGT) { active = N_TGT; }
    for (uint8_t i = 0; i < N_TGT; i++) {
        target_t *t = &s.tgt[i];
        if (!t->alive) {
            if (i >= active) { continue; }
            t->respawn_ms = (int16_t)(t->respawn_ms - (int32_t)dt);
            if (t->respawn_ms <= 0) { spawn(t); }
            continue;
        }
        move_target(t, dt);
        if (t->kind == K_HUNTER && s.invuln_ms <= 0 && s.state == ST_PLAY) {
            int32_t dx = t->x - s.x, dy = t->y - s.y, dz = t->z - s.z;
            if (dx < RAM_R && dx > -RAM_R && dy < RAM_R && dy > -RAM_R && dz < RAM_R && dz > -RAM_R
                && dx * dx + dy * dy + dz * dz <= RAM_R * RAM_R) {
                rammed(i);
            }
        }
    }
}

static int16_t tick(int16_t v, uint32_t dt)
{
    int32_t r = (int32_t)v - (int32_t)dt;
    return (int16_t)(r < 0 ? 0 : r);
}

/* ============================================================================
 *  The app interface
 * ============================================================================ */
const app_state_t *app_state(void) { return &s; }

void app_init(uint32_t seed)
{
    rng = seed ? seed : 0x1234567u;
    s = (app_state_t){ 0 };
    s.state = ST_READY;
    s.hp = HP_START;
    s.ammo = MAG;
    s.wave = 1;
    s.left_ms = ROUND_MS;
    s.y = PAD_Y;
}

void app_step(uint32_t dt_ms, const pad_t *pad)
{
    s.t_ms += dt_ms;
    int32_t b = pad->knob / 200;                 /* 1-5 on the keyboard: 100..900 */
    s.band = (uint8_t)clampi(b, 0, 4);
    if (pad->pressed & PAD_SEL) {
        s.strafe ^= 1u;
        app_sound(s.strafe ? 1100 : 700, 30);
    }

    switch (s.state) {
    case ST_READY:
        if (pad->pressed & (PAD_A | PAD_B)) { start_round(); }
        break;
    case ST_OVER:
        if (s.over_ms < 30000) { s.over_ms = (int16_t)(s.over_ms + (int32_t)dt_ms); }
        if (s.over_ms >= OVER_LOCK_MS && (pad->pressed & (PAD_A | PAD_B))) { start_round(); }
        break;
    default:                                     /* ST_PLAY */
        if (pad->pressed & PAD_B) { start_round(); }
        break;
    }

    fly(dt_ms, pad);
    s.cool_ms   = tick(s.cool_ms, dt_ms);
    s.invuln_ms = tick(s.invuln_ms, dt_ms);
    if (s.reload_ms > 0) {
        s.reload_ms = tick(s.reload_ms, dt_ms);
        if (s.reload_ms == 0) { s.ammo = MAG; app_sound(660, 50); }
    }

    if (s.state == ST_PLAY) {
        if ((pad->down & PAD_A) && s.cool_ms == 0 && s.reload_ms == 0 && s.ammo > 0) { fire(); }
        targets(dt_ms);
        s.left_ms -= (int32_t)dt_ms;
        if (s.left_ms <= 0) { s.left_ms = 0; end_round(); }
    }
    bullets(dt_ms);
}

/* ============================================================================
 *  The OLED: the range from above (left), the numbers (right)
 * ============================================================================ */
#define MAP_TOP  20                               /* map rows 20..63          */
static int map_x(int32_t x) { return (int)((x + 40000) / 1250); }       /* 0..64 */
static int map_y(int32_t y) { return (int)(MAP_TOP + 1 + (Y_MAX - y) / 1250); }

void app_draw(void)
{
    oled_printf(0, 0, "RANGE W%u", (unsigned)s.wave);
    oled_printf(0, 9, "HDG %3ld", (long)((s.hdg >> 8) * 360 / 1024));
    oled_rect(0, MAP_TOP, 65, OLED_H - MAP_TOP, OLED_ON);
    for (int x = 2; x < 64; x += 3) { oled_pixel(x, map_y(0), OLED_ON); }   /* firing line */

    for (uint32_t i = 0; i < N_TGT; i++) {
        const target_t *t = &s.tgt[i];
        if (!t->alive) { continue; }
        int tx = map_x(t->x), ty = map_y(t->y);
        switch (t->kind) {
        case K_HOVER:  oled_fill_rect(tx - 1, ty - 1, 3, 3, OLED_ON); break;
        case K_PATROL: oled_hline(tx - 2, ty, 5, OLED_ON); oled_pixel(tx, ty - 1, OLED_ON); break;
        case K_ORBIT:  oled_hline(tx - 1, ty, 3, OLED_ON); oled_vline(tx, ty - 1, 3, OLED_ON); break;
        default:       if ((s.t_ms / 200u) & 1u) { oled_fill_circle(tx, ty, 2, OLED_ON); }
                       else { oled_circle(tx, ty, 2, OLED_ON); }
                       break;
        }
    }
    for (uint32_t i = 0; i < N_BUL; i++) {
        if (s.bul[i].live) { oled_pixel(map_x(s.bul[i].x), map_y(s.bul[i].y), OLED_ON); }
    }
    int px = map_x(s.x), py = map_y(s.y), h = s.hdg >> 8;
    if (s.invuln_ms == 0 || ((s.t_ms / 100u) & 1u)) {
        oled_circle(px, py, 2, OLED_ON);
        oled_line(px, py, px + (int)(isin(h) * 6 / 16384), py - (int)(icos(h) * 6 / 16384), OLED_ON);
    }

    int x = 68;
    oled_printf(x, 0,  "S %lu", (unsigned long)s.score);
    oled_printf(x, 8,  "T %3ld", (long)((s.left_ms + 999) / 1000));
    oled_printf(x, 16, "HP");
    for (uint32_t i = 0; i < s.hp && i < 5u; i++) { oled_fill_rect(x + 16 + (int)i * 7, 17, 5, 5, OLED_ON); }
    if (s.reload_ms > 0) { oled_printf(x, 24, "RELOAD"); }
    else                 { oled_printf(x, 24, "AM %u", (unsigned)s.ammo); }
    oled_printf(x, 32, "ALT%u %2ldm", (unsigned)s.band + 1u, (long)(BAND_Z(s.band) / 1000));
    oled_printf(x, 40, "K %lu", (unsigned long)s.kills);
    oled_printf(x, 48, "%s", s.strafe ? "STRAFE" : "TURN");
    if (s.state == ST_READY)     { oled_printf(x, 56, "A=START"); }
    else if (s.state == ST_OVER) { oled_printf(x, 56, "OVER"); }
    else                         { oled_printf(x, 56, "HI %lu", (unsigned long)s.best); }
}

/* ============================================================================
 *  Telemetry: a consistent snapshot, then frames from it without the lock
 * ============================================================================ */
static struct {
    uint32_t t_ms, score, best, kills, shots;
    int32_t  left_ms;
    int16_t  x, y, z, hdg, af, ar;
    uint8_t  state, hp, ammo, wave, band, flags;
    uint8_t  ntgt, nbul, nev;
    struct { uint8_t slot, kind; int16_t x, y, z; } tgt[N_TGT];
    struct { uint8_t id; int16_t x, y, z; } bul[N_BUL];
    event_t  ev[N_EV];
} q;

void app_snapshot(void)
{
    q.t_ms = s.t_ms;  q.score = s.score;  q.best = s.best;
    q.kills = s.kills;  q.shots = s.shots;  q.left_ms = s.left_ms;
    q.x = cm(s.x);  q.y = cm(s.y);  q.z = cm(s.z);
    q.hdg = (int16_t)((s.hdg >> 8) * 3600 / 1024);          /* 0.1 deg       */
    q.af = cm(s.a_fwd);  q.ar = cm(s.a_right);               /* cm/s^2        */
    q.state = s.state;  q.hp = s.hp;  q.ammo = s.ammo;  q.wave = s.wave;  q.band = s.band;
    q.flags = (uint8_t)((s.strafe ? 1u : 0u) | (s.reload_ms > 0 ? 2u : 0u) | (s.invuln_ms > 0 ? 4u : 0u));
    q.ntgt = 0;
    for (uint8_t i = 0; i < N_TGT; i++) {
        const target_t *t = &s.tgt[i];
        if (!t->alive) { continue; }
        q.tgt[q.ntgt].slot = i;  q.tgt[q.ntgt].kind = t->kind;
        q.tgt[q.ntgt].x = cm(t->x);  q.tgt[q.ntgt].y = cm(t->y);  q.tgt[q.ntgt].z = cm(t->z);
        q.ntgt++;
    }
    q.nbul = 0;
    for (uint32_t i = 0; i < N_BUL; i++) {
        const bullet_t *b = &s.bul[i];
        if (!b->live) { continue; }
        q.bul[q.nbul].id = b->id;
        q.bul[q.nbul].x = cm(b->x);  q.bul[q.nbul].y = cm(b->y);  q.bul[q.nbul].z = cm(b->z);
        q.nbul++;
    }
    q.nev = s.ev_n;                                /* take the events          */
    for (uint32_t i = 0; i < s.ev_n; i++) { q.ev[i] = s.ev[i]; }
    s.ev_n = 0;
}

static const char *const EV_NAME[] = { "?", "HIT", "RAM", "WAVE", "START", "OVER" };
#define BUL_PER_FRAME 3u

/* One cycle:  RNG, TGT x ntgt, REV x nev, BUL x ceil(nbul/3), END.
 *   RNG,ms,state,x,y,z,hdg,af,ar,score,ammo,hp,left,wave,kills,shots,best,flags,band
 *   TGT,slot,kind,x,y,z                 REV,type,slot,kind,pts,x,y,z
 *   BUL,id,x,y,z[,id,x,y,z[,id,x,y,z]]  END,ms
 * cm, 0.1 deg, cm/s^2, left in 0.1 s; flags 1 strafe, 2 reloading, 4 invulnerable. */
int app_telemetry(unsigned k, char *body, size_t n)
{
    if (k == 0) {
        return snprintf(body, n, "RNG,%lu,%u,%d,%d,%d,%d,%d,%d,%lu,%u,%u,%ld,%u,%lu,%lu,%lu,%u,%u",
                        (unsigned long)q.t_ms, q.state, q.x, q.y, q.z, q.hdg, q.af, q.ar,
                        (unsigned long)q.score, q.ammo, q.hp, (long)(q.left_ms / 100), q.wave,
                        (unsigned long)q.kills, (unsigned long)q.shots, (unsigned long)q.best,
                        q.flags, q.band);
    }
    k--;
    if (k < q.ntgt) {
        return snprintf(body, n, "TGT,%u,%u,%d,%d,%d", q.tgt[k].slot, q.tgt[k].kind,
                        q.tgt[k].x, q.tgt[k].y, q.tgt[k].z);
    }
    k -= q.ntgt;
    if (k < q.nev) {
        const event_t *e = &q.ev[k];
        return snprintf(body, n, "REV,%s,%u,%u,%u,%d,%d,%d", EV_NAME[e->type < 6u ? e->type : 0u],
                        e->slot, e->kind, e->pts, e->x, e->y, e->z);
    }
    k -= q.nev;
    unsigned nb = (q.nbul + BUL_PER_FRAME - 1u) / BUL_PER_FRAME;
    if (k < nb) {
        int len = snprintf(body, n, "BUL");
        for (unsigned i = k * BUL_PER_FRAME; i < q.nbul && i < (k + 1u) * BUL_PER_FRAME; i++) {
            if (len < 0 || (size_t)len >= n) { break; }
            len += snprintf(body + len, n - (size_t)len, ",%u,%d,%d,%d",
                            q.bul[i].id, q.bul[i].x, q.bul[i].y, q.bul[i].z);
        }
        return len;
    }
    if (k == nb) { return snprintf(body, n, "END,%lu", (unsigned long)q.t_ms); }
    return 0;
}
