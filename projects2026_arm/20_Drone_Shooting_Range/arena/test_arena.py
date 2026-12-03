#!/usr/bin/env python3
"""
test_arena.py - checks for POWER STATION WARS: the rules in arena.c, through
the same DLL the server runs, and the server itself over real TCP - including
the ways a network goes wrong.

    python projects2026_arm/20_Drone_Shooting_Range/arena/test_arena.py

Builds arena.dll if it is stale (gcc on PATH).  Prints one line a check and
exits 1 if any fails.
"""

import os
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server as S  # noqa: E402

FAILS = []
COUNT = [0]


def check(name, ok, detail=""):
    COUNT[0] += 1
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + (f"   ({detail})" if detail else ""))
    if not ok:
        FAILS.append(name)


def parse(b):
    return b.decode("ascii").split(",")


DRN_ALL = ("slot", "team", "bot", "alive", "x", "y", "z", "hdg", "af", "ar", "hp", "flags",
           "band", "resp", "ammo", "kills", "deaths", "tdmg", "lvl", "pitch", "dance", "cool")
DRN = {k: i for i, k in enumerate(DRN_ALL)}
# on the wire (2026-12-01): DRN every cycle, DST (the slow numbers) when they change, and every 1 s
DRN_FAST = ("slot", "alive", "x", "y", "z", "hdg", "af", "ar", "hp", "flags", "band", "resp", "ammo",
            "pitch", "dance", "cool")
DST_KEYS = ("slot", "team", "bot", "kills", "deaths", "tdmg", "lvl")


class Sim:
    """The DLL on simulated time, 20 ms steps; telemetry read every 60 ms."""

    def __init__(self, seed=7):
        self.g = S.Game(seed)
        self.lib = self.g.lib
        self.t = 0
        self.events = []          # (t_ms, type, a, b, v)
        self.drn = {}             # slot -> the last DRN + DST fields, as ints, in DRN_ALL's order
        self.dst = {}             # slot -> the last DST fields
        self.pik = None           # the last PIK fields
        self.bullets = []         # the last ABL bullets: (id, team, x, y, z, lvl)
        self.held = set()

    def key(self, slot, k, down, t=None):
        return self.lib.arena_key(slot, S.frame(f"KEY,{k},{1 if down else 0}").strip(), self.t if t is None else t)

    def hold(self, slot, k):
        self.held.add((slot, k))
        self.key(slot, k, True)

    def let_go(self, slot, k):
        self.held.discard((slot, k))
        self.key(slot, k, False)

    def tap(self, slot, k):
        self.key(slot, k, True)
        self.key(slot, k, False)

    def run(self, ms, until=None):
        end = self.t + ms
        while self.t < end:
            self.t += 20
            self.lib.arena_step(20, self.t)
            if self.t % 200 == 0:                        # the station renews held keys
                for slot, k in self.held:
                    self.key(slot, k, True)
            if self.t % 60 == 0:
                self.read()
            if until and until(self):
                self.read()                              # the events of the last steps too
                return True
        return False

    def read(self):
        self.bullets = []
        for f in self.g.telemetry():
            v = parse(f)
            if v[0] == "AEV":
                self.events.append((self.t, v[1], int(v[2]), int(v[3]), int(v[4])))
            elif v[0] == "DST":
                n = dict(zip(DST_KEYS, (int(x) for x in v[1:])))
                self.dst[n["slot"]] = n
                if n["slot"] in self.drn:
                    for key in DST_KEYS[1:]:
                        self.drn[n["slot"]][DRN[key]] = n[key]
            elif v[0] == "DRN":
                n = dict(zip(DRN_FAST, (int(x) for x in v[1:])))
                n.update(self.dst.get(n["slot"], {"team": 0, "bot": 0, "kills": 0, "deaths": 0, "tdmg": 0, "lvl": 1}))
                self.drn[n["slot"]] = [n[k] for k in DRN_ALL]
            elif v[0] == "PIK":
                self.pik = [int(x) for x in v[1:]]
            elif v[0] == "ABL":
                n = [int(x) for x in v[1:]]
                self.bullets += [tuple(n[i:i + 6]) for i in range(0, len(n) - 5, 6)]

    def d(self, slot, field):
        return self.drn[slot][DRN[field]]

    def ev(self, kind, **kw):
        out = []
        for t, k, a, b, v in self.events:
            if k == kind and all({"a": a, "b": b, "v": v}[n] == val for n, val in kw.items()):
                out.append((t, a, b, v))
        return out

    def start(self):
        r = self.lib.arena_start()
        self.run(S_COUNT + 40)
        return r


S_COUNT = 3000
BEELINE, UCELL = (-79674, -46000), (79674, -46000)
FIRE = "SPACE"
NO_PITCH = -999                     # arena_test_set: leave the gun's pitch alone


def two_players():
    sim = Sim()
    sim.lib.arena_set_slot(0, 0, 0)
    sim.lib.arena_set_slot(1, 1, 0)
    sim.start()
    return sim


# ---- the city and the lobby -------------------------------------------------
def test_city():
    sim = Sim()
    city = [parse(f) for f in sim.g.city()]
    blds = [[int(x) for x in v[3:]] for v in city if v[0] == "CITY"]
    towers = [[int(x) for x in v[1:]] for v in city if v[0] == "TWP"]
    picks = [[int(x) for x in v[1:]] for v in city if v[0] == "PKP"]
    check("city: 60+ buildings, 3 towers", len(blds) >= 60 and len(towers) == 3, f"{len(blds)} buildings")
    span = max(max(abs(b[0]), abs(b[1]), abs(b[2]), abs(b[3])) for b in blds)
    check("city: twice as big - buildings out to 100+ m, all inside the 128 m edge", 10000 < span <= 12800,
          f"{span / 100:.0f} m")
    check("city: towers 92 m from the centre", all(abs((t[1] ** 2 + t[2] ** 2) ** 0.5 - 9200) < 5 for t in towers))
    check("city: roofs 8-22 m, below band 4 (24 m)", all(800 <= b[4] <= 2200 for b in blds))
    near = 0
    for t in towers:
        for b in blds:
            dx = max(b[0] - t[1], 0, t[1] - b[2])
            dy = max(b[1] - t[2], 0, t[2] - b[3])
            near += (dx * dx + dy * dy) ** 0.5 < 1300
    check("city: a clear plaza round every tower", near == 0)
    check("city: an open square in the middle", all(b[2] <= -1600 or b[0] >= 1600 or b[3] <= -1600 or b[1] >= 1600
                                                    for b in blds))
    check("pickups: heal 12 m, upgrade 18 m, heal 24 m - over the centre, as far from every station",
          [(p[1], p[2], p[3], p[4]) for p in picks] == [(0, 0, 0, 1200), (1, 0, 0, 1800), (0, 0, 0, 2400)], f"{picks}")
    check("city: the same every match", [parse(f) for f in Sim(seed=99).g.city()] == city)


def test_lobby():
    sim = Sim()
    sim.lib.arena_set_slot(0, 0, 0)
    check("start refused with one station defended", sim.lib.arena_start() == -2)
    check("a station's own slot only takes that station", sim.lib.arena_set_slot(1, 2, 0) == -1)
    sim.lib.arena_set_slot(3, 0, 1)
    check("a bot on the same station is still one station", sim.lib.arena_start() == -2)
    sim.lib.arena_set_slot(4, 2, 1)
    check("start accepted: Yandex (player + bot) vs Ucell (bot)", sim.lib.arena_start() == 0)
    check("Beeline, with nobody, is not in play", sim.g.team(1)["active"] == 0)
    check("no changing slots mid-match", sim.lib.arena_set_slot(1, 1, 0) == -1)
    sim = Sim()
    ok = [sim.lib.arena_set_slot(s, 1, 1) for s in (3, 4, 5)]
    check("a station takes 0-2 bots, not a 3rd", ok == [0, 0, -1], f"{ok}")
    check("slots 3-8 are only ever bots", sim.lib.arena_set_slot(6, 0, 0) == -1)
    check("a player's slot is never a bot (no AI pilots)", sim.lib.arena_set_slot(1, 1, 1) == -1)
    sim.lib.arena_set_slot(0, 0, 0)                               # one player ...
    for s, t in ((5, 0), (6, 0), (7, 2), (8, 2)):                 # ... and 6 bots
        sim.lib.arena_set_slot(s, t, 1)
    bots = sum(sim.g.slot(i)["bot"] for i in range(9))
    check("one player and 6 bots, the most there can be", bots == 6 and sim.g.slot(0)["bot"] == 0, f"{bots} bots")
    check("... the match starts", sim.lib.arena_start() == 0)
    sim.run(S_COUNT + 200)
    xy = sorted((d[4], d[5]) for d in sim.drn.values())
    check("... seven drones spawn apart", len(sim.drn) == 7 and len(set(xy)) == 7, f"{len(sim.drn)} drones")


# ---- the keys -----------------------------------------------------------------
def test_keys():
    sim = two_players()
    sim.lib.arena_test_place(0, 0, 40000, 4, 0)                   # over the open middle, facing north
    sim.run(100)
    y0, x0 = sim.d(0, "y"), sim.d(0, "x")
    sim.hold(0, "w")
    sim.run(1500)
    sim.let_go(0, "w")
    check("keys: W flies forward", sim.d(0, "y") - y0 > 500, f"{sim.d(0, 'y') - y0} cm")
    sim.lib.arena_test_place(0, 0, 40000, 4, 0)
    sim.run(100)
    sim.hold(0, "d")
    sim.run(1500)
    sim.let_go(0, "d")
    check("keys: D slides right (east), the heading kept", sim.d(0, "x") - x0 > 500 and sim.d(0, "hdg") == 0,
          f"dx {sim.d(0, 'x') - x0} cm, hdg {sim.d(0, 'hdg')}")
    sim.lib.arena_test_place(0, 0, 40000, 4, 0)
    sim.hold(0, "RIGHT")
    sim.run(1000)
    sim.let_go(0, "RIGHT")
    sim.run(60)
    check("keys: the right arrow turns", 300 < sim.d(0, "hdg") < 1500, f"{sim.d(0, 'hdg') / 10} deg")
    sim.hold(0, "UP")
    sim.run(2000)
    sim.let_go(0, "UP")
    sim.run(60)
    check("keys: the up arrow tilts the gun up, to 35 deg at most", sim.d(0, "pitch") == 351, f"{sim.d(0, 'pitch')}")
    sim.hold(0, "DOWN")
    sim.run(3000)
    sim.let_go(0, "DOWN")
    sim.run(60)
    check("keys: ... the down arrow down, to -22 deg", sim.d(0, "pitch") == -225, f"{sim.d(0, 'pitch')}")
    sim.tap(0, "2")
    sim.run(60)
    b2 = sim.d(0, "band")
    sim.tap(0, "e")
    sim.run(60)
    b3 = sim.d(0, "band")
    sim.tap(0, "q")
    sim.tap(0, "q")
    sim.run(60)
    check("keys: 2 picks 12 m; E one up, Q one down", (b2, b3, sim.d(0, "band")) == (1, 2, 0),
          f"{(b2, b3, sim.d(0, 'band'))}")
    ammo = sim.d(0, "ammo")
    sim.hold(0, FIRE)
    sim.run(1000)
    sim.let_go(0, FIRE)
    sim.run(60)
    shot = ammo - sim.d(0, "ammo")
    check("keys: Space fires; a shot every 0.45 s (3 in 1 s)", shot == 3, f"{shot} shots")
    sim.lib.arena_test_place(0, 0, 40000, 4, 0)
    sim.key(0, "w", True)                                          # down, and never renewed
    sim.run(2000)
    y1 = sim.d(0, "y")
    sim.run(1000)
    check("keys: a held key the station stops renewing lets go (0.6 s)", abs(sim.d(0, "y") - y1) < 400,
          f"{sim.d(0, 'y') - y1} cm")
    bad = S.frame("KEY,w,1").strip()[:-2] + b"00"
    sim.lib.arena_test_place(0, 0, 40000, 4, 0)
    sim.lib.arena_key(0, bad, sim.t)
    sim.lib.arena_key(0, b"$KEY,w,1", sim.t)
    sim.lib.arena_key(0, b"garbage" * 20, sim.t)
    sim.run(800)
    check("keys: a bad checksum, no checksum, junk: all ignored", abs(sim.d(0, "y") - 4000) < 50, f"{sim.d(0, 'y')}")
    check("keys: ? asks for the help", sim.key(0, "?", True) == S.KEY_HELP)


# ---- damage ---------------------------------------------------------------------
def test_tower():
    sim = two_players()
    check("countdown over: the match is on", sim.g.phase() == S.PLAY)
    sim.lib.arena_test_place(0, BEELINE[0], BEELINE[1] + 14000, 4, 512)   # 14 m north of Beeline, 30 m up, facing it
    sim.hold(0, FIRE)
    sim.run(700, until=lambda s: bool(s.ev("TOWER", a=1)))
    first = sim.ev("TOWER", a=1)
    check("a level-1 gun takes 10 HP off a station's core", first and first[0][3] == 90, f"{first}")
    sim.run(40000, until=lambda s: s.g.phase() == S.OVER)
    fall = sim.ev("FALL", a=1)
    check("Beeline falls, shot by Yandex's player, 2nd place", fall and fall[0][2] == 0 and fall[0][3] == 2)
    check("its drone falls with it", bool(sim.ev("KILL", a=1, b=255)))
    check("game over, Yandex wins", sim.g.phase() == S.OVER and sim.g.team(0)["place"] == 1, f"phase {sim.g.phase()}")
    td = sim.g.slot(0)["tdmg"]
    hits = len(sim.ev("TOWER", a=1))
    check("the player is credited every HP taken (100, plus what it mended meanwhile)", td >= 100 and td % 5 == 0
          and hits * 10 >= td, f"{td} HP in {hits} hits")
    n = len(sim.ev("SPAWN", a=1))
    sim.run(4000)
    check("a fallen station's drone never comes back", len(sim.ev("SPAWN", a=1)) == n and sim.g.slot(1)["alive"] == 0)


def test_levels():
    for lvl, want in ((2, 85), (3, 80)):
        sim = two_players()
        sim.lib.arena_test_set(0, -1, lvl, NO_PITCH)
        sim.lib.arena_test_place(0, BEELINE[0], BEELINE[1] + 14000, 4, 512)
        sim.hold(0, FIRE)
        sim.run(700, until=lambda s: bool(s.ev("TOWER", a=1)))
        hit = sim.ev("TOWER", a=1)
        check(f"a level-{lvl} gun takes {100 - want} HP off a station", hit and hit[0][3] == want, f"{hit[:1]}")
        sim.let_go(0, FIRE)
        if lvl == 3:
            sim.lib.arena_test_place(1, 0, 0, 2, 0)
            sim.lib.arena_test_place(0, 0, 8000, 2, 512)
            sim.events.clear()
            sim.hold(0, FIRE)
            sim.run(600, until=lambda s: bool(s.ev("HIT", a=1)))
            h = sim.ev("HIT", a=1)
            check("... but still 15 off a drone, at any level", h and h[0][3] == 85, f"{h[:1]}")


def test_pitch():
    sim = two_players()
    sim.lib.arena_test_place(0, BEELINE[0], BEELINE[1] + 14000, 3, 512)   # 24 m: under the core
    sim.hold(0, FIRE)
    sim.run(2500)
    check("gun level, 24 m: the tower's steel stops it, the core is 26-34 m",
          sim.g.team(1)["hp"] == 100 and not sim.ev("TOWER"))
    sim.lib.arena_test_set(0, -1, -1, 57)                          # 20 deg up
    sim.run(1500, until=lambda s: bool(s.ev("TOWER", a=1)))
    check("tilt the gun 20 deg up: it reaches the core from 24 m", bool(sim.ev("TOWER", a=1)), f"{sim.ev('TOWER')}")
    sim.let_go(0, FIRE)
    sim.lib.arena_test_place(1, 0, 0, 1, 0)                        # a drone 12 m up ...
    sim.lib.arena_test_place(0, 20860, 20860, 3, 640)              # ... one 24 m up, 29.5 m north-east of it
    sim.lib.arena_test_set(0, -1, -1, 0)
    sim.events.clear()
    sim.hold(0, FIRE)
    sim.run(1200)
    level = len(sim.ev("HIT", a=1))
    sim.lib.arena_test_set(0, -1, -1, -63)                         # 22 deg down
    sim.run(4000, until=lambda s: bool(s.ev("HIT", a=1)))
    check("a drone 12 m below: missed level, hit with the gun tilted down", level == 0 and bool(sim.ev("HIT", a=1)),
          f"{level} hits level")


def test_drone():
    sim = Sim()
    for i in range(3):
        sim.lib.arena_set_slot(i, i, 0)
    sim.start()
    sim.lib.arena_test_place(1, 0, -5000, 2, 0)                   # the middle of the central square
    sim.lib.arena_test_place(0, 0, 5000, 2, 512)                  # 10 m north, facing it
    sim.hold(0, FIRE)
    sim.run(8000, until=lambda s: bool(s.ev("KILL", a=1)))
    sim.let_go(0, FIRE)
    hps = [v for _t, a, _b, v in sim.ev("HIT", a=1)]
    check("each hit on a drone costs 15 HP", hps == [85, 70, 55, 40, 25, 10], f"{hps}")
    kill = sim.ev("KILL", a=1)
    check("the 7th hit shoots it down, credited to the shooter", kill and kill[0][2] == 0)
    check("kills and deaths counted", sim.g.slot(0)["kills"] == 1 and sim.g.slot(1)["deaths"] == 1)
    t_kill = kill[0][0] if kill else 0
    sim.run(2600, until=lambda s: bool(s.ev("SPAWN", a=1) and s.ev("SPAWN", a=1)[-1][0] > t_kill))
    sp = [t for t, *_ in sim.ev("SPAWN", a=1) if t > t_kill]
    dt = sp[0] - t_kill if sp else -1
    check("it comes back about 2 s later, its station standing", 1900 <= dt <= 2120, f"{dt} ms after")
    check("... with 100 HP", sim.g.slot(1)["hp"] == 100 and sim.g.slot(1)["alive"] == 1)
    sim.run(60)
    check("... shielded at first (flags & 4)", sim.d(1, "flags") & 4, f"{sim.drn.get(1)}")
    sx, sy = sim.d(1, "x") * 10, sim.d(1, "y") * 10
    sim.events.clear()
    sim.lib.arena_test_place(1, sx, sy, 2, 0)
    sim.lib.arena_test_place(0, sx, sy + 6000, 2, 512)
    sim.hold(0, FIRE)
    sim.run(700)
    check("the shield takes the hits", sim.g.slot(1)["hp"] == 100 and len(sim.ev("HIT", a=1)) >= 1)
    sim.run(3500)
    check("once it is down, the hits hurt again", sim.g.slot(1)["hp"] < 100, f"hp {sim.g.slot(1)['hp']}")


def test_three():
    sim = Sim()
    for i in range(3):
        sim.lib.arena_set_slot(i, i, 0)
    sim.start()
    sim.lib.arena_test_set(0, -1, 3, NO_PITCH)
    sim.lib.arena_test_place(0, BEELINE[0], BEELINE[1] + 14000, 4, 512)
    sim.hold(0, FIRE)
    sim.run(30000, until=lambda s: bool(s.ev("FALL", a=1)))
    sim.let_go(0, FIRE)
    check("first station to fall takes 3rd place", sim.g.team(1)["place"] == 3)
    check("two stand: the match goes on", sim.g.phase() == S.PLAY)
    sim.lib.arena_test_place(0, UCELL[0], UCELL[1] + 14000, 4, 512)
    sim.hold(0, FIRE)
    sim.run(30000, until=lambda s: s.g.phase() == S.OVER)
    t = [sim.g.team(i)["place"] for i in range(3)]
    check("Yandex 1st, Ucell 2nd, Beeline 3rd", t == [1, 3, 2], f"{t}")


# ---- the new rules: mending, pickups, the dance ------------------------------------
def test_regen():
    sim = two_players()
    sim.lib.arena_test_tower(1, 50)
    sim.run(1480)
    a = sim.g.team(1)["hp"]
    sim.run(60)
    b = sim.g.team(1)["hp"]
    sim.run(1500)
    c = sim.g.team(1)["hp"]
    check("a station mends 5 HP every 1.5 s", (a, b, c) == (50, 55, 60), f"{(a, b, c)}")
    sim.lib.arena_test_tower(1, 98)
    sim.run(3100)
    check("... up to 100, no further", sim.g.team(1)["hp"] == 100)


def test_pickups():
    sim = two_players()
    sim.lib.arena_test_place(0, 60000, 60000, 4, 0)                # out of the way
    sim.lib.arena_test_place(1, -60000, 60000, 4, 0)
    sim.run(2900)
    early = len(sim.ev("PICKUP", b=0))
    sim.run(200)
    heals = sim.ev("PICKUP", b=0)
    check("a heal appears 3 s after GO", early == 0 and len(heals) == 1, f"{heals}")
    sim.run(2000)
    up = sim.ev("PICKUP", b=1)
    check("the upgrade appears 5 s after GO, over the centre at 18 m", len(up) == 1 and up[0][1] == 1, f"{up}")
    sim.run(5000)
    heals = sim.ev("PICKUP", b=0)
    check("heals keep coming, 2 out at most", len(heals) == 2 and sim.pik[0] == 1 and sim.pik[2] == 1,
          f"{len(heals)} heals, PIK {sim.pik}")
    check("one upgrade at a time", len(sim.ev("PICKUP", b=1)) == 1 and sim.pik[1] == 1)
    # take the upgrade: 18 m over the centre
    sim.lib.arena_test_place(0, 0, 0, 2, 0)
    sim.run(100)
    check("fly into the upgrade: weapon level 2", sim.g.slot(0)["lvl"] == 2 and bool(sim.ev("UPGRADE", a=0, v=2)))
    sim.lib.arena_test_place(0, 60000, 60000, 4, 0)
    sim.run(5100, until=lambda s: s.pik and s.pik[1] == 1)
    sim.lib.arena_test_place(0, 0, 0, 2, 0)
    sim.run(100)
    check("... again: level 3", sim.g.slot(0)["lvl"] == 3)
    sim.lib.arena_test_place(0, 60000, 60000, 4, 0)
    sim.run(5100, until=lambda s: s.pik and s.pik[1] == 1)
    sim.lib.arena_test_place(0, 0, 0, 2, 0)
    sim.run(100)
    check("... level 3 is the top: the upgrade stays for someone else", sim.g.slot(0)["lvl"] == 3 and sim.pik[1] == 1)
    # a heal: only when hurt
    sim.lib.arena_test_place(0, 0, 0, 1, 0)                        # the 12 m heal, at full HP
    sim.run(100)
    check("a drone at full HP leaves a heal where it is", sim.pik[0] == 1)
    sim.lib.arena_test_set(0, 30, -1, NO_PITCH)
    sim.run(100)
    check("... a hurt one takes it: +40 HP", sim.g.slot(0)["hp"] == 70 and sim.pik[0] == 0
          and bool(sim.ev("HEAL", a=0, v=70)), f"hp {sim.g.slot(0)['hp']}")
    # shot down: the weapon goes back to level 1
    sim.lib.arena_test_set(0, 15, -1, NO_PITCH)
    sim.lib.arena_test_place(0, 0, -15000, 2, 0)
    sim.lib.arena_test_place(1, 0, -7000, 2, 512)
    sim.hold(1, FIRE)
    sim.run(1500, until=lambda s: bool(s.ev("KILL", a=0)))
    sim.let_go(1, FIRE)
    check("shot down, the weapon is lost: level 1 again", sim.g.slot(0)["lvl"] == 1 and bool(sim.ev("KILL", a=0)))


def test_dance():
    sim = two_players()
    sim.lib.arena_test_place(0, 0, 40000, 4, 0)
    sim.tap(0, "t")
    sim.run(100)
    check("T: the drone dances (flags & 8)", sim.d(0, "flags") & 8 and sim.d(0, "dance") > 20, f"{sim.drn[0]}")
    y = sim.d(0, "y")
    ammo = sim.d(0, "ammo")
    sim.hold(0, "w")
    sim.hold(0, FIRE)
    sim.run(1500)
    check("... no flying and no shooting while it dances", abs(sim.d(0, "y") - y) < 30 and sim.d(0, "ammo") == ammo,
          f"moved {sim.d(0, 'y') - y} cm, ammo {sim.d(0, 'ammo')}")
    sim.run(1200)
    check("... about 2.6 s, then it flies again", not sim.d(0, "flags") & 8 and sim.d(0, "ammo") < ammo)
    sim.let_go(0, "w")
    sim.let_go(0, FIRE)


def test_test_match():
    """`test`: one player, no bots, every tower a target."""
    sim = Sim()
    sim.lib.arena_set_slot(0, 0, 0)
    check("test match: a normal start needs two stations", sim.lib.arena_start() == -2)
    check("test match: one player is enough", sim.lib.arena_start_test() == 0)
    sim.run(S_COUNT + 100)
    arn = [parse(f) for f in sim.g.telemetry() if parse(f)[0] == "ARN"][0]
    check("test match: every tower in play, the frames say it is a test",
          all(sim.g.team(t)["active"] for t in range(3)) and arn[7] == "1", f"{arn}")
    sim.lib.arena_test_set(0, -1, 3, NO_PITCH)
    for x, y in (BEELINE, UCELL):
        sim.lib.arena_test_place(0, x, y + 14000, 4, 512)
        sim.hold(0, FIRE)
        sim.run(30000, until=lambda s: s.g.phase() == S.OVER or any(s.g.team(t)["hp"] == 0 for t in (1, 2)
                                                                     if s.g.team(t)["place"] == 0 and t == (1 if x < 0 else 2)))
        sim.let_go(0, FIRE)
    places = [sim.g.team(t)["place"] for t in range(3)]
    check("test match: shoot both undefended towers down - you win", sim.g.phase() == S.OVER and places == [1, 3, 2],
          f"{places}")
    sim.lib.arena_start()
    check("test match: the next start is a normal one again", sim.lib.arena_start() in (-1, -2)
          and sim.g.phase() == S.LOBBY)


def test_bots(seed, layout, cap_s=600):
    sim = Sim(seed)
    for slot, team, bot in layout:
        sim.lib.arena_set_slot(slot, team, bot)
    sim.start()
    sim.run(cap_s * 1000 + 1000, until=lambda s: s.g.phase() == S.OVER)
    teams = [sim.g.team(i) for i in range(3)]
    t_over = sim.t / 1000.0
    desc = ", ".join(f"{S.TEAMS[i]} place {teams[i]['place']} hp {teams[i]['hp']}" for i in range(3) if teams[i]["active"])
    picks = len(sim.ev("HEAL")) + len(sim.ev("UPGRADE"))
    check(f"bots play a whole match to the end ({len(layout)} drones)", sim.g.phase() == S.OVER,
          f"{t_over:.0f} s; {desc}; {len(sim.ev('KILL'))} kills, {len(sim.ev('TOWER'))} station hits, {picks} pickups")
    places = sorted(t["place"] for t in teams if t["active"])
    check("  ... every station in play gets a place", places == list(range(1, len(places) + 1)), f"{places}")
    return sim


# ---- the server, over TCP -------------------------------------------------
class Peer:
    def __init__(self, port, rcvbuf=None):
        self.s = socket.socket()
        if rcvbuf:
            self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
        self.s.settimeout(2)
        self.s.connect(("127.0.0.1", port))
        self.s.setblocking(False)
        self.buf = b""
        self.frames, self.text = [], []
        self.closed = False

    def send(self, text):
        self.raw(text.encode() + b"\r\n")

    def raw(self, data):
        try:
            self.s.sendall(data)
        except OSError:
            self.closed = True

    def key(self, k, down):
        self.raw(S.frame(f"KEY,{k},{1 if down else 0}"))

    def read(self):
        try:
            while True:
                d = self.s.recv(65536)
                if not d:
                    self.closed = True
                    break
                self.buf += d
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            self.closed = True
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            line = line.strip(b"\r").decode("ascii", "replace")
            if line.startswith("$"):
                body, cs = line[1:].rsplit("*", 1)
                x = 0
                for ch in body.encode():
                    x ^= ch
                self.frames.append((body.split(","), int(cs, 16) == x))
            else:
                self.text.append(line)

    def last(self, name):
        for f, _ok in reversed(self.frames):
            if f[0] == name:
                return f
        return None

    def said(self, piece):
        return any(piece in t for t in self.text)


def peer_of(c):
    try:
        return c.conn.getpeername()
    except OSError:
        return None


def make_server(seed=11, **kw):
    game = S.Game(seed)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(32)
    logs = []
    sv = S.Server(game, srv, log=logs.append, **kw)
    return game, srv, sv, srv.getsockname()[1], logs


def test_server():
    game, srv, sv, port, logs = make_server()
    peers = []

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            sv.tick()
            for p in peers:
                p.read()
            time.sleep(0.005)

    for name in ("Aziz", "Bobur", "Kamola"):
        peers.append(Peer(port))
        pump(0.15)
        peers[-1].send(f"name {name}")
    pump(0.4)
    a, b, k = peers
    check("server: three players, one per station",
          [p.last("YOU")[1] for p in peers] == ["0", "1", "2"], f"{[p.last('YOU') for p in peers]}")
    check("server: the first to connect is the administrator", a.last("YOU")[2] == "1" and b.last("YOU")[2] == "0")
    check("server: names reach everyone", sorted({f[5] for f, _ in a.frames[-40:] if f[0] == "PLR"})
          == ["Aziz", "Bobur", "Kamola"])
    check("server: every frame's checksum is right", all(ok for p in peers for _f, ok in p.frames))
    check("server: the city arrives on joining", sum(1 for f, _ in a.frames if f[0] == "CITY") >= 60
          and sum(1 for f, _ in a.frames if f[0] == "PKP") == 3)

    def counts():
        return [len(sv.team_bots(t)) for t in range(3)]
    b.send("bots 2")
    pump(0.2)
    check("server: only the admin sets bots", b.said("only the administrator"))
    a.send("bots 3")
    pump(0.2)
    check("server: bots 3 refused (0-2 a station)", a.said("bots <station> <0-2>") and counts() == [0, 0, 0])
    a.send("bots ucell 2")
    pump(0.3)
    check("server: bots ucell 2", counts() == [0, 0, 2], f"{counts()}")
    names = sorted({f[5] for f, _ in a.frames[-60:] if f[0] == "PLR" and f[3] == "1"})
    check("server: bots reach the players by name", names == ["U-bot1", "U-bot2"], f"{names}")
    a.send("bot ucell")
    pump(0.2)
    check("server: a 3rd bot for one station refused", a.said("already has 2 bots"))
    a.send("bots 2")
    pump(0.2)
    check("server: bots 2 -> every station 2", counts() == [2, 2, 2], f"{counts()}")
    a.send("bots yandex 0")
    a.send("unbot beeline")
    a.send("unbot ucell")
    pump(0.3)
    check("server: bots <station> 0 and unbot", counts() == [0, 1, 1], f"{counts()}")
    b.send("name U-bot1")
    pump(0.2)
    check("server: a bot's name is refused for a player", b.said("is a bot's name"))

    a.send("start")
    pump(0.3)
    check("server: start -> countdown for all", b.last("ARN")[2] == "1" and k.said("MATCH STARTS"))
    pump(3.0)
    check("server: GO", k.last("ARN")[2] == "2" and k.said("GO!"))
    before = next(f for f in reversed(b.frames) if f[0][0] == "DRN" and f[0][1] == "1")[0]
    b.key("w", True)
    pump(1.0)
    b.key("w", False)
    after = next(f for f in reversed(b.frames) if f[0][0] == "DRN" and f[0][1] == "1")[0]
    moved = abs(int(after[3]) - int(before[3])) + abs(int(after[4]) - int(before[4]))     # DRN,slot,alive,x,y
    check("server: a player's keys (W) fly that player's drone", moved > 200, f"moved {moved} cm")

    # Kamola drops out mid-match and comes back
    k.s.close()
    peers.remove(k)
    pump(0.3)
    check("server: a dropped player's station keeps its place", a.said("reconnect as Kamola"))
    k2 = Peer(port)
    peers.append(k2)
    pump(0.2)
    k2.send("name Kamola")
    pump(0.3)
    check("server: reconnecting by name takes the drone back", k2.last("YOU")[1] == "2", f"{k2.last('YOU')}")

    # finish it: Aziz, with the top weapon, takes down Beeline, then Ucell
    for tower in (1, 2):
        x, y = BEELINE if tower == 1 else UCELL
        for _ in range(150):
            game.lib.arena_test_set(0, 100, 3, NO_PITCH)
            game.lib.arena_test_place(0, x, y + 14000, 4, 512)
            a.key(FIRE, True)
            pump(0.2)
            if game.team(tower)["hp"] == 0 or game.phase() == S.OVER:
                break
    a.key(FIRE, False)
    pump(0.5)
    res = [f for f, _ in a.frames[-80:] if f[0] == "RES"]
    rows = {}
    for f in res:
        rows[int(f[2])] = f
    check("server: game over, results table sent", game.phase() == S.OVER and len(rows) == 3, f"{len(rows)} rows")
    if len(rows) == 3:
        check("server: table - Yandex 1st, defended by Aziz", rows[0][1] == "1" and rows[0][8] == "Aziz")
        check("server: table - each station's bots counted", [rows[t][5] for t in range(3)] == ["0", "1", "1"],
              f"{[rows[t][5] for t in range(3)]}")
        check("server: table - defender names", [rows[t][8] for t in range(3)] == ["Aziz", "Bobur", "Kamola"])
    check("server: the table is printed for everyone", b.said("RESULTS") and b.said("WINNER: YANDEX - Aziz"))
    a.send("start")
    pump(0.3)
    check("server: start again from the table", game.phase() == S.COUNT)
    for p in peers:
        p.s.close()
    srv.close()


def test_pilots():
    game, srv, sv, port, logs = make_server(seed=12)
    peers = []

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            sv.tick()
            for p in peers:
                p.read()
            time.sleep(0.005)
    a = Peer(port)
    peers.append(a)
    pump(0.2)
    a.send("name Aziz")
    pump(0.3)
    check("server: one player, no bots - nothing flies for the other stations",
          a.last("LOB")[2] == "0" and not any(game.slot(s)["used"] for s in (1, 2)))
    a.send("start")
    pump(0.2)
    check("server: start alone is refused, and points to test", a.said("type  test  for a test match"))
    a.send("test")
    pump(0.3)
    check("server: test starts a test match on your own", game.phase() == S.COUNT and a.said("TEST MATCH"))
    a.send("reset")
    pump(0.2)
    a.send("bots 2")
    pump(0.4)
    bots = sorted(f[5] for f in {tuple(f) for f, _ in a.frames[-40:] if f[0] == "PLR" and f[3] == "1"})
    check("server: one player + bots 2: 6 bots, no AI pilots", len(bots) == 6 and not any("pilot" in b for b in bots),
          f"{bots}")
    a.send("pilots on")
    pump(0.2)
    check("server: there is no pilots command any more", a.said("unknown: 'pilots on'"))
    a.send("start")
    pump(3.4)
    check("server: start: three stations in play, Beeline and Ucell by their bots",
          all(game.team(t)["active"] for t in range(3)) and game.phase() == S.PLAY)
    a.s.close()
    srv.close()


def test_priority():
    """Bots hunt drones first, players before bots: 3 hits on drones, then 1 on a station."""
    sim = Sim(21)
    sim.lib.arena_set_slot(0, 0, 0)            # a Yandex player who does nothing
    sim.lib.arena_set_slot(4, 1, 1)            # Beeline's attacking bot
    sim.lib.arena_set_slot(5, 2, 1)            # Ucell's attacking bot
    sim.start()
    sim.run(120000, until=lambda s: len(s.ev("TOWER")) >= 6 or s.g.phase() == S.OVER)
    first = {}
    for _t, kind, a, b, _v in sim.events:
        if kind in ("HIT", "KILL") and b in (4, 5) and b not in first:
            first[b] = a
    check("bots: both go for the player before the other bot", first == {4: 0, 5: 0}, f"first targets {first}")
    ok, towers, runs = True, 0, []
    for bot in (4, 5):
        n = 0
        for _t, kind, a, b, _v in sim.events:
            if b != bot:
                continue
            if kind in ("HIT", "KILL"):
                n += 1
            elif kind == "TOWER":
                towers += 1
                runs.append(n)
                ok &= n >= 3
                n = 0
    check("bots: 3 hits on drones before each hit on a station", ok and towers >= 2,
          f"{towers} station hits; drone hits before each: {runs}")


def test_network():
    """The ways a network goes wrong, and none of them may stop the game."""
    game, srv, sv, port, logs = make_server(seed=13)
    sv.idle_s = 1.0
    peers = []

    def pump(seconds, beat=()):
        end = time.monotonic() + seconds
        nxt = 0.0
        while time.monotonic() < end:
            sv.tick()
            for p in peers:
                p.read()
            if time.monotonic() > nxt:
                for p in beat:
                    p.raw(S.frame("MIRROR,1"))       # the station's heartbeat
                nxt = time.monotonic() + 0.3
            time.sleep(0.004)

    good = Peer(port)
    peers.append(good)
    pump(0.2, [good])
    good.send("name Good")
    pump(0.2, [good])

    # a frame split into single bytes, as a slow link may deliver it
    game.lib.arena_test_place(0, 0, 40000, 4, 0)
    pump(0.2, [good])
    y0 = int(next(f for f, _ in reversed(good.frames) if f[0] == "DRN" and f[1] == "0")[4])
    for byte in S.frame("KEY,w,1"):
        good.raw(bytes([byte]))
        pump(0.01)                                   # (no heartbeat in the middle of the frame)
    pump(0.5, [good])
    good.key("w", False)
    pump(0.1, [good])
    y1 = int(next(f for f, _ in reversed(good.frames) if f[0] == "DRN" and f[1] == "0")[4])
    check("net: a key frame arriving byte by byte still works", y1 - y0 > 100, f"{y1 - y0} cm")

    def victim(data, why, seconds=0.3):
        p = Peer(port)
        peers.append(p)
        pump(0.1, [good])
        p.raw(data)
        pump(seconds, [good])
        gone = p.closed or not any(peer_of(c) == p.s.getsockname() for c in sv.clients)
        check(f"net: {why}: that connection closed, the game goes on", gone and good in peers
              and good.last("AEN") is not None and not good.closed, f"{logs[-1] if logs else ''}")
        peers.remove(p)
        p.s.close()

    victim(b"x" * (S.MAX_PENDING + 100), "4 KB with no newline")
    victim(b"y" * (S.MAX_LINE + 10) + b"\n", "a line longer than 512 B")
    victim(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n", "a web browser")
    victim(b"\n".join([b"who"] * 3000) + b"\n", "a flood of 3000 lines")
    junk = Peer(port)
    peers.append(junk)
    pump(0.1, [good, junk])
    junk.raw(bytes(range(256)) * 2 + b"\n$KEY,w,1*00\n$$$*\n\xff\xfe\n")
    pump(0.3, [good, junk])
    check("net: binary junk and broken frames: ignored, still connected", not junk.closed
          and any(peer_of(c) == junk.s.getsockname() for c in sv.clients))
    peers.remove(junk)
    junk.s.close()

    # a connection reset (RST), not a polite close
    rst = Peer(port)
    peers.append(rst)
    pump(0.1, [good])
    rst.s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH" if os.name == "nt" else "ii", 1, 0))
    rst.s.close()
    peers.remove(rst)
    pump(0.3, [good])
    check("net: a reset connection is dropped cleanly", len(sv.clients) == 1 and not good.closed)

    # silent peers are timed out; the heartbeat keeps a station in
    quiet = Peer(port)
    peers.append(quiet)
    pump(1.8, [good])
    check("net: a silent connection is closed after the idle time", quiet.closed or len(sv.clients) == 1,
          f"{len(sv.clients)} clients")
    check("net: a station sending its heartbeat stays", not good.closed and len(sv.clients) >= 1)
    peers.remove(quiet)
    quiet.s.close()
    sv.idle_s = 30.0

    # a full server says so
    many = []
    for _ in range(S.MAX_CLIENTS + 2):
        many.append(Peer(port))
        pump(0.02, [good])
    pump(0.3, [good])
    for p in many:
        p.read()
    full = [p for p in many if p.said("server is full")]
    check(f"net: at most {S.MAX_CLIENTS} connections; the rest are told the server is full",
          len(sv.clients) == S.MAX_CLIENTS and len(full) >= 2, f"{len(sv.clients)} in, {len(full)} told")
    for p in many:
        p.s.close()
    pump(0.3, [good])

    # a peer that stops reading: its frames are skipped, the others' are not
    old = S.SLOW_OUT
    S.SLOW_OUT = 16 * 1024
    slow = Peer(port, rcvbuf=4096)
    pump(0.1, [good])
    sc = [c for c in sv.clients if peer_of(c) == slow.s.getsockname()]
    for c in sc:
        c.conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
    n0 = len(good.frames)
    t0 = time.monotonic()
    pump(2.0, [good, slow])
    took = time.monotonic() - t0
    # The OS may soak up a lot before the backlog is ours; make it ours.
    if sc and sc[0].skipped == 0:
        sc[0].out.extend(b"x" * (S.SLOW_OUT + 1))
        pump(0.3, [good])
    lag = [c.skipped for c in sc]
    check("net: a peer that does not read is skipped, never waited for", lag and lag[0] > 0 and took < 3.0
          and len(sc[0].out) < S.SLOW_OUT + 32768, f"skipped {lag}, 2 s took {took:.1f} s")
    check("net: ... and the others still get every frame", len(good.frames) - n0 > 400, f"{len(good.frames) - n0}")
    S.SLOW_OUT = old
    slow.s.close()
    pump(0.2, [good])
    check("net: through all of it the game kept stepping", game.phase() in (S.LOBBY, S.COUNT, S.PLAY)
          and good.last("ARN") is not None and int(good.last("ARN")[1]) > 5000, f"{good.last('ARN')}")
    good.s.close()
    srv.close()


def test_find():
    """station.py --join: the server answers a UDP question with its TCP port."""
    game = S.Game(3)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", 0))
    udp.setblocking(False)
    sv = S.Server(game, srv, log=lambda *_: None, udp=udp)
    ask = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ask.settimeout(0.05)
    ask.sendto(b"hello?", udp.getsockname())                       # not ours: no answer
    ask.sendto(S.FIND_ASK, udp.getsockname())
    ask.sendto(S.FIND_ASK, udp.getsockname())                      # asked twice at once: answered once
    got = []
    for _ in range(30):
        sv.tick()
        try:
            got.append(ask.recvfrom(256)[0])
        except socket.timeout:
            pass
    want = b"%s,%d," % (S.FIND_ANSWER, srv.getsockname()[1])
    check("server: answers a station looking for it on the LAN, once", len(got) == 1 and got[0].startswith(want),
          f"{got}")
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "tools", "station"))
    import station
    time.sleep(S.UDP_GAP_S)
    url = station.find_server(timeout=0.3, hosts=["127.0.0.1"], port=udp.getsockname()[1],
                              pump=lambda: sv.tick())
    check("station: --join finds it", url == f"socket://127.0.0.1:{srv.getsockname()[1]}", f"{url}")
    for x in (ask, udp, srv):
        x.close()


def main():
    test_city()
    test_lobby()
    test_keys()
    test_tower()
    test_levels()
    test_pitch()
    test_drone()
    test_three()
    test_regen()
    test_pickups()
    test_dance()
    test_test_match()
    test_bots(1, [(3, 0, 1), (4, 1, 1)])
    test_bots(2, [(0, 0, 0), (3, 1, 1), (4, 2, 1)])
    test_bots(3, [(3, 1, 1), (4, 2, 1), (5, 1, 1), (6, 2, 1)])
    test_bots(4, [(s, (s - 3) % 3, 1) for s in range(3, 9)])
    test_priority()
    test_server()
    test_pilots()
    test_network()
    test_find()
    print(f"\n{COUNT[0] - len(FAILS)} of {COUNT[0]} checks pass")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
