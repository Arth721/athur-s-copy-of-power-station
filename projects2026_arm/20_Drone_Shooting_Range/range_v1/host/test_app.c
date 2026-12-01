/*
 * host/test_app.c - project 20's host tests: the shooting range on the PC.
 *
 * Compiles the SAME app.c the board runs (plus health.c and _lib/oled.c's
 * drawing code) with the PC's gcc, drives it with scripted controls and a
 * fake clock, and checks numbers: the flight model, the gun, the enemy, the
 * round, the frames the station reads.  A bot plays whole rounds in
 * milliseconds.  Lesson 19's harness, rewritten for this game.
 *
 * Build and run:  run.bat  (Windows)   or   ./run.sh  (Git Bash, Linux, macOS)
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "app.h"
#include "health.h"
#include "oled.h"
#include "i2c.h"

/* ============================================================================
 *  1. The fake platform
 * ============================================================================ */
static uint32_t sounds;
void app_sound(uint32_t hz, uint32_t ms) { (void)hz; (void)ms; sounds++; }

int i2c_write_read(uint8_t addr, const uint8_t *w, size_t wn, uint8_t *r, size_t rn)
{
    (void)addr; (void)w; (void)wn; (void)r; (void)rn;
    return I2C_OK;
}

/* ============================================================================
 *  2. CHECK
 * ============================================================================ */
static int failures, checks;
#define CHECK(cond, ...) do {                                         \
        int ok_ = (cond);                                             \
        checks++;                                                     \
        printf("  %s  ", ok_ ? "PASS" : "FAIL");                      \
        printf(__VA_ARGS__);                                          \
        printf("\n");                                                 \
        if (!ok_) { failures++; }                                     \
    } while (0)

#define DT APP_PERIOD_MS

/* ============================================================================
 *  3. Scripted inputs
 * ============================================================================ */
static pad_t pad_idle(int band)
{
    pad_t p;
    memset(&p, 0, sizeof p);
    p.knob = (int16_t)(band * 200 + 100);      /* the station's digit 1-5 */
    p.adc_ok = 1;
    return p;
}

static void run(pad_t p, uint32_t ms)
{
    for (uint32_t t = 0; t < ms; t += DT) {
        app_step(DT, &p);
        p.pressed = p.released = 0;            /* an edge is seen once    */
    }
}

static void press(int band, uint8_t buttons)
{
    pad_t p = pad_idle(band);
    p.pressed = buttons;
    p.down = buttons;
    app_step(DT, &p);
}

static void events_drain(void) { app_snapshot(); }

static double heading_deg(const app_state_t *s) { return (s->hdg >> 8) * 360.0 / 1024.0; }

/* The bot: a player who picks the most urgent target (hunters first, then
 * the nearest), climbs to its band, turns onto it with a little lead, closes
 * to firing range and holds A when lined up.  It uses floats - it is the PC,
 * not the firmware. */
typedef struct { int32_t x[N_TGT], y[N_TGT]; uint8_t ok[N_TGT]; int fire; } bot_t;

static pad_t bot(bot_t *b, const app_state_t *s)
{
    pad_t p = pad_idle(s->band);
    int best = -1;
    double bd = 1e18;
    for (int i = 0; i < (int)N_TGT; i++) {
        const target_t *t = &s->tgt[i];
        if (!t->alive) { b->ok[i] = 0; continue; }
        double d = hypot((double)(t->x - s->x), (double)(t->y - s->y));
        if (t->kind == K_HUNTER) { d *= 0.3; }
        if (d < bd) { bd = d; best = i; }
    }
    if (best < 0) { return p; }
    const target_t *t = &s->tgt[best];
    double vx = 0, vy = 0;                     /* the target's speed, from last step */
    if (b->ok[best]) { vx = (t->x - b->x[best]) * 1000.0 / DT; vy = (t->y - b->y[best]) * 1000.0 / DT; }
    for (int i = 0; i < (int)N_TGT; i++) { b->x[i] = s->tgt[i].x; b->y[i] = s->tgt[i].y; b->ok[i] = s->tgt[i].alive; }

    double dx = t->x - s->x, dy = t->y - s->y, d = hypot(dx, dy);
    double tf = d / 30000.0;                   /* time of flight, s        */
    dx += vx * tf;  dy += vy * tf;
    double want = atan2(dx, dy) * 180.0 / 3.14159265358979;        /* compass          */
    double err = want - heading_deg(s);
    while (err > 180) { err -= 360; }
    while (err < -180) { err += 360; }
    int band = (int)lround((t->z - 2000) / 2000.0);
    if (band < 0) { band = 0; }
    if (band > 4) { band = 4; }
    p.knob = (int16_t)(band * 200 + 100);
    p.x = (int16_t)(err * 4 > 100 ? 100 : err * 4 < -100 ? -100 : err * 4);
    double fwd = (d - 12000) / 60.0;
    p.y = (int16_t)(fwd > 100 ? 100 : fwd < -60 ? -60 : fwd);
    if (fabs(err) > 30) { p.y = 0; }
    int aligned = fabs(err) < 3.0 && labs((long)(t->z - s->z)) < 600 && d < 24000;
    if (aligned && b->fire) { p.down |= PAD_A; }
    return p;
}

/* ============================================================================
 *  4. The tests
 * ============================================================================ */
static void test_ready(void)
{
    printf("\n[1] power-up: READY, full health and magazine, on the ground behind the line\n");
    app_init(1);
    const app_state_t *s = app_state();
    CHECK(s->state == ST_READY && s->hp == HP_START && s->ammo == MAG,
          "state %u hp %u ammo %u", s->state, s->hp, s->ammo);
    CHECK(s->y < 0 && s->z == 0, "start (%ld, %ld, %ld) mm", (long)s->x, (long)s->y, (long)s->z);
    run(pad_idle(0), 3000);
    CHECK(s->state == ST_READY && s->shots == 0, "READY: no targets, no shots after 3 s");
    int alive = 0;
    for (uint32_t i = 0; i < N_TGT; i++) { alive += s->tgt[i].alive; }
    CHECK(alive == 0, "%d targets alive before the round", alive);
}

static void test_flight(void)
{
    printf("\n[2] flight: lesson 14's drone - tilt to travel, drag, turn, altitude, fence\n");
    app_init(2);
    const app_state_t *s = app_state();
    pad_t p = pad_idle(2);
    run(p, 4000);
    CHECK(labs((long)(s->z - BAND_Z(2))) < 50, "band 3 (knob 500): climbed to %ld mm (want %ld)",
          (long)s->z, (long)BAND_Z(2));
    p.y = 100;
    int32_t y0 = s->y;
    run(p, 5000);
    double v = hypot(s->vx, s->vy);
    CHECK(v > 8000 && v < 8600, "full stick 5 s: %.0f mm/s (top speed 6 m/s^2 / 0.7 /s = 8571)", v);
    run(p, 5000);
    CHECK(s->y > y0 + 40000 || s->y == 40000, "flew north: y %ld -> %ld mm", (long)y0, (long)s->y);
    CHECK(s->y <= 40000, "the far fence holds: y %ld <= 40000", (long)s->y);
    p.y = 0;
    run(p, 12000);
    CHECK(s->vx == 0 && s->vy == 0, "stick released 12 s: v (%ld, %ld) mm/s", (long)s->vx, (long)s->vy);
    p.x = 100;
    run(p, 60);
    double tap = heading_deg(s);
    p.x = 0;
    run(p, 100);
    CHECK(tap > 1.0 && tap < 3.4, "a 60 ms tap turns %.1f deg: finer than a target at 15 m (+-3.4)", tap);
    p.x = 100;
    run(p, 1000);
    double turned = heading_deg(s) - tap;
    CHECK(fabs(turned - 99.0) < 3.0, "full right 1 s: %.1f deg (ramp 30->100 %% over 0.5 s, then 120 deg/s)",
          turned);
    p.x = 0;
    p.knob = 900;
    run(p, 5000);
    CHECK(labs((long)(s->z - BAND_Z(4))) < 50, "band 5 (knob 900): %ld mm", (long)s->z);
    press(4, PAD_SEL);
    CHECK(s->strafe == 1, "SEL: strafe mode");
    p = pad_idle(4);
    p.x = 100;
    double h0 = heading_deg(s);
    int32_t x0 = s->x;
    run(p, 1500);
    CHECK(fabs(heading_deg(s) - h0) < 0.01 && s->x != x0,
          "strafing: heading stays %.1f deg, x %ld -> %ld mm", heading_deg(s), (long)x0, (long)s->x);
}

static void test_gun(void)
{
    printf("\n[3] the gun: 6 rounds a second, a magazine of 12, a 1.2 s reload\n");
    app_init(3);
    const app_state_t *s = app_state();
    press(0, PAD_A);
    CHECK(s->state == ST_PLAY, "A starts a round: state %u", s->state);
    pad_t p = pad_idle(0);
    p.down = PAD_A;
    run(p, 1000);
    CHECK(s->shots >= 6 && s->shots <= 8, "held 1 s: %lu shots", (unsigned long)s->shots);
    run(p, 1200);
    CHECK(s->shots == MAG && s->reload_ms > 0, "12 shots then reloading: %lu shots, ammo %u, reload %d ms",
          (unsigned long)s->shots, s->ammo, s->reload_ms);
    run(p, 1300);
    CHECK(s->shots > MAG, "after the reload it fires again: %lu shots", (unsigned long)s->shots);
    int live = 0;
    for (uint32_t i = 0; i < N_BUL; i++) { live += s->bul[i].live; }
    CHECK(live <= (int)N_BUL && live >= 4, "%d bullets in flight at once (slots %u)", live, N_BUL);
}

static void test_bot_round(void)
{
    printf("\n[4] a whole round, flown by the bot: hits, waves, the clock, the best score\n");
    app_init(4);
    const app_state_t *s = app_state();
    bot_t b = { .fire = 1 };
    press(0, PAD_A);
    uint32_t steps = 0, hits = 0, waves = 0;
    while (s->state == ST_PLAY && steps < 200000u) {
        pad_t p = bot(&b, s);
        app_step(DT, &p);
        steps++;
        if (s->ev_n) {
            for (uint32_t i = 0; i < s->ev_n; i++) {
                hits += s->ev[i].type == E_HIT;  waves += s->ev[i].type == E_WAVE;
            }
            events_drain();
        }
    }
    double secs = steps * DT / 1000.0;
    CHECK(s->state == ST_OVER, "round over after %.1f s (limit 120 s), hp %u", secs, s->hp);
    CHECK(s->kills >= 16, "bot shot down %lu drones with %lu rounds (%.0f %% hit)", (unsigned long)s->kills,
          (unsigned long)s->shots, s->shots ? 100.0 * s->kills / s->shots : 0.0);
    CHECK(hits == s->kills, "%lu HIT events = %lu kills", (unsigned long)hits, (unsigned long)s->kills);
    CHECK(s->wave >= 3 && waves == s->wave - 1u, "reached wave %u, %lu WAVE events", s->wave, (unsigned long)waves);
    CHECK(s->best == s->score && s->score > 0, "score %lu, best %lu", (unsigned long)s->score, (unsigned long)s->best);
    run(pad_idle(0), 500);
    press(0, PAD_A);
    CHECK(s->state == ST_OVER, "GAME OVER ignores A for 1.5 s");
    run(pad_idle(0), 1200);
    press(0, PAD_B);
    CHECK(s->state == ST_PLAY && s->score == 0 && s->best > 0, "then B starts a new round, best kept (%lu)",
          (unsigned long)s->best);
}

static void test_hunters(void)
{
    printf("\n[5] hunters: from wave 3 they fly at you, and one that reaches you costs a life\n");
    app_init(5);
    const app_state_t *s = app_state();
    bot_t b = { .fire = 1 };
    press(0, PAD_A);
    uint32_t steps = 0, rams = 0, hunters_seen = 0;
    uint8_t hp_min = s->hp;
    while (s->state == ST_PLAY && steps < 200000u) {
        b.fire = s->wave < 3;                   /* then stop shooting, and wait */
        pad_t p = b.fire ? bot(&b, s) : pad_idle(s->band);
        app_step(DT, &p);
        steps++;
        for (uint32_t i = 0; i < N_TGT; i++) { hunters_seen |= (s->tgt[i].alive && s->tgt[i].kind == K_HUNTER); }
        for (uint32_t i = 0; i < s->ev_n; i++) { rams += s->ev[i].type == E_RAM; }
        events_drain();
        if (s->hp < hp_min) { hp_min = s->hp; }
    }
    CHECK(hunters_seen, "hunters appeared (wave %u)", s->wave);
    CHECK(rams >= 1 && hp_min < HP_START, "%lu rams, lives %u -> %u", (unsigned long)rams, HP_START, hp_min);
    CHECK(s->state == ST_OVER, "round over at %.1f s with %u lives left", steps * DT / 1000.0, s->hp);
}

static void test_determinism(void)
{
    printf("\n[6] determinism: one seed, one game\n");
    char a[64], b2[64];
    for (int run_ = 0; run_ < 2; run_++) {
        app_init(77);
        const app_state_t *s = app_state();
        bot_t b = { .fire = 1 };
        press(0, PAD_A);
        while (s->state == ST_PLAY) { pad_t p = bot(&b, s); app_step(DT, &p); events_drain(); }
        snprintf(run_ ? b2 : a, sizeof a, "score %lu kills %lu shots %lu", (unsigned long)s->score,
                 (unsigned long)s->kills, (unsigned long)s->shots);
    }
    CHECK(strcmp(a, b2) == 0, "run 1 \"%s\"  run 2 \"%s\"", a, b2);
}

static uint32_t rng = 12345u;
static uint32_t rnd(void) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng; }

static void test_fuzz(void)
{
    printf("\n[7] fuzz: 30 minutes of random controls - nothing leaves the range\n");
    app_init(9);
    const app_state_t *s = app_state();
    uint32_t bad = 0, rounds = 0;
    pad_t p = pad_idle(0);
    for (uint32_t i = 0; i < 90000u; i++) {
        if (i % 25u == 0) {
            p = pad_idle((int)(rnd() % 5u));
            p.x = (int16_t)((int32_t)(rnd() % 201u) - 100);
            p.y = (int16_t)((int32_t)(rnd() % 201u) - 100);
            p.down = (uint8_t)(rnd() & 7u);
            p.pressed = p.down;
            rounds += (p.pressed & (PAD_A | PAD_B)) != 0;
        }
        app_step(DT, &p);
        p.pressed = 0;
        events_drain();
        if (s->x > 40000 || s->x < -40000 || s->y > 40000 || s->y < -12000 || s->z < 0 || s->z > 10100) { bad++; }
        if (s->hp > HP_START || s->ammo > MAG) { bad++; }
        for (uint32_t k = 0; k < N_TGT; k++) {
            const target_t *t = &s->tgt[k];
            if (t->alive && (t->x > 40000 || t->x < -40000 || t->y > 40000 || t->y < -12000 || t->z < 1000)) { bad++; }
        }
    }
    CHECK(bad == 0, "%u out-of-range states in 90000 steps (%lu presses)", (unsigned)bad, (unsigned long)rounds);
}

static void test_draw(void)
{
    printf("\n[8] the OLED: the drone is drawn where it is\n");
    app_init(10);
    run(pad_idle(0), 200);
    oled_clear();
    app_draw();
    int lit = 0;
    for (int y = 0; y < OLED_H; y++) { for (int x = 0; x < OLED_W; x++) { lit += oled_get(x, y); } }
    const app_state_t *s = app_state();
    int px = (int)((s->x + 40000) / 1250), py = (int)(21 + (40000 - s->y) / 1250);
    CHECK(oled_get(px + 2, py) == 1, "drone ring at (%d,%d) lit; %d pixels lit", px + 2, py, lit);
}

static void test_telemetry(void)
{
    printf("\n[9] telemetry: one cycle is RNG, TGT..., REV..., BUL..., END - and every frame fits\n");
    app_init(11);
    const app_state_t *s = app_state();
    bot_t b = { .fire = 1 };
    press(0, PAD_A);
    char body[112];
    int longest = 0, bad = 0, cycles = 0, tgt_frames = 0, bul_frames = 0, rev = 0;
    char longest_s[112] = "";
    for (uint32_t i = 0; i < 6000u && s->state == ST_PLAY; i++) {
        pad_t p = bot(&b, s);
        app_step(DT, &p);
        if (i % 5u) { continue; }               /* telemetry every 100 ms     */
        app_snapshot();
        cycles++;
        int alive = 0;
        for (uint32_t k = 0; k < N_TGT; k++) { alive += s->tgt[k].alive; }
        int len, k = 0, saw_end = 0, ntgt = 0;
        for (; (len = app_telemetry((unsigned)k, body, sizeof body)) > 0; k++) {
            if (len > longest) { longest = len; strcpy(longest_s, body); }
            if (k == 0 && strncmp(body, "RNG,", 4) != 0) { bad++; }
            if (!strncmp(body, "TGT,", 4)) { ntgt++; }
            if (!strncmp(body, "BUL", 3)) { bul_frames++; }
            if (!strncmp(body, "REV,", 4)) { rev++; }
            if (!strncmp(body, "END,", 4)) { saw_end = 1; }
            else if (saw_end) { bad++; }
        }
        tgt_frames += ntgt;
        if (!saw_end || ntgt != alive) { bad++; }
    }
    CHECK(bad == 0, "%d cycles well formed (%d TGT, %d BUL, %d REV frames)", cycles, tgt_frames, bul_frames, rev);
    CHECK(longest < (int)sizeof body - 4, "longest body %d bytes: \"%s\"", longest, longest_s);
}

static void test_health(void)
{
    printf("\n[10] health: the template's watchdog logic, unchanged from lesson 19\n");
    health_t h;
    health_init(&h, 4, 1500, 0);
    uint32_t now = 0;
    int v = -1;
    for (now = 10; now <= 1000; now += 10) {
        health_beat(&h, 0);
        if (now % 20 == 0)  { health_beat(&h, 1); }
        if (now % 50 == 0)  { health_beat(&h, 2); }
        if (now % 100 == 0) { health_beat(&h, 3); }
        if (now % 250 == 0) { v = health_check(&h, now); }
    }
    CHECK(v == HEALTH_FEED && h.feeds == 4u, "all beating: verdict %d, %lu feeds in 1 s", v, (unsigned long)h.feeds);
}

int main(void)
{
    printf("host tests for app \"%s\" - the drone shooting range\n", APP_NAME);
    test_ready();
    test_flight();
    test_gun();
    test_bot_round();
    test_hunters();
    test_determinism();
    test_fuzz();
    test_draw();
    test_telemetry();
    test_health();
    printf("\n%d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}
