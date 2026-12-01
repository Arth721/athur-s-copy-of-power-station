#!/usr/bin/env python3
"""
test_fuzz.py - requirement R9: random input never breaks the game.

90 000 app steps (30 min of game time at 20 ms) of the board's own C
(app.c + arena/arena.c, in sitl.dll), fed at random, as a careless or hostile
station and player could:
  - $KEY frames for player 0 and, with "@1 " or "@2 ", players 1 and 2: real keys, junk keys,
    bad checksums, half frames;
  - lobby commands with random arguments (join, leave, name, team, watch,
    bots, bot, unbot, start, test, reset), from either player;
  - garbage lines: random printable bytes, cut to the shell's 47 characters;
  - the board's own stick, buttons and knob, also outside their ranges.
Every telemetry cycle (every 100 ms) is checked: each frame known, short
enough for the board's 120-byte buffer, and every field inside the range the
game allows.  R9's limit: 0 out-of-range states.

    python projects2026_arm/20_Drone_Shooting_Range/host/test_fuzz.py [steps] [seed]
"""

import os
import random
import string
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sitl  # noqa: E402

STEPS = int(sys.argv[1]) if len(sys.argv) > 1 else 90000
SEED = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
LIM_CM = 12800                       # the city's edge (arena.h AR_LIM, cm)
KEYS = ("w", "a", "s", "d", "UP", "DOWN", "LEFT", "RIGHT", "ENTER", "1", "2", "3", "4", "5", "q", "e", "t", "?")
NAMES = {"ARN", "TWR", "PIK", "DRN", "DST", "AEV", "ABL", "AEN", "CITY", "TWP", "PKP", "PLY", "PLR", "LOB", "RES"}
EVENTS = {"?", "HIT", "KILL", "TOWER", "FALL", "SPAWN", "START", "GO", "OVER", "HEAL", "UPGRADE", "PICKUP"}
NAME_CHARS = set(string.ascii_letters + string.digits + "_-")

rng = random.Random(SEED)
bad = []                              # (step, what)


def fail(step, what):
    if len(bad) < 20:
        print(f"  out of range at step {step}: {what}")
    bad.append((step, what))


def framed(body):
    cs = 0
    for b in body.encode():
        cs ^= b
    return f"${body}*{cs:02X}"


def random_line():
    r = rng.random()
    who = rng.choice(("", "", "@1 ", "@2 "))
    if r < 0.70:                                          # a key, as the station sends it
        return who + framed(f"KEY,{rng.choice(KEYS)},{rng.choice('01')}")
    if r < 0.78:                                          # a broken key frame
        body = f"KEY,{rng.choice(KEYS + ('', 'x' * 30, ',,'))},{rng.choice(('0', '1', '2', '', '11'))}"
        line = framed(body)
        cut = rng.choice((len(line), rng.randrange(1, len(line) + 1)))
        if rng.random() < 0.5:
            line = line[:-2] + rng.choice(("00", "ZZ", "FF"))
        return who + line[:cut]
    if r < 0.93:                                          # a command
        arg = rng.choice(("", "yandex", "beeline", "ucell", "narnia", "0", "1", "2", "3", "-1", "99999999999",
                          "".join(rng.choice(string.printable[:94]) for _ in range(rng.randrange(0, 20)))))
        cmd = rng.choice(("join", "leave", "name", "team", "watch", "bots", "bot", "unbot", "start", "test",
                          "reset", "who", "help", "bots ucell", "bots yandex", "name Y-bot1", "@9 join", "@1"))
        return who + (cmd + " " + arg).strip()
    return "".join(rng.choice(string.printable[:95]) for _ in range(rng.randrange(0, 80)))


def ints(f, n, step, name):
    if len(f) != n:
        fail(step, f"{name}: {len(f)} fields, not {n}: {f}")
        return None
    try:
        return [int(x) for x in f]
    except ValueError:
        fail(step, f"{name}: not integers: {f}")
        return None


def within(step, name, field, v, lo, hi):
    if not lo <= v <= hi:
        fail(step, f"{name} {field} = {v}, outside {lo}..{hi}")


def check_cycle(step, cyc):
    names = [f.split(",")[0] for f in cyc]
    match = {"ARN", "TWR", "PIK", "DRN", "DST", "AEV", "ABL", "AEN"}
    if not names or names[0] != "ARN" or "AEN" not in names or \
            any(n in match for n in names[names.index("AEN") + 1:]):
        fail(step, f"a cycle not ARN ... AEN (then roster and map only): {names}")
    slots, bullets = set(), 0
    for f in cyc:
        if len(f) >= 120 or any(not (32 <= ord(c) < 127) for c in f):
            fail(step, f"frame too long or not printable: {f!r}")
            continue
        v = f.split(",")
        name, a = v[0], v[1:]
        if name not in NAMES:
            fail(step, f"unknown frame {f!r}")
        elif name == "ARN":
            x = ints(a, 7, step, name)
            if x:
                within(step, name, "phase", x[1], 0, 3)
                within(step, name, "count_ds", x[2], 0, 30)
                within(step, name, "play_ds", x[3], 0, 6000)
                within(step, name, "standing", x[4], 0, 3)
                if x[5] != 255:
                    within(step, name, "winner", x[5], 0, 2)
                within(step, name, "test", x[6], 0, 1)
        elif name == "TWR":
            x = ints(a, 4, step, name)
            if x:
                within(step, name, "team", x[0], 0, 2)
                within(step, name, "active", x[1], 0, 1)
                within(step, name, "hp", x[2], 0, 100)
                within(step, name, "place", x[3], 0, 3)
        elif name == "DRN":      # slot,alive,x,y,z,hdg,af,ar,hp,flags,band,resp,ammo,pitch,dance,cool
            x = ints(a, 16, step, name)
            if x:
                slot = x[0]
                within(step, name, "slot", slot, 0, 2)      # the board: 3 players, no bots
                if slot in slots:
                    fail(step, f"DRN slot {slot} twice in one cycle")
                slots.add(slot)
                within(step, name, "alive", x[1], 0, 1)
                within(step, name, "x", x[2], -LIM_CM, LIM_CM)
                within(step, name, "y", x[3], -LIM_CM, LIM_CM)
                within(step, name, "z", x[4], 0, 4500)
                within(step, name, "hdg", x[5], 0, 3599)
                within(step, name, "hp", x[8], 0, 100)
                if x[9] & ~14:
                    fail(step, f"DRN flags = {x[9]}")
                within(step, name, "band", x[10], 0, 4)
                within(step, name, "respawn_ds", x[11], 0, 20)
                within(step, name, "ammo", x[12], 0, 8)
                within(step, name, "pitch", x[13], -230, 355)
                within(step, name, "dance_ds", x[14], 0, 26)
                within(step, name, "cool_cs", x[15], 0, 45)
        elif name == "DST":      # slot,team,bot,kills,deaths,tdmg,lvl
            x = ints(a, 7, step, name)
            if x:
                within(step, name, "slot", x[0], 0, 2)
                within(step, name, "team", x[1], 0, 2)
                within(step, name, "bot", x[2], int(x[0] >= 3), int(x[0] >= 3))
                within(step, name, "lvl", x[6], 1, 3)
        elif name == "ABL":
            if len(a) % 6:
                fail(step, f"ABL: {len(a)} fields, not a multiple of 6")
                continue
            x = ints(a, len(a), step, name)
            for i in range(0, len(x or []), 6):
                bullets += 1
                within(step, name, "team", x[i + 1], 0, 2)
                within(step, name, "x", x[i + 2], -LIM_CM - 800, LIM_CM + 800)   # arena.c: gone 8 m past the edge
                within(step, name, "y", x[i + 3], -LIM_CM - 800, LIM_CM + 800)
                within(step, name, "z", x[i + 4], -500, 6000)
                within(step, name, "lvl", x[i + 5], 1, 3)
        elif name == "AEV":
            if not a or a[0] not in EVENTS:
                fail(step, f"AEV kind {a[:1]}")
        elif name == "PLY":
            if len(a) != 4:
                fail(step, f"PLY: {a}")
                continue
            if a[1] != "255":
                within(step, name, "slot", int(a[1]), 0, 2)
            if not (1 <= len(a[3]) <= 12 and set(a[3]) <= NAME_CHARS):
                fail(step, f"PLY name {a[3]!r}")
        elif name == "PLR":
            within(step, name, "slot", int(a[0]), 0, 8)
            within(step, name, "team", int(a[1]), 0, 2)
    if len(slots) > 9:
        fail(step, f"{len(slots)} drones")
    if bullets > 24:
        fail(step, f"{bullets} bullets in flight")


def main():
    lib = sitl.load()
    b = sitl.Board(lib, seed=SEED)
    phases = [0, 0, 0, 0]
    matches, last_ms = 0, None
    per_cycle = sitl.TEL_MS // sitl.APP_MS
    for step in range(STEPS):
        r = rng.random()
        if r < 0.15:
            b.line(random_line()[:47])                    # the board's shell keeps 47 characters
        if r > 0.995:
            lib.sitl_pins(rng.randint(-150, 150), rng.randint(-150, 150), rng.randint(0, 255),
                          rng.randint(-100, 5000))
        if phases[0] + phases[1] + phases[2] + phases[3] and rng.random() < 0.0004:
            b.line(rng.choice(("start", "test", "@1 join", "@2 join")))   # keep matches coming
        b.step()
        if (step + 1) % per_cycle == 0:
            cyc = [f.decode("ascii", "replace") for f in b.cycle()]
            check_cycle(step, cyc)
            arn = next((f.split(",") for f in cyc if f.startswith("ARN,")), None)
            if arn:
                ph, ms = int(arn[2]), int(arn[1])
                phases[ph] += 1
                if last_ms is not None and ph == 2 and ms <= last_ms:
                    fail(step, f"the match clock stopped: {last_ms} -> {ms}")
                if ph == 1 and phase_prev == 0:
                    matches += 1
                phase_prev, last_ms = ph, ms
            else:
                phase_prev = 0
        if step == 0:
            phase_prev = 0
    cyc_total = sum(phases)
    print(f"{STEPS} steps ({STEPS * sitl.APP_MS / 60000:.0f} min of game time), seed {SEED}: "
          f"{matches} matches started; cycles in lobby {phases[0]}, countdown {phases[1]}, "
          f"match {phases[2]} ({phases[2] / 600:.1f} min), over {phases[3]}")
    ok = not bad and phases[2] > cyc_total // 4
    print(("ok    " if not bad else "FAIL  ") + f"R9: out-of-range states: {len(bad)} (limit 0)")
    print(("ok    " if phases[2] > cyc_total // 4 else "FAIL  ") +
          f"... with at least a quarter of the time in a match ({100 * phases[2] / max(1, cyc_total):.0f} %)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
