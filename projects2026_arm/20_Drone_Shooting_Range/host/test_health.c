/*
 * host/test_health.c - the template's watchdog bookkeeping (health.c, lesson
 * 19's, unchanged), compiled with the PC's gcc.  The game's own checks are
 * test_app.py (the lobby + arena.c through sitl.dll) and test_relay.py
 * (the two-laptop route).  run.bat runs all three.
 */
#include <stdio.h>
#include "health.h"

static int failures, checks;
#define CHECK(cond, ...) do { int ok_ = (cond); checks++; printf("%s  ", ok_ ? "ok   " : "FAIL "); \
                              printf(__VA_ARGS__); printf("\n"); if (!ok_) { failures++; } } while (0)

int main(void)
{
    health_t h;
    health_init(&h, 4, 1500, 0);
    int v = -1;
    /* Main.c's rates: input 10 ms, app 20 ms, display 150 ms, telem 100 ms; checks every 250 ms */
    for (uint32_t now = 10; now <= 1000; now += 10) {
        health_beat(&h, 0);
        if (now % 20 == 0)  { health_beat(&h, 1); }
        if (now % 150 == 0) { health_beat(&h, 2); }
        if (now % 100 == 0) { health_beat(&h, 3); }
        if (now % 250 == 0) { v = health_check(&h, now); }
    }
    CHECK(v == HEALTH_FEED && h.feeds == 4u, "health: all beating at Main.c's rates -> %lu feeds in 1 s",
          (unsigned long)h.feeds);
    for (uint32_t now = 1010; now <= 3000; now += 10) {
        health_beat(&h, 0);                       /* app, display and telem stopped */
        if (now % 250 == 0) { v = health_check(&h, now); }
    }
    CHECK(v == HEALTH_FORCE && h.missing == 0x0Eu, "health: tasks stopped -> no feed, then FORCE (missing 0x%02lX)",
          (unsigned long)h.missing);
    printf("\n%d of %d checks pass\n", checks - failures, checks);
    return failures ? 1 : 0;
}
