/*
 * app.c - project 20: POWER STATION WARS, on the board.  See app.h.
 *
 * The match is arena/arena.c, included here whole: one set of rules for the
 * board and for arena/test_arena.py.  This file is the lobby a server used
 * to keep - who flies for which station, the bots (none on the board), the administrator's
 * commands, the results - plus the OLED, the board's controls and sounds.
 */
#include <stdio.h>
#include <string.h>
#ifndef AR_BOTS_PER_TEAM
#define AR_BOTS_PER_TEAM 0u        /* no bots on the board (2026-12-01): three players on three
                                      laptops; the bots' code stays in arena.c for the PC tests */
#endif
#include "arena/arena.c"
#include "app.h"
#include "oled.h"

static const char *const TEAM_NAME[AR_TEAMS] = { "YANDEX", "BEELINE", "UCELL" };
#define NO_SLOT        255u
#define ROSTER_MS      2000u       /* the roster: at once when it changes, else this often
                                      (the view keeps a line 6 s; each LOB ends a roster) */
#define MAP_PER_CYCLE  3u          /* in the lobby: the whole map (101 frames) every ~3-5 s;
                                      in a match 1 every MAP_MATCH_EVERY cycles (~30 s): the
                                      city does not change in a match, the stations have it,
                                      and the host's station replays it to a player who joins */
#define MAP_MATCH_EVERY 3u
#define KNOB_STEP      60          /* the knob must move this far (of 1000) to change band */

static app_player_t pl[APP_PLAYERS];
static uint32_t now_ms;            /* the app's clock: the keys and the match share it */
static uint8_t  last_phase;
static uint8_t  ev_seen;           /* events of this step already looked at (sounds) */
static int16_t  knob_last = -1000;

/* the results table, once a match is over */
typedef struct { uint8_t place, team, active, bots; int16_t hp; uint16_t kills, tdmg; } res_t;
static res_t   res[AR_TEAMS];
static uint8_t res_valid;

/* this telemetry cycle (app_snapshot) */
static uint8_t  ro[16], ro_n;      /* roster lines: 0x00+p PLY, 0x10+slot PLR, 0x20 LOB, 0x30+row RES */
static uint8_t  map_n;
static uint16_t map_k;             /* the next map frame, round and round */
static uint16_t map_first;
static uint32_t roster_ms;
static uint32_t roster_was;        /* roster_sig() when it was last sent */
static uint8_t  map_tick;
static uint32_t bad_frames;        /* $ lines from a station that were not good $KEY frames */
/* R4, measured on the board, free of the PC's and the simulator's delays: a
 * key-down line in (shell) -> applied (app step) -> in a snapshot (telem) ->
 * its drone's DRN written out.  One key at a time. */
enum { KL_IDLE, KL_GOT, KL_APPLIED, KL_IN_CYCLE };
static struct { volatile uint8_t state; uint8_t slot; uint32_t t0, max, sum, n; } kl;
void app_key_latency(uint32_t *max_ms, uint32_t *avg_ms, uint32_t *n, int clear)
{
    *max_ms = kl.max;  *avg_ms = kl.n ? kl.sum / kl.n : 0;  *n = kl.n;
    if (clear) { kl.max = kl.sum = kl.n = 0; }
}
uint32_t app_bad_frames(void) { return bad_frames; }

/* ============================================================================
 *  Who is where
 * ============================================================================ */
const app_player_t *app_player(unsigned p) { return p < APP_PLAYERS ? &pl[p] : 0; }

static int in_lobby(void) { return s.phase == AP_LOBBY || s.phase == AP_OVER; }

static int team_of(const char *w)               /* "y", "Bee", "UCELL" -> 0-2, else -1 */
{
    if (!w || !*w) { return -1; }
    for (int t = 0; t < (int)AR_TEAMS; t++) {
        const char *a = w, *b = TEAM_NAME[t];
        while (*a && *b && ((*a | 0x20) == (*b | 0x20))) { a++; b++; }
        if (*a == 0 || *a == ' ') { return t; }
    }
    return -1;
}

static int holder(unsigned t)                   /* the player flying for station t, or -1 */
{
    for (unsigned p = 0; p < APP_PLAYERS; p++) {
        if (pl[p].slot == t) { return (int)p; }
    }
    return -1;
}

static unsigned team_bots(unsigned t)
{
    unsigned n = 0;
    for (unsigned i = AR_HUMANS; i < AR_SLOTS; i++) { n += (unsigned)(s.d[i].used && s.d[i].team == t); }
    return n;
}

#if AR_BOTS_PER_TEAM > 0
static void set_station_bots(unsigned t, unsigned want)
{
    unsigned have = team_bots(t);
    for (unsigned i = AR_SLOTS; i-- > AR_HUMANS && have > want;) {      /* the last ones go */
        if (s.d[i].used && s.d[i].team == t) { arena_set_slot(i, -1, 1); have--; }
    }
    for (unsigned i = AR_HUMANS; i < AR_SLOTS && have < want; i++) {
        if (!s.d[i].used && arena_set_slot(i, (int)t, 1) == 0) { have++; }
    }
}
#endif

static void take_slot(unsigned p, unsigned t)   /* t = NO_SLOT: watch */
{
    if (pl[p].slot < AR_HUMANS) { arena_set_slot(pl[p].slot, -1, 0); }
    pl[p].slot = (uint8_t)t;
    if (t < AR_HUMANS) { arena_set_slot(t, (int)t, 0); }
}

static void place(unsigned p)                   /* the first station no player has */
{
    if (pl[p].slot != NO_SLOT || !in_lobby()) { return; }
    for (unsigned t = 0; t < AR_TEAMS; t++) {
        if (holder(t) < 0) { take_slot(p, t); return; }
    }
}

static void to_lobby(void)
{
    arena_reset();
    for (unsigned p = 0; p < APP_PLAYERS; p++) {        /* who left mid-match is gone now */
        if (!pl[p].online && pl[p].slot != NO_SLOT) { take_slot(p, NO_SLOT); }
    }
    res_valid = 0;
}

static void make_results(void)
{
    for (unsigned t = 0; t < AR_TEAMS; t++) {
        int32_t v[6];
        arena_team_info(t, v);
        res[t].team = (uint8_t)t;
        res[t].active = (uint8_t)v[0];
        res[t].hp = (int16_t)v[1];
        res[t].place = (uint8_t)v[2];
        res[t].kills = (uint16_t)v[4];
        res[t].tdmg = (uint16_t)v[5];
        res[t].bots = (uint8_t)team_bots(t);
    }
    res_valid = 1;
}

/* ============================================================================
 *  The lifecycle
 * ============================================================================ */
void app_init(uint32_t seed)
{
    arena_init(seed);
    memset(pl, 0, sizeof pl);
    for (unsigned p = 0; p < APP_PLAYERS; p++) {
        pl[p].slot = NO_SLOT;
        snprintf(pl[p].name, sizeof pl[p].name, "Player%u", p + 1u);
    }
    pl[0].online = 1;                  /* whoever is at the board            */
    place(0);                          /* ... flies for Yandex               */
    last_phase = AP_LOBBY;
}

/* The board's controls drive player 0: the stick flies forward / back and
 * turns, button A fires, and turning the knob picks the altitude band. */
static void board_controls(const pad_t *pad)
{
    unsigned me = pl[0].slot;
    if (me >= AR_HUMANS) { return; }
    int band = -1;
    if (pad->adc_ok && (pad->knob - knob_last > KNOB_STEP || knob_last - pad->knob > KNOB_STEP)) {
        knob_last = pad->knob;
        band = pad->knob * 5 / 1001;               /* 0..1000 -> 0..4 */
    }
    arena_pad(me, pad->y, 0, pad->x, 0, (pad->down & PAD_A) != 0, band);
}

static void sounds(void)
{
    if (s.ev_n < ev_seen) { ev_seen = 0; }      /* telemetry took the events */
    for (; ev_seen < s.ev_n; ev_seen++) {
        const ar_ev_t *e = &s.ev[ev_seen];
        unsigned me = pl[0].slot;
        if ((e->type == AE_HIT || e->type == AE_KILL) && e->a == me) { app_sound(e->type == AE_KILL ? 150 : 260, 90); }
        else if ((e->type == AE_HIT || e->type == AE_KILL) && e->b == me) { app_sound(1200, 25); }
        else if (e->type == AE_UPGRADE && e->a == me) { app_sound(1500, 120); }
        else if (e->type == AE_GO) { app_sound(880, 200); }
        else if (e->type == AE_START) { app_sound(660, 80); }
    }
}

void app_step(uint32_t dt_ms, const pad_t *pad)
{
    now_ms += dt_ms;
    board_controls(pad);
    arena_step(dt_ms, now_ms);
    if (kl.state == KL_GOT) { kl.state = KL_APPLIED; }
    sounds();
    if (s.phase != last_phase) {
        if (s.phase == AP_OVER) {
            make_results();
            unsigned me = pl[0].slot;
            app_sound(me < AR_TEAMS && s.winner == me ? 1320 : 330, 400);
        }
        last_phase = s.phase;
    }
}

/* ============================================================================
 *  Lines from the station: keys and lobby commands
 * ============================================================================ */
static int name_ok(const char *a)
{
    size_t n = strlen(a);
    if (n == 0 || n > 12) { return 0; }
    for (size_t i = 0; i < n; i++) {
        char c = a[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-')) {
            return 0;
        }
    }
    return strstr(a, "-bot") == 0;             /* Y-bot1 and friends are the bots' */
}

static int eqi(const char *a, const char *b)
{
    while (*a && *b && (*a | 0x20) == (*b | 0x20)) { a++; b++; }
    return *a == *b;
}

static int name_taken(unsigned p, const char *a)   /* by another player */
{
    for (unsigned q = 0; q < APP_PLAYERS; q++) {
        if (q != p && eqi(a, pl[q].name)) { return 1; }
    }
    return 0;
}

static void who(char *r, size_t n)
{
    int len = snprintf(r, n, "%s", s.phase == AP_LOBBY ? "lobby" : s.phase == AP_COUNT ? "countdown"
                                 : s.phase == AP_PLAY ? "match" : "game over");
    for (unsigned t = 0; t < AR_TEAMS && len > 0 && (size_t)len < n; t++) {
        int h = holder(t);
        len += snprintf(r + len, n - (size_t)len, "; %s %s%s", TEAM_NAME[t], h >= 0 ? pl[h].name : "-",
                        h >= 0 && !pl[h].online ? " (offline)" : "");
#if AR_BOTS_PER_TEAM > 0
        len += snprintf(r + len, n - (size_t)len, " +%u bot(s)", team_bots(t));
#endif
    }
}

#if AR_BOTS_PER_TEAM > 0
/* "2" -> every station 2; "ucell 2" -> Ucell 2.  (No sscanf: it costs ~2 KB of flash.) */
static int bots_cmd(const char *arg, char *r, size_t n)
{
    int t = -1;
    const char *num = arg;
    if (*arg < '0' || *arg > '9') {
        t = team_of(arg);
        num = strchr(arg, ' ');
        num = num ? num + 1 : "";
    }
    int count = (num[0] >= '0' && num[0] <= '9' && num[1] == 0) ? num[0] - '0' : -1;
    if (count < 0 || count > (int)AR_BOTS_PER_TEAM || (num != arg && t < 0)) {
        snprintf(r, n, "bots <station> 0-2 (bots ucell 2), or bots 0-2 for every station");
        return APP_LINE_OK;
    }
    for (unsigned k = 0; k < AR_TEAMS; k++) {
        if (t < 0 || (unsigned)t == k) { set_station_bots(k, (unsigned)count); }
    }
    snprintf(r, n, "bots: Yandex %u, Beeline %u, Ucell %u", team_bots(0), team_bots(1), team_bots(2));
    return APP_LINE_OK;
}
#endif

static int command(unsigned p, const char *cmd, char *r, size_t n)
{
    const char *sp = strchr(cmd, ' ');
    size_t cl = sp ? (size_t)(sp - cmd) : strlen(cmd);
    const char *arg = sp ? sp + 1 : "";
    while (*arg == ' ') { arg++; }
#define IS(w) (cl == sizeof(w) - 1u && strncmp(cmd, w, cl) == 0)
    if (IS("help") || IS("?")) { return APP_LINE_HELP; }
    if (IS("who")) { who(r, n); return APP_LINE_OK; }
    if (IS("join")) {
        pl[p].online = 1;
        place(p);
        if (name_ok(arg)) { snprintf(pl[p].name, sizeof pl[p].name, "%s", arg); }
        snprintf(r, n, "%s joined%s%s", pl[p].name, pl[p].slot < AR_TEAMS ? ", flying for " : " - watching",
                 pl[p].slot < AR_TEAMS ? TEAM_NAME[pl[p].slot] : "");
        return APP_LINE_OK;
    }
    if (IS("leave")) {
        pl[p].online = 0;
        if (pl[p].slot < AR_HUMANS) {
            if (in_lobby()) { take_slot(p, NO_SLOT); } else { arena_release(pl[p].slot); }
        }
        snprintf(r, n, "%s left", pl[p].name);
        return APP_LINE_OK;
    }
    if (IS("name")) {
        if (!name_ok(arg)) { snprintf(r, n, "name: 1-12 Latin letters, digits, _ -"); }
        else if (name_taken(p, arg)) { snprintf(r, n, "%s is taken", arg); }
        else {
            char old[13];
            memcpy(old, pl[p].name, sizeof old);
            snprintf(pl[p].name, sizeof pl[p].name, "%s", arg);
            snprintf(r, n, "%s is now %s", old, pl[p].name);
        }
        return APP_LINE_OK;
    }
    if (IS("team")) {
        int t = team_of(arg);
        if (t < 0) { snprintf(r, n, "team yandex, team beeline or team ucell"); }
        else if (!in_lobby()) { snprintf(r, n, "not during a match"); }
        else if (holder((unsigned)t) >= 0 && holder((unsigned)t) != (int)p) {
            snprintf(r, n, "%s already has a player: %s", TEAM_NAME[t], pl[holder((unsigned)t)].name);
        } else {
            if (s.phase == AP_OVER) { to_lobby(); }
            take_slot(p, (unsigned)t);
            snprintf(r, n, "%s flies for %s", pl[p].name, TEAM_NAME[t]);
        }
        return APP_LINE_OK;
    }
    if (IS("watch")) {
        if (!in_lobby()) { snprintf(r, n, "not during a match"); }
        else { take_slot(p, NO_SLOT); snprintf(r, n, "%s is watching", pl[p].name); }
        return APP_LINE_OK;
    }
    int admin = IS("bots") || IS("bot") || IS("unbot") || IS("start") || IS("test") || IS("reset");
    if (!admin) { return APP_LINE_NO; }
    if (p != 0) { snprintf(r, n, "only the host (%s, at the board) can do that", pl[0].name); return APP_LINE_OK; }
#if AR_BOTS_PER_TEAM == 0
    if (IS("bots") || IS("bot") || IS("unbot")) { snprintf(r, n, "no bots in this build: three players"); return APP_LINE_OK; }
#else
    if ((IS("bots") || IS("bot") || IS("unbot")) && !in_lobby()) {
        snprintf(r, n, "bots are set in the lobby: reset first");
        return APP_LINE_OK;
    }
    if (IS("bots")) {
        if (s.phase == AP_OVER) { to_lobby(); }
        return bots_cmd(arg, r, n);
    }
    if (IS("bot") || IS("unbot")) {
        int t = team_of(arg);
        if (t < 0) { snprintf(r, n, "%s yandex, beeline or ucell", IS("bot") ? "bot" : "unbot"); return APP_LINE_OK; }
        if (s.phase == AP_OVER) { to_lobby(); }
        unsigned have = team_bots((unsigned)t);
        if (IS("bot") && have < AR_BOTS_PER_TEAM) { set_station_bots((unsigned)t, have + 1u); }
        if (IS("unbot") && have > 0) { set_station_bots((unsigned)t, have - 1u); }
        snprintf(r, n, "bots: Yandex %u, Beeline %u, Ucell %u", team_bots(0), team_bots(1), team_bots(2));
        return APP_LINE_OK;
    }
#endif
    if (IS("reset")) { to_lobby(); snprintf(r, n, "back to the lobby"); return APP_LINE_OK; }
    /* start / test */
    if (s.phase == AP_OVER) { to_lobby(); }
    int test = IS("test");
    int rc = test ? arena_start_test() : arena_start();
    if (rc == AR_ERR_TEAMS) {
        snprintf(r, n, test ? "a test match needs a player on some station"
                            : AR_BOTS_PER_TEAM ? "two stations need a defender (a player or a bot): bot <station>, or type test"
                                               : "two stations need a player (one alone: type test)");
    } else if (rc < 0) {
        snprintf(r, n, "a match is already on (reset stops it)");
    } else {
        res_valid = 0;
        snprintf(r, n, "%s starts in 3 s", test ? "TEST MATCH (every tower a target)" : "MATCH");
    }
    return APP_LINE_OK;
#undef IS
}

int app_line(const char *line, char *reply, size_t n)
{
    unsigned p = 0;
    reply[0] = 0;
    if (line[0] == '@' && line[1] >= '0' && line[1] < (char)('0' + APP_PLAYERS) && line[2] == ' ') {
        p = (unsigned)(line[1] - '0');      /* station.py --host: another player's line */
        line += 3;
        if (!pl[p].online && strncmp(line, "leave", 5) != 0) { pl[p].online = 1; place(p); }
    }
    if (line[0] == '$') {
        int rc = pl[p].slot < AR_HUMANS ? arena_key(pl[p].slot, line, now_ms) : 0;
        const char *st = strchr(line, '*');
        if (rc == 0 && kl.state == KL_IDLE && st && st[-1] == '1' && st[-2] == ',') {
            kl.slot = pl[p].slot;  kl.t0 = app_ms();  kl.state = KL_GOT;    /* a key went down */
        }
        if (rc == AR_KEY_HELP) { return APP_LINE_HELP; }
        if (rc == AR_KEY_BAD && strncmp(line, "$MIRROR,", 8) != 0) {
            bad_frames++;                    /* `stats` shows it: a line damaged on the way */
        }
        return APP_LINE_OK;                  /* a frame is never answered */
    }
    return command(p, line, reply, n);
}

/* ============================================================================
 *  Telemetry: the roster, a slice of the map, then the match
 * ============================================================================ */
/* Everything the roster frames say, as one number: a change sends them at once. */
static uint32_t roster_sig(void)
{
    uint32_t h = 2166136261u;                       /* FNV-1a */
#define MIX(v) (h = (h ^ (uint32_t)(v)) * 16777619u)
    for (unsigned p = 0; p < APP_PLAYERS; p++) {
        MIX(pl[p].slot);
        MIX(pl[p].online);
        for (const char *c = pl[p].name; *c; c++) { MIX(*c); }
    }
    for (unsigned i = 0; i < AR_SLOTS; i++) { MIX(s.d[i].used | (s.d[i].team << 1)); }
    MIX(res_valid);
#undef MIX
    return h;
}

void app_snapshot(void)
{
    arena_snapshot();
    if (kl.state == KL_APPLIED) { kl.state = KL_IN_CYCLE; }
    ev_seen = 0;
    ro_n = 0;
    uint32_t sig = roster_sig();
    if (now_ms - roster_ms >= ROSTER_MS || roster_ms == 0 || sig != roster_was) {
        roster_ms = now_ms ? now_ms : 1;
        roster_was = sig;
        for (unsigned p = 0; p < APP_PLAYERS; p++) { ro[ro_n++] = (uint8_t)p; }
        for (unsigned i = 0; i < AR_SLOTS; i++) {
            if (i < AR_HUMANS ? holder(i) >= 0 : s.d[i].used) { ro[ro_n++] = (uint8_t)(0x10u + i); }
        }
        ro[ro_n++] = 0x20;
        for (unsigned t = 0; res_valid && t < AR_TEAMS; t++) { ro[ro_n++] = (uint8_t)(0x30u + t); }
    }
    unsigned total = s.nbld + 2u * AR_TEAMS;   /* CITY..., TWP x 3, PKP x 3 */
    map_first = map_k;
    map_tick = (uint8_t)((map_tick + 1u) % MAP_MATCH_EVERY);
    map_n = (s.phase == AP_LOBBY || s.phase == AP_COUNT) ? MAP_PER_CYCLE   /* the countdown too: */
          : (map_tick == 0u ? 1u : 0u);                                     /* the drones wait    */
    map_k = (uint16_t)((map_k + map_n) % total);
}

static int roster_line(uint8_t code, char *body, size_t n)
{
    unsigned i = code & 0x0Fu;
    switch (code >> 4) {
    case 0:                                       /* PLY,p,slot,online,name -> station.py makes it $YOU */
        return snprintf(body, n, "PLY,%u,%u,%u,%s", i, pl[i].slot, pl[i].online, pl[i].name);
    case 1:
        if (i < AR_HUMANS) {
            int h = holder(i);
            return snprintf(body, n, "PLR,%u,%u,0,%u,%s", i, i, h >= 0 ? pl[h].online : 0u, h >= 0 ? pl[h].name : "-");
        }
#if AR_BOTS_PER_TEAM > 0
        {
            unsigned t = s.d[i].team % AR_TEAMS, k = 1;
            for (unsigned j = AR_HUMANS; j < i; j++) { k += (unsigned)(s.d[j].used && s.d[j].team == t); }
            return snprintf(body, n, "PLR,%u,%u,1,1,%c-bot%u", i, t, TEAM_NAME[t][0], k);
        }
#else
        return 0;
#endif
    case 2: {                                     /* LOB,admin,can_start,watching */
        unsigned teams = 0, watching = 0;
        for (unsigned t = 0; t < AR_TEAMS; t++) { teams += (unsigned)(holder(t) >= 0 || team_bots(t) > 0); }
        for (unsigned p = 0; p < APP_PLAYERS; p++) { watching += (unsigned)(pl[p].online && pl[p].slot == NO_SLOT); }
        return snprintf(body, n, "LOB,%s,%u,%u", pl[0].name, teams >= 2u, watching);
    }
    default: {                                    /* RES,place,team,active,hp,bots,kills,tdmg,defender */
        const res_t *r = &res[i % AR_TEAMS];
        int h = holder(r->team);
        return snprintf(body, n, "RES,%u,%u,%u,%d,%u,%u,%u,%s", r->place, r->team, r->active, r->hp, r->bots,
                        r->kills, r->tdmg, h >= 0 ? pl[h].name : "-");
    }
    }
}

/* The match first (ARN ... AEN), then the roster and the map: a key's effect
 * reaches the station sooner (requirement R4). */
int app_telemetry(unsigned k, char *body, size_t n)
{
    unsigned na = arena_frames();
    if (k < na) {
        int len = arena_telemetry(k, body, n);
        if (kl.state == KL_IN_CYCLE && len > 5 && strncmp(body, "DRN,", 4) == 0
            && body[4] == (char)('0' + kl.slot) && body[5] == ',') {
            uint32_t ms = app_ms() - kl.t0;
            if (ms > kl.max) { kl.max = ms; }
            kl.sum += ms;  kl.n++;
            kl.state = KL_IDLE;
        }
        return len;
    }
    k -= na;
    if (k < ro_n) { return roster_line(ro[k], body, n); }
    k -= ro_n;
    if (k < map_n) {
        unsigned total = s.nbld + 2u * AR_TEAMS;
        return arena_city((map_first + k) % total, body, n);
    }
    return 0;
}

/* ============================================================================
 *  The OLED: the match at a glance, for whoever is at the board.  Two halves,
 *  so the slow one holds no lock: app_oled_take() copies the numbers under
 *  app_lock; app_oled_draw() draws them (in Wokwi a redraw costs tens of ms).
 * ============================================================================ */
void app_oled_take(app_oled_t *o)
{
    o->phase  = s.phase;
    o->test   = s.test;
    o->winner = s.winner;
    o->count  = (uint8_t)(s.count_ms > 0 ? (s.count_ms + 999) / 1000 : 0);
    o->left   = (uint16_t)((AR_MATCH_MS - s.play_ms) / 1000u);
    for (unsigned t = 0; t < AR_TEAMS; t++) {
        int h = holder(t);
        o->hp[t]     = (int8_t)(s.tw[t].active && s.tw[t].hp > 0 ? s.tw[t].hp : -1);
        o->holder[t] = (int8_t)h;
        o->bots[t]   = (uint8_t)team_bots(t);
    }
    unsigned me = pl[0].slot;
    o->me = 0;
    if (me < AR_HUMANS && s.d[me].used) {
        const ar_drone_t *d = &s.d[me];
        o->me     = (uint8_t)(!d->alive ? 1u : d->reload_ms ? 2u : 3u);
        o->me_hp  = (uint8_t)d->hp;
        o->ammo   = d->ammo;
        o->lvl    = d->lvl;
        o->alt_m  = (uint8_t)(d->z / 1000);
    }
    o->p2 = pl[1].online;
    o->p3 = pl[2].online;
}

void app_oled_draw(const app_oled_t *o)
{
    oled_text(0, 0, "POWER STATION WARS", 1);
    if (o->phase == AP_LOBBY) {
        oled_text(0, 9, o->test ? "LOBBY (test)" : "LOBBY - host: start", 1);
    } else if (o->phase == AP_COUNT) {
        oled_printf(0, 9, "GET READY  %u", o->count);
    } else if (o->phase == AP_PLAY) {
        oled_printf(0, 9, "MATCH %2u:%02u", o->left / 60u, o->left % 60u);
    } else {
        oled_printf(0, 9, "OVER: %s", o->winner < AR_TEAMS ? TEAM_NAME[o->winner] : "no winner");
    }
    for (unsigned t = 0; t < AR_TEAMS; t++) {
        char hp[8] = "--";
        if (o->hp[t] >= 0) { snprintf(hp, sizeof hp, "%d", o->hp[t]); }
        oled_printf(0, 20 + 9 * (int)t, "%-7s %3s %-9.9s", TEAM_NAME[t], hp,
                    o->holder[t] >= 0 ? pl[o->holder[t]].name : "-");
    }
    if (o->me == 3) {
        oled_printf(0, 48, "HP%3u AMMO %u L%u %2um", o->me_hp, o->ammo, o->lvl, o->alt_m);
    } else if (o->me == 2) {
        oled_printf(0, 48, "HP%3u RELOAD L%u %2um", o->me_hp, o->lvl, o->alt_m);
    } else {
        oled_text(0, 48, o->me == 1 ? "SHOT DOWN" : "watching", 1);
    }
    oled_printf(0, 56, "+ %-9.9s %-9.9s", o->p2 ? pl[1].name : "-", o->p3 ? pl[2].name : "-");
}

void app_draw(void)
{
    app_oled_t o;
    memset(&o, 0, sizeof o);
    app_oled_take(&o);
    app_oled_draw(&o);
}
