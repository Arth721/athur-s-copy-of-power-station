#!/usr/bin/env python3
"""
test_app.py - host checks for the board's game: app.c (the lobby) around
arena/arena.c (the match), compiled with the PC's gcc into sitl.dll - the very
C the firmware runs - and driven line by line as the shell would.

    python projects2026_arm/20_Drone_Shooting_Range/host/test_app.py
(or host\\run.bat).  arena/test_arena.py checks the rules themselves; this
checks what the board adds: three players (two via "@1 " and "@2 "), no bots
(AR_BOTS_PER_TEAM 0 in app.c), the administrator, the frames the station
needs, the board's own controls, and that a whole match fits the board's
serial line.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sitl  # noqa: E402

PASS = FAIL = 0
TEAMS = ("YANDEX", "BEELINE", "UCELL")


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
    else:
        FAIL += 1
    print(("ok    " if ok else "FAIL  ") + name + (f"   ({detail})" if detail else ""))


def key(k, down, p=None):
    body = f"KEY,{k},{1 if down else 0}"
    cs = 0
    for b in body.encode():
        cs ^= b
    line = f"${body}*{cs:02X}"
    return line if p is None else f"@{p} {line}"


class T:
    def __init__(self, seed=0x2026):
        self.lib = LIB
        self.b = sitl.Board(LIB, seed)
        self.frames = []

    def say(self, text):
        return self.b.line(text)

    def hold(self, k, ms, p=None):
        """Hold a key as the station does: down, renewed every 200 ms, then up."""
        cycles = []
        for _ in range(ms // 200):
            self.say(key(k, 1, p))
            cycles += self.run(200)
        self.say(key(k, 0, p))
        return cycles

    def run(self, ms, keep=False):
        """Step ms of app time, a telemetry cycle every 100 ms; returns the cycles."""
        cycles = []
        for i in range(ms // sitl.APP_MS):
            self.b.step()
            if (i + 1) % (sitl.TEL_MS // sitl.APP_MS) == 0:
                cyc = [f.decode() for f in self.b.cycle()]
                cycles.append(cyc)
        if keep:
            self.frames = cycles
        return cycles

    def last(self, name, cycles=None):
        """The fields of the last frame `name` in the given cycles (or a fresh one)."""
        cycles = cycles if cycles is not None else self.run(100)
        for cyc in reversed(cycles):
            for f in reversed(cyc):
                if f.split(",")[0] == name:
                    return f.split(",")[1:]
        return None

    def all(self, name, cycles):
        return [f.split(",")[1:] for cyc in cycles for f in cyc if f.split(",")[0] == name]

    def player(self, p):
        buf = sitl.ctypes.create_string_buffer(16)
        v = self.lib.sitl_player(p, buf, 16)
        return {"slot": v & 0xFF, "online": v >> 8, "name": buf.value.decode()}

    def drn(self, slot, cycles=None):
        """The drone's last DRN, with its last DST folded in, in the old one-frame
        order: slot,team,bot,alive,x,y,z,hdg,af,ar,hp,flags,band,resp,ammo,kills,
        deaths,tdmg,lvl,pitch,dance,cool."""
        cycles = cycles if cycles is not None else self.run(100)
        fast = slow = None
        for cyc in reversed(cycles):
            for f in cyc:
                v = f.split(",")
                if v[0] == "DRN" and int(v[1]) == slot and fast is None:
                    fast = [int(x) for x in v[1:]]
                if v[0] == "DST" and int(v[1]) == slot and slow is None:
                    slow = [int(x) for x in v[1:]]
        if fast is None:
            return None
        slow = slow or [slot, 0, 0, 0, 0, 0, 1]
        s0, alive, x, y, z, hdg, af, ar, hp, flags, band, resp, ammo, pitch, dance, cool = fast
        _, team, bot, kills, deaths, tdmg, lvl = slow
        return [s0, team, bot, alive, x, y, z, hdg, af, ar, hp, flags, band, resp, ammo, kills, deaths, tdmg, lvl,
                pitch, dance, cool]


def test_lobby():
    t = T()
    p0, p1 = t.player(0), t.player(1)
    check("boot: player 0 (the host, at the board) flies for Yandex", p0 == {"slot": 0, "online": 1, "name": "Player1"},
          f"{p0}")
    check("boot: player 1 is not there yet", p1["online"] == 0 and p1["slot"] == 255, f"{p1}")
    cyc = t.run(800)
    names = {f.split(",")[0] for c in cyc for f in c}
    check("frames: the roster (PLY PLR LOB), the map (CITY) and the match (ARN..AEN)",
          {"PLY", "PLR", "LOB", "CITY", "ARN", "TWR", "PIK", "DRN", "AEN"} <= names, f"{sorted(names)}")
    check("name: the host renames", "is now Aziz" in t.say("name Aziz") and t.player(0)["name"] == "Aziz")
    r = t.say("@1 join Bob")
    check("@1 join: player 1 arrives, takes the first free station (Beeline)",
          t.player(1) == {"slot": 1, "online": 1, "name": "Bob"} and "BEELINE" in r, r)
    check("name: two players cannot share a name", "taken" in t.say("@1 name aziz"))
    check("name: a bot's name is refused", "name:" in t.say("@1 name Y-bot1"))
    check("@1 start: only the host starts", "only the host" in t.say("@1 start"))
    r = t.say("bots 2")
    check("bots: none in this build", "no bots" in r, r)
    check("bot / unbot: none either", "no bots" in t.say("bot ucell") and "no bots" in t.say("unbot ucell"))
    r = t.say("@2 join Cem")
    check("@2 join: player 2 arrives, takes the last free station (Ucell)",
          t.player(2) == {"slot": 2, "online": 1, "name": "Cem"} and "UCELL" in r, r)
    check("name: player 2 cannot take player 1's name either", "taken" in t.say("@2 name bob"))
    check("@2 start: only the host starts", "only the host" in t.say("@2 start"))
    r = t.say("@2 watch")
    check("@2 watch: Ucell is free again", t.player(2)["slot"] == 255, r)
    r = t.say("team ucell")
    check("team: the host moves to Ucell", "Aziz flies for UCELL" == r and t.player(0)["slot"] == 2, r)
    r = t.say("@1 team ucell")
    check("team: a station with a player is refused", "already has a player" in r, r)
    r = t.say("@1 team yandex")
    check("team: player 1 moves to Yandex", t.player(1)["slot"] == 0, r)
    cyc = t.run(800)
    plr = {int(v[0]): v for v in t.all("PLR", cyc)}
    check("roster: the two flying players in PLR, no bots", len(plr) == 2 and plr[0][4] == "Bob" and plr[2][4] == "Aziz",
          f"{sorted(plr)}")
    ply = {int(v[0]): v for v in t.all("PLY", cyc)}
    check("roster: PLY tells each player its slot (station.py makes it $YOU)",
          ply[0][1:] == ["2", "1", "Aziz"] and ply[1][1:] == ["0", "1", "Bob"] and ply[2][1:] == ["255", "1", "Cem"],
          f"{ply}")
    lob = t.all("LOB", cyc)[-1]
    check("roster: LOB names the host, says a match can start, 1 watching", lob[:3] == ["Aziz", "1", "1"], f"{lob}")
    r = t.say("@2 team beeline")
    check("@2 team beeline: player 2 flies for Beeline", t.player(2)["slot"] == 1, r)
    check("help", t.b.lib.sitl_line(b"help", t.b.reply, 200) == sitl.LINE_HELP)
    check("an unknown command says so", t.say("fly me to the moon").startswith("unknown"))
    check("who", "UCELL Aziz" in t.say("who"))
    return t


def test_match(t):
    r = t.say("start")
    check("start: the countdown", "starts in 3 s" in r, r)
    check("team: no moving during a match", "not during" in t.say("@1 team beeline"))
    cyc = t.run(3200)
    arn = t.last("ARN", cyc)
    check("after 3 s: the match is on", arn[1] == "2", f"{arn}")
    drn = t.all("DRN", cyc[-1:])
    check("3 drones: the 3 players", len(drn) == 3, f"{len(drn)}")
    dst = t.all("DST", cyc[-10:])
    check("DRN carries 16 fields every cycle, DST the 7 slow ones (all drones within 1 s)",
          all(len(d) == 16 for d in drn) and all(len(d) == 7 for d in dst) and len({d[0] for d in dst}) == 3,
          f"{len({d[0] for d in dst})} drones in DST")
    p0 = t.drn(1)
    p1 = t.drn(1, t.hold("w", 800, p=2))
    d = ((p1[4] - p0[4]) ** 2 + (p1[5] - p0[5]) ** 2) ** 0.5
    check("@2 W for 0.8 s moves player 2's drone (Beeline, slot 1)", d > 150, f"{d / 100:.1f} m")
    t0 = t.drn(0)
    t1 = t.drn(0, t.hold("w", 800, p=1))
    d = ((t1[4] - t0[4]) ** 2 + (t1[5] - t0[5]) ** 2) ** 0.5
    check("@1 W for 0.8 s moves player 1's drone ~2 m (9 m/s^2, 0.12 s tilt lag)", d > 150, f"{d / 100:.1f} m")
    a0 = t.drn(2)
    a1 = t.drn(2, t.hold("w", 800))
    d = ((a1[4] - a0[4]) ** 2 + (a1[5] - a0[5]) ** 2) ** 0.5
    check("$KEY,w (no prefix) moves player 0's drone (Ucell, slot 2)", d > 150, f"{d / 100:.1f} m")
    # the board's joystick and button A
    b0 = t.drn(2)
    t.lib.sitl_pins(0, 100, 0, 0)
    b1 = t.drn(2, t.run(800))
    t.lib.sitl_pins(0, 0, 0, 0)
    d = ((b1[4] - b0[4]) ** 2 + (b1[5] - b0[5]) ** 2) ** 0.5
    check("the board's joystick flies player 0", d > 150, f"{d / 100:.1f} m")
    before = int(t.drn(2)[14])
    t.lib.sitl_pins(0, 0, 1, 0)
    cyc = t.run(1200)
    t.lib.sitl_pins(0, 0, 0, 0)
    ammo = t.drn(2, cyc)[14]
    shot = any(f.startswith("ABL") for c in cyc for f in c)
    check("the board's button A fires", shot and ammo < before, f"ammo {before} -> {ammo}")
    t.lib.sitl_pins(0, 0, 0, 1000)
    z = t.drn(2, t.run(6000))[6]
    t.lib.sitl_pins(0, 0, 0, 1000)
    check("the board's knob sets the altitude (full: 30 m)", abs(z - 3000) < 150, f"{z / 100:.1f} m")
    r = t.say("@1 leave")
    check("@1 leave mid-match: the drone waits for them", t.player(1)["slot"] == 0 and t.player(1)["online"] == 0, r)
    r = t.say("reset")
    check("reset: back to the lobby, the absent player's station freed",
          t.player(1)["slot"] == 255 and t.last("ARN")[1] == "0", r)


def test_full_match_and_serial():
    """A whole match, three players, the host firing all the time (button A)
    and the others idle at home: it must end (by the clock, 10 min), leave a
    results table, and fit the board's 115 200 baud line."""
    t = T(seed=7)
    t.say("@1 join Bob")
    t.say("@2 join Cem")
    t.say("start")
    t.lib.sitl_pins(0, 0, 1, 0)
    sizes, longest, over = [], 0, None
    city_seen, n_city = set(), None
    for second in range(660):
        cyc = t.run(1000)
        for c in cyc:
            sizes.append(sum(len(f) + 6 for f in c))       # $ *CS \r\n
            for f in c:
                longest = max(longest, len(f))
                v = f.split(",")
                if v[0] == "CITY":
                    city_seen.add(int(v[1]))
                    n_city = int(v[2])
        arn = t.last("ARN", cyc)
        if arn and arn[1] == "3":
            over = second
            break
    t.lib.sitl_pins(0, 0, 0, 0)
    check("a match ends (a station left standing, or 10 minutes)", over is not None, f"{over} s")
    res = t.all("RES", t.run(2100))                   # the roster repeats every 2 s
    check("... and the RES table comes (3 rows)", len({r[1] for r in res}) == 3, f"{res[-3:] if res else res}")
    check("the whole map goes out, a few frames a cycle", n_city and len(city_seen) == n_city,
          f"{len(city_seen)} of {n_city}")
    check("no frame body longer than the board's 120-byte buffer", longest < 120, f"{longest}")
    avg = sum(sizes) / len(sizes)
    big = sorted(sizes)[int(len(sizes) * 0.95)]
    hz = 11520 / avg
    check("a cycle averages under 1.4 KB (>= ~8 Hz at 115 200 baud)", avg < 1400,
          f"avg {avg:.0f} B, 95% {big} B -> ~{min(10.0, hz):.1f} cycles/s")
    t.lib.sitl_display()
    lit = sum(bin(t.lib.sitl_page(p)[x]).count("1") for p in range(8) for x in range(128))
    check("the OLED shows the match", lit > 200, f"{lit} pixels")


if __name__ == "__main__":
    LIB = sitl.load()
    t = test_lobby()
    test_match(t)
    test_full_match_and_serial()
    print(f"\n{PASS} of {PASS + FAIL} checks pass")
    sys.exit(1 if FAIL else 0)
