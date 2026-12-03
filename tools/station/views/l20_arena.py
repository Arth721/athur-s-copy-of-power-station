"""
l20_arena.py - project 20 multiplayer: POWER STATION WARS, a modern city in 3D.

The server (projects2026_arm/20_Drone_Shooting_Range/arena/server.py) runs
the match - arena.c, the same integer C as the board's game - and sends every
player the same frames, plus who they are:

    $YOU,slot,admin,name                 you: slot 0-2 = your station; 255 = watching
    $PLR,slot,team,bot,online,name       who flies for what (slots 0-2 the players, 3-8 the bots)
    $LOB,admin,can_start,watching        the lobby
    $RES,place,team,active,hp,bots,kills,tdmg,defender     the table, after the match
    $CITY,i,n,x0,y0,x1,y1,h              the buildings (sent on joining, then every 5 s)
    $TWP,team,x,y,body,hit,z0,z1,top     the three towers
    $PKP,i,kind,x,y,z                    the pickup points: heal 12 m, upgrade 18 m, heal 24 m
  and every 50 ms one cycle:
    $ARN,ms,phase,count_ds,play_ds,standing,winner,test
    $TWR,team,active,hp,place            the towers that changed (all 3 every 10th cycle)
    $PIK,live0,live1,live2,heal_ds,upgrade_ds
    $DRN,slot,alive,x,y,z,hdg,af,ar,hp,flags,band,respawn_ds,ammo,pitch,dance_ds,cool_cs
    $DST,slot,team,bot,kills,deaths,tdmg,lvl   when one of them changes, and every 1 s
    $AEV,type,a,b,v,x,y,z                HIT KILL TOWER FALL SPAWN START GO OVER HEAL UPGRADE PICKUP
    $ABL,id,team,x,y,z,lvl[,...]         bullets, three a frame
    $AEN,ms                              the cycle is complete

cm, 0.1 deg, cm/s^2; flags 2 reloading, 4 shielded, 8 dancing.  It draws
a little in the past (~1.3 cycles), interpolating between the two cycles
around that moment on a clock of its own (_state), so cycles that come
unevenly still move smoothly.  It only draws: every rule is the board's.

KEYS.  The view tells the station which keys it wants beyond the board's:
W A S D, Q E, T and Space (key_chars, key_names, key_hold below).

GRAPHICS.  Three levels, chosen on the top bar (and remembered in
~/.power_station_wars.json); lowered 2026-12-02 for slow laptops:
  LOW      plain buildings (no lit floors), no sidewalks, lane lines, lamps,
           skyline, cars or trees; nearer fog, fewer particles
  MEDIUM   what LOW used to be: lit floors, a skyline, a few cars, trees
  HIGH     glass towers, rooftop helipads and screens, the stations' LED
           strips and decks, stars and the moon, lamp light on the streets
`--quality lowest` is plainer still, for a very old PC.  The power stations
do not animate (no pulsing, blinking, spinning or sparks): they are drawn
the same every frame.  There is no frame cap: the picture is redrawn as
fast as the PC can.  A Tk canvas has no
GPU: every polygon is a Tcl call.  So only the 3D picture is redrawn every
frame (tag "s"); the panels ("p") about 7 times a second, the lobby and the
table ("o") 3 times, the map's buildings and the key list ("m") only when
the window changes size.  Items go through straight tk.call()s (_Layer).

Drones are drawn twice the size they were (DRONE_K), and the board's hit
radius for them doubled with it (arena.c HIT_R 2 m).
"""

import json
import math
import os
import random
import time
import tkinter.font as tkfont
from collections import deque

from . import scene3d as s3
from .base import BG, DIM, FG, GRID, View, num

TEAMS = ("YANDEX", "BEELINE", "UCELL")
TEAM_COL = ("#ff4b3a", "#ffc928", "#a46bff")
TEAM_DEEP = ("#5c1610", "#5a4700", "#35205c")
PHASE = ("LOBBY", "GET READY", "MATCH", "GAME OVER")
LOBBY, COUNT, PLAY, OVER = range(4)
BANDS = (6, 12, 18, 24, 30)
LIM = 128.0                       # the city's edge, every side (arena.h AR_LIM)
BLOCK_PITCH, BLOCK_HALF = 34.0, 12.0
STREETS = (-85.0, -51.0, -17.0, 17.0, 51.0, 85.0)
BUL_RANGE = 44.0
HIT_R = 2.0                       # arena.c HIT_R: a bullet this close hits a drone (was 1.0)
DRONE_K = 2.0                     # drones drawn this many times their old size, to match
G = 9.81
MAG = 8
COOL_CS = 45
TOWER_DMG = {1: 10, 2: 15, 3: 20}
NOBODY = 255
BOTS_PER_TEAM = 2
TOWERS = {0: (0.0, 92.0), 1: (-79.674, -46.0), 2: (79.674, -46.0)}   # until the server's $TWP
PICKS = {0: (0, (0.0, 0.0, 12.0)), 1: (1, (0.0, 0.0, 18.0)), 2: (0, (0.0, 0.0, 24.0))}   # until $PKP
SETTINGS = os.path.join(os.path.expanduser("~"), ".power_station_wars.json")
AUTO_FPS = 30                     # AUTO graphics steps down below 80 % of this, up above 160 %

# ---- hiding the link's delay (2026-12-02) ----------------------------------------
# Wokwi stops the serial link, both ways, for ~0.4 s every ~2.6 s (measured: the board
# took keys sent then only when it came back).  The view does not wait for the board:
#  - your drone is predicted from your own keys with the board's flight model (arena.c
#    fly(), collide()), from the newest state the board sent, and corrected gently;
#  - the others and the bullets are carried on past the newest cycle (dead reckoning);
#  - the picture shows the board's clock as it is now (mapped from the least-delayed
#    cycle), LAG_MS behind, not ~1.3 cycles behind.
LAG_MS = 50.0                     # the others: this far behind the board's clock now
EXTRAP_MS = 900.0                 # carry things on this far past the newest cycle, at most
PRED_MAX_S = 1.0                  # your drone: predicted at most this far past the newest state
PRED_DT = 0.01                    # its step, s (the board's app task: 20 ms)
KEY_DELAY_S = 0.03                # a key, from this PC to the board (measured 25-50 ms)
STALL_S = 0.22                    # no cycle this long: the link had stopped
SMOOTH_S = 0.12                   # corrections fade over about this long
A_MAX, TAU_TILT, DRAG_K = 9.0, 0.12, 0.6          # arena.c: m/s^2 at full tilt, s, 1/s
YAW_RATE, PITCH_RATE = 341 * 360 / 1024, 171 * 360 / 1024   # deg/s
TURN_RAMP, VZ_MAX, DR_M = 0.5, 4.0, 1.2           # s, m/s, m (arena.c DR)
PITCH_MIN, PITCH_MAX = -64 * 360 / 1024, 100 * 360 / 1024   # the gun, deg
HELD_KEYS = ("w", "a", "s", "d", "UP", "DOWN", "LEFT", "RIGHT")

SKY = ("#050816", "#0b1430", "#17204a", "#2c2a5c", "#55366a", "#9a4d64", "#d97c58")
FOG = "#3a3560"
ASPHALT = "#191c23"
SIDEWALK = "#2a2e38"
LANE = "#4b4a3a"
BLD_COLS = ("#2d3a52", "#36415a", "#2b4650", "#3c3a58", "#33404a", "#41465a", "#293b4a")
GLASS_COLS = ("#1d4a66", "#22566e", "#283f74", "#1f5a62")
NEON = ("#ff3d9a", "#36f1ff", "#39ff88", "#ffb000")
CAR_COLS = ("#c62828", "#eceff1", "#1565c0", "#263238", "#f9a825", "#6a1b9a", "#2e7d32", "#78909c")
WIN_WARM, WIN_COOL = "#ffd27a", "#8fd4ff"
STEEL = "#9aa4b5"
SKYLINE, SKYLINE2 = "#141a30", "#1b2140"
ALARM = "#e53935"
GOOD = "#9ad36a"
HEAL_COL = "#39ff88"
GOLD = "#ffcf33"
SHIELD = "#7fdbff"
TREE, TREE_HI = "#1f4d2b", "#3f7d4a"
LIGHT = s3.norm((-0.55, -0.35, 0.65))
SPOTS = ((-1, 1), (1, 1), (1, -1), (-1, -1))
# how lit each wall is, by the way it faces: west, east, south, north, up
SHADE = {"w": 0.38 + 0.62 * max(0.0, -LIGHT[0]), "e": 0.38 + 0.62 * max(0.0, LIGHT[0]),
         "s": 0.38 + 0.62 * max(0.0, -LIGHT[1]), "n": 0.38 + 0.62 * max(0.0, LIGHT[1]), "u": 0.62}
NUDGE = {"w": (-0.05, 0.0), "e": (0.05, 0.0), "s": (0.0, -0.05), "n": (0.0, 0.05)}   # just off a wall

# What each graphics level draws.  far: buildings beyond this (m) are not drawn;
# win / win_near: lit floors within this distance / separate windows within this.
# solid: buildings beyond this (m) are one flat silhouette; edges: outlines on near walls.
# 2026-12-02 every level was lowered (the maintainer: less detail, even on LOW):
# MEDIUM is the old LOW, HIGH a trimmed old MEDIUM; the old HIGH's extras are gone.
_BASE = dict(sky=8, skyline=True, blocks=True, lanes=True, lamps=True, win=35, win_near=0, lattice=4, far=140,
             solid=60, edges=True, cars=4, trees=True, extras=True, shadows=True, glow=True, labels=70, props=True,
             modern=False, stars=0, moon=False, clouds=0, beams=False, arcs=False, reflect=False, billboards=False,
             rotor=False, smoke=False, bloom=False, notes=False, skyline2=False, parts=0.6, trail=2.2)
QUALITY = (
    dict(_BASE, name="lowest", sky=2, skyline=False, blocks=False, lanes=False, lamps=False, win=0, lattice=0,
         far=100, solid=35, edges=False, cars=0, trees=False, extras=False, shadows=False, glow=False, labels=70,
         props=False, parts=0.3, trail=1.6),
    dict(_BASE, name="low", sky=3, skyline=False, blocks=False, lanes=False, lamps=False, win=0, lattice=2,
         far=120, solid=40, edges=False, cars=0, trees=False, extras=False, shadows=True, glow=False, labels=80,
         props=False, parts=0.4, trail=2.0),
    dict(_BASE, name="medium"),
    dict(_BASE, name="high", sky=10, win=60, win_near=25, lattice=5, far=180, cars=10, modern=True, stars=20,
         moon=True, billboards=True, rotor=True, smoke=True, notes=True, parts=0.8, trail=2.6, labels=100),
)
Q_NAMES = {"lowest": 0, "low": 1, "medium": 2, "high": 3, "0": 0, "1": 1, "2": 2, "3": 3}

_BLEND = {}


def _blend(c1, c2, k):
    """scene3d.blend, remembered: a frame asks for the same few hundred colours."""
    k = round(max(0.0, min(1.0, k)), 2)
    key = (c1, c2, k)
    v = _BLEND.get(key)
    if v is None:
        if len(_BLEND) > 30000:
            _BLEND.clear()
        v = _BLEND[key] = s3.blend(c1, c2, k)
    return v


def _wrap180(a):
    return (a + 180.0) % 360.0 - 180.0


def _load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_settings(d):
    try:
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except OSError:
        pass


class _Layer:
    """Canvas items with one tag, made by straight Tcl calls: tkinter's
    create_*() merge their options in Python first, which a few hundred items
    a frame can feel."""

    def __init__(self, canvas, tag):
        self.call, self.w, self.tag = canvas.tk.call, canvas._w, tag

    def poly(self, flat, fill, outline="", width=1):
        self.call(self.w, "create", "polygon", *flat, "-fill", fill, "-outline", outline, "-width", width,
                  "-tags", self.tag)

    def line(self, coords, fill, width=1, dash=None):
        if dash:
            self.call(self.w, "create", "line", *coords, "-fill", fill, "-width", width, "-dash", dash,
                      "-tags", self.tag)
        else:
            self.call(self.w, "create", "line", *coords, "-fill", fill, "-width", width, "-tags", self.tag)

    def oval(self, x0, y0, x1, y1, fill="", outline="", width=1):
        self.call(self.w, "create", "oval", x0, y0, x1, y1, "-fill", fill, "-outline", outline, "-width", width,
                  "-tags", self.tag)

    def arc(self, x0, y0, x1, y1, start, extent, outline, width=2):
        self.call(self.w, "create", "arc", x0, y0, x1, y1, "-start", start, "-extent", extent, "-style", "arc",
                  "-outline", outline, "-width", width, "-tags", self.tag)

    def rect(self, x0, y0, x1, y1, fill="", outline="", width=1):
        self.call(self.w, "create", "rectangle", x0, y0, x1, y1, "-fill", fill, "-outline", outline,
                  "-width", width, "-tags", self.tag)

    def text(self, x, y, text, fill, font, anchor="center", width=0, justify="left"):
        self.call(self.w, "create", "text", x, y, "-text", text, "-fill", fill, "-font", font, "-anchor", anchor,
                  "-width", width, "-justify", justify, "-tags", self.tag)


class Snap:
    __slots__ = ("ms", "a", "tw", "d", "bul", "pik", "arrived")

    def __init__(self, ms, a):
        self.ms, self.a = ms, a
        self.tw = {}          # team -> (active, hp, place)
        self.d = {}           # slot -> dict
        self.bul = {}         # id -> (team, x, y, z, lvl) m
        self.pik = (0, 0, 0, 0, 0)
        self.arrived = 0.0


DRN_KEYS = ("slot", "team", "bot", "alive", "x", "y", "z", "hdg", "af", "ar", "hp", "flags", "band", "resp",
            "ammo", "kills", "deaths", "tdmg", "lvl", "pitch", "dance", "cool")      # a drone, as the view keeps it
# the board sends it in two frames (2026-12-01, the serial link's load): DRN every
# cycle, DST - the numbers that rarely change - when they change, and every 1 s
DRN_FAST = ("slot", "alive", "x", "y", "z", "hdg", "af", "ar", "hp", "flags", "band", "resp", "ammo",
            "pitch", "dance", "cool")
DST_KEYS = ("slot", "team", "bot", "kills", "deaths", "tdmg", "lvl")


class Arena(View):
    name = "arena"
    title = "Project 20 - POWER STATION WARS: Yandex vs Beeline vs Ucell"
    frames = ("ARN", "TWR", "DRN", "DST", "AEV", "ABL", "AEN", "CITY", "TWP", "YOU", "PLR", "LOB", "RES", "PIK",
              "PKP")
    help = "W A S D fly, arrows aim, Space fire, 1-5 / Q E altitude, T dance; console: help"
    layout = "view"
    fps = 0                               # no cap: station.py redraws as fast as the PC can (2026-12-02)
    # the keys this game wants beyond the board's (station.py reads these)
    key_chars = "wasdqet12345?"
    key_names = {"space": "SPACE"}             # fire (was Enter until 2026-12-04)
    key_hold = ("w", "a", "s", "d", "SPACE")
    KEYS = (("W A S D", "fly"), ("← →", "turn"), ("↑ ↓", "tilt the gun"), ("Space", "fire"),
            ("1-5  Q E", "altitude"), ("T", "dance"), ("help", "in the console"))

    def __init__(self, canvas, station):
        super().__init__(canvas, station)
        self.Ls, self.Lp, self.Lo, self.Lm, self.Lc = (_Layer(canvas, t) for t in ("s", "p", "o", "m", "c"))
        self.cards_key, self.cards_t = None, 0.0
        self.L = self.Ls
        self.building = None
        self.prev = self.last = None
        self.hist = deque(maxlen=8)          # the last cycles, oldest first (_state plays them back)
        self.gap_ms = None                   # game ms between cycles, smoothed
        self.play_ms = None                  # the game time on the screen
        self.t_play = 0.0
        self.city = {}
        self.tpos = {t: {"x": x, "y": y, "body": 2.5, "hit": 3.5, "z0": 26.0, "z1": 34.0, "top": 40.0}
                     for t, (x, y) in TOWERS.items()}
        self.picks = dict(PICKS)
        self.geo_dirty = True
        self.blds, self.subst, self.cables, self.trees = [], [], [], []
        self.me, self.admin, self.my_name = NOBODY, False, ""
        self.players = {}
        self.dst = {}                         # slot -> the last DST: team, bot, kills, deaths, tdmg, lvl
        self.lobby = ("?", 0, 0)
        self.results = {}
        self.feed = deque(maxlen=7)
        self.booms, self.sparks, self.marks = [], [], []
        self.banner = None
        self.hurt_until = self.alarm_until = self.hitmark_until = self.up_until = 0.0
        self.cam = s3.Camera(pitch_deg=13.0, fov_deg=66.0)
        self.cam_pos = None
        self.cam_hdg = 0.0
        self.t_draw = time.monotonic()
        self.spin = 0.0
        self.rnd = random.Random(20)
        self.fonts = {}
        self.static_key = None            # (w, h, buildings): when the "m" layer was drawn
        self.map_k = (0.0, 0.0, 1.0)
        self.panel_t = self.over_t = 0.0
        self.over_key = None
        self.buttons = []                 # (x0, y0, x1, y1, action): the top bar's settings
        self.fog_far = 200.0
        self.proto_bad = -99.0            # when a $DRN frame last had the wrong number of fields
        # hiding the link's delay (see LAG_MS): the board's clock, your keys, corrections
        self.off_hist = deque()           # (arrival s, arrival ms - board ms) over the last 10 s
        self.off = None                   # wall ms - board ms, for the least-delayed cycle
        self.last_arrival = None
        self.stalls = 0
        self.keylog = deque()             # [effective s, sent s, key, down]
        self.prev_held = {}
        self.err = {}                     # slot -> [dx, dy, dz, dhdg] still to fade
        self.shown = {}                   # slot -> (x, y, z, hdg) as last drawn
        self.gen = self.shown_gen = 0     # cycles committed / as of the last drawing
        self.pred_on = True
        # graphics: --quality, else what this PC chose last time.  No frame cap (--fps is ignored here).
        saved = _load_settings()
        args = getattr(station, "args", None)
        want = getattr(args, "quality", None) or str(saved.get("quality", "auto"))
        self.auto = want not in Q_NAMES               # AUTO, the first time on a PC
        self.q = Q_NAMES.get(want, 1)                 # (AUTO starts at LOW and climbs)
        if args is not None:
            args.fps = 0                  # the view's own fps (0: as fast as it can) rules
        self.q_t = 0.0
        self.fast_since = self.slow_since = None
        self.cap_until = [0.0] * 4
        self.ema_ms = None
        self.ticks = deque(maxlen=90)
        self.warm_until = time.monotonic() + 3.0
        try:
            canvas.bind("<Button-1>", self._click, add="+")
        except Exception:  # noqa: BLE001 - a canvas stand-in in the tests
            pass
        sky = random.Random(7)
        self.skyline, self.skyline_b = [], []
        for out, R in ((self.skyline, (18, 85)), (self.skyline_b, (40, 130))):
            a = 0.0
            while a < 2 * math.pi:
                w = sky.uniform(0.04, 0.12)
                ht = sky.uniform(*R)
                wins = [(sky.random(), sky.uniform(0.15, 0.9)) for _ in range(sky.randint(0, 2))]
                out.append((a, a + w, ht, wins))
                a += w + sky.uniform(0.0, 0.015)
        self.stars = [(sky.uniform(0, 2 * math.pi), sky.uniform(math.radians(9), math.radians(80)),
                       sky.choice((1.0, 1.0, 1.4, 2.0)), sky.uniform(0, 6.28)) for _ in range(150)]
        self.clouds = [(sky.uniform(0, 2 * math.pi), sky.uniform(math.radians(12), math.radians(32)),
                        sky.uniform(0.18, 0.4), sky.uniform(0.04, 0.08)) for _ in range(7)]
        self.lamps = [(x, y) for x in STREETS for y in STREETS
                      if all(math.hypot(x - tx, y - ty) > 13 for tx, ty in TOWERS.values())]
        cr = random.Random(5)                 # cars: on the streets that pass no tower's plaza
        streets = [(0, y) for y in (-85.0, -17.0, 17.0, 51.0)] + [(1, x) for x in (-51.0, -17.0, 17.0, 51.0)]
        self.cars = [(streets[i % len(streets)][0], streets[i % len(streets)][1], 1 if i % 2 else -1,
                      cr.uniform(7.0, 15.0), cr.uniform(0, 260), CAR_COLS[i % len(CAR_COLS)]) for i in range(28)]

    # ---- settings: graphics ---------------------------------------------------------
    def _set_quality(self, q):
        if q == "auto":
            self.auto = True
            self.q_t, self.slow_since, self.fast_since = time.monotonic(), None, None
            self.cap_until = [0.0] * 4
        else:
            self.q, self.auto = q, False
        self.panel_t = 0.0
        self.ema_ms = None
        self._remember()

    def _remember(self):
        _save_settings({"quality": "auto" if self.auto else QUALITY[self.q]["name"]})

    def _click(self, e):
        for x0, y0, x1, y1, act in self.buttons:
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                act()
                return

    # ---- frames ------------------------------------------------------------
    def frame(self, name, f, t):
        if name == "ARN":
            v = [num(x) for x in f[:6]]
            if len(v) == 6 and all(isinstance(x, int) for x in v):
                self.building = Snap(v[0], dict(zip(("ms", "phase", "count", "play", "standing", "winner"), v)))
                self.building.a["test"] = num(f[6], 0) if len(f) > 6 else 0
            else:
                self.building = None
        elif name == "TWR" and self.building is not None:
            v = [num(x) for x in f[:4]]
            if len(v) == 4 and all(isinstance(x, int) for x in v) and 0 <= v[0] < 3:
                self.building.tw[v[0]] = (v[1], v[2], v[3])
        elif name == "PIK" and self.building is not None:
            v = [num(x) for x in f[:5]]
            if len(v) == 5 and all(isinstance(x, int) for x in v):
                self.building.pik = tuple(v)
        elif name == "DST":
            v = [num(x) for x in f[:len(DST_KEYS)]]
            if len(v) == len(DST_KEYS) and all(isinstance(x, int) for x in v):
                slow = dict(zip(DST_KEYS[1:], v[1:]))
                self.dst[v[0]] = slow
                if self.building is not None and v[0] in self.building.d:
                    self.building.d[v[0]].update(slow)
        elif name == "DRN" and self.building is not None:
            keys = DRN_FAST if len(f) == len(DRN_FAST) else DRN_KEYS   # (22 fields: before 2026-12-01)
            if len(f) != len(keys):                      # a board from an older (or newer) version
                self.proto_bad = t
            v = [num(x) for x in f[:len(keys)]]
            if len(v) == len(keys) and all(isinstance(x, int) for x in v):
                d = dict(zip(keys, v))
                if keys is DRN_FAST:                     # the slow numbers: the last DST
                    slot = d["slot"]
                    p = self.players.get(slot)
                    d.update(self.dst.get(slot) or {"team": p[0] if p else slot % 3, "bot": int(slot >= 3),
                                                     "kills": 0, "deaths": 0, "tdmg": 0, "lvl": 1})
                d["x"] /= 100.0
                d["y"] /= 100.0
                d["z"] /= 100.0
                d["hdg"] /= 10.0
                d["af"] /= 100.0
                d["ar"] /= 100.0
                d["pitch"] /= 10.0
                self.building.d[d["slot"]] = d
        elif name == "ABL" and self.building is not None:
            v = [num(x) for x in f]
            for i in range(0, len(v) - 5, 6):
                if all(isinstance(x, int) for x in v[i:i + 6]):
                    self.building.bul[v[i]] = (v[i + 1], v[i + 2] / 100.0, v[i + 3] / 100.0, v[i + 4] / 100.0,
                                               v[i + 5])
        elif name == "AEN" and self.building is not None:
            self._commit(self.building, t)
            self.building = None
        elif name == "AEV":
            self._event(f, t)
        elif name == "CITY":
            v = [num(x) for x in f[:7]]
            if len(v) == 7 and all(isinstance(x, int) for x in v):
                box = tuple(x / 100.0 for x in v[2:7])
                if self.city.get(v[0]) != box:
                    self.city[v[0]] = box
                    self.geo_dirty = True
                for k in [k for k in self.city if k >= v[1]]:
                    del self.city[k]
                    self.geo_dirty = True
        elif name == "TWP":
            v = [num(x) for x in f[:8]]
            if len(v) == 8 and all(isinstance(x, int) for x in v) and 0 <= v[0] < 3:
                tp = dict(zip(("x", "y", "body", "hit", "z0", "z1", "top"), (x / 100.0 for x in v[1:])))
                if self.tpos.get(v[0]) != tp:
                    self.tpos[v[0]] = tp
                    self.geo_dirty = True
        elif name == "PKP":
            v = [num(x) for x in f[:5]]
            if len(v) == 5 and all(isinstance(x, int) for x in v) and 0 <= v[0] < 3:
                self.picks[v[0]] = (v[1], (v[2] / 100.0, v[3] / 100.0, v[4] / 100.0))
        elif name == "YOU" and len(f) >= 3:
            s = num(f[0])
            self.me = s if isinstance(s, int) else NOBODY
            self.admin = f[1] == "1"
            self.my_name = f[2]
        elif name == "PLR" and len(f) >= 5:
            v = [num(x) for x in f[:4]]
            if all(isinstance(x, int) for x in v):
                self.players[v[0]] = (v[1], v[2], v[3], f[4], t)
        elif name == "LOB" and len(f) >= 3:
            self.lobby = (f[0].replace("_", " "), num(f[1], 0), num(f[2], 0))
            # LOB ends a roster (PLY, PLR..., LOB come together, in one cycle): a slot
            # it did not name has gone - an unbotted bot, a player who left
            for slot in [k for k, p in self.players.items() if t - p[4] > 0.5]:
                del self.players[slot]
        elif name == "RES" and len(f) >= 8:
            v = [num(x) for x in f[:7]]
            if all(isinstance(x, int) for x in v) and 0 <= v[1] < 3:
                self.results[v[1]] = dict(zip(("place", "team", "active", "hp", "bots", "kills", "tdmg"), v),
                                          human=f[7].replace("_", " "), t=t)

    def _commit(self, b, t):
        b.arrived = t
        if self.last is not None and b.ms < self.last.ms:       # the server restarted
            self.last = None
            self.hist.clear()
            self.play_ms = None
            self.off_hist.clear()
            self.off = None
        if self.last is not None:          # the board sends a TWR only when a tower changed
            for team, tw in self.last.tw.items():
                b.tw.setdefault(team, tw)
        if self.last is not None and b.ms > self.last.ms:
            gap = b.ms - self.last.ms
            self.gap_ms = gap if self.gap_ms is None else self.gap_ms * 0.9 + gap * 0.1
            span = gap / 1000.0                 # each drone's velocity, from the two cycles
            for slot, d in b.d.items():
                o = self.last.d.get(slot)
                if o is not None and o["alive"] and d["alive"] and abs(o["x"] - d["x"]) + abs(o["y"] - d["y"]) < 10:
                    h = math.radians(d["hdg"])          # (the mean over the gap, moved on half a gap)
                    ax = d["af"] * math.sin(h) + d["ar"] * math.cos(h)
                    ay = d["af"] * math.cos(h) - d["ar"] * math.sin(h)
                    d["vx"] = (d["x"] - o["x"]) / span + ax * span / 2
                    d["vy"] = (d["y"] - o["y"]) / span + ay * span / 2
                    d["vh"] = _wrap180(d["hdg"] - o["hdg"]) / span
        # the board's clock against this PC's: the least-delayed cycle of the last 10 s
        self.off_hist.append((t, t * 1000.0 - b.ms))
        while t - self.off_hist[0][0] > 10.0:
            self.off_hist.popleft()
        self.off = min(s for _t, s in self.off_hist)
        if self.last_arrival is not None and t - self.last_arrival > STALL_S:
            # the link had stopped: keys sent meanwhile reached the board only now
            self.stalls += 1
            for e in self.keylog:              # (it stopped some time after the last cycle came)
                if self.last_arrival + 0.05 < e[1] <= t:
                    e[0] = t + KEY_DELAY_S
        self.last_arrival = t
        self.gen += 1
        self.hist.append(b)
        if self.last is not None and b.a["phase"] == PLAY:      # a station mended itself: +5
            for team, (act, hp, _pl) in b.tw.items():
                old = self.last.tw.get(team)
                if old and act and hp > old[1] > 0:
                    self.marks.append({"t0": t, "team": team, "txt": f"+{hp - old[1]}"})
        self.prev, self.last = self.last, b

    def _name(self, slot):
        p = self.players.get(slot)
        return p[3] if p else f"#{slot}"

    def _team_of(self, slot):
        if self.last and slot in self.last.d:
            return self.last.d[slot]["team"] % 3
        p = self.players.get(slot)
        return p[0] % 3 if p else 0

    def _my_team(self):
        return self.me if self.me < 3 else None

    def _event(self, f, t):
        if len(f) < 7:
            return
        kind = f[0]
        v = [num(x) for x in f[1:7]]
        if any(not isinstance(x, int) for x in v):
            return
        a, b, val, x, y, z = v
        pos = (x / 100.0, y / 100.0, z / 100.0)
        mine = self._my_team()
        if kind == "HIT":
            self._spark(pos, TEAM_COL[self._team_of(b)] if b != NOBODY else "#ffffff", t)
            if a == self.me:
                self.hurt_until = t + 0.35
            if b == self.me:
                self.hitmark_until = t + 0.25
            return                              # (hits change no panel)
        if kind == "KILL":
            col = TEAM_COL[self._team_of(a)]
            self._boom(pos, col, t, big=False)
            if b == NOBODY:
                self._feed(t, [(self._name(a), col), (" went down with the station", DIM)])
            else:
                self._feed(t, [(self._name(b), TEAM_COL[self._team_of(b)]), ("  shot down  ", FG),
                               (self._name(a), col)])
            if a == self.me and b != NOBODY:
                self.banner = (f"SHOT DOWN by {self._name(b)} - your gun is back to level 1", ALARM, t + 2.0)
            elif b == self.me:
                self.banner = (f"+1  {self._name(a)} shot down", GOOD, t + 1.5)
        elif kind == "TOWER":                   # (no sparks: a station does not animate)
            if mine is not None and a == mine:
                self.alarm_until = t + 1.2
            self._feed(t, [(self._name(b), TEAM_COL[self._team_of(b)]), ("  hit  ", FG),
                           (TEAMS[a % 3], TEAM_COL[a % 3]), (f"  ({val} HP)", DIM)])
        elif kind == "FALL":                    # (no explosion: the station just goes dark)
            self._feed(t, [(f"{TEAMS[a % 3]} HAS FALLEN", TEAM_COL[a % 3]), (f"  - {self._name(b)}", DIM)])
            if mine is not None and a == mine:
                self.banner = ("YOUR STATION HAS FALLEN - you have lost", ALARM, t + 4.0)
            else:
                self.banner = (f"{TEAMS[a % 3]} HAS FALLEN", TEAM_COL[a % 3], t + 2.5)
        elif kind == "HEAL":
            self._spark(pos, HEAL_COL, t, n=12)
            self._feed(t, [(self._name(a), TEAM_COL[self._team_of(a)]), ("  took a heal  ", FG), (f"{val} HP", HEAL_COL)])
            if a == self.me:
                self.banner = (f"HEAL  +40 HP  ->  {val} HP", "#1b5e20", t + 1.5)
        elif kind == "UPGRADE":
            self._boom(pos, GOLD, t, big=False)
            self._feed(t, [(self._name(a), TEAM_COL[self._team_of(a)]), ("  upgraded: gun ", FG),
                           (f"level {val}", GOLD)])
            if a == self.me:
                self.banner = (f"GUN LEVEL {val}!  {TOWER_DMG.get(val, 10)} HP a hit on a station", "#8d6e00", t + 2.2)
                self.up_until = t + 1.2
        elif kind == "PICKUP":
            self._spark(pos, HEAL_COL if b == 0 else GOLD, t, n=8)
            return
        elif kind == "SPAWN":
            self._spark(pos, SHIELD, t, n=6)
            return
        elif kind == "START":
            self.booms.clear()
            self.feed.clear()
            self.results.clear()
            self._feed(t, [("match starting: defend your station!", GOOD)])
        elif kind == "GO":
            self.banner = ("GO!", "#2e7d32", t + 1.2)
        elif kind == "OVER":
            if a < 3:
                self._feed(t, [(f"{TEAMS[a]} WINS", TEAM_COL[a])])
        self.panel_t = 0.0                     # the feed changed: redraw the panel now

    def _feed(self, t, parts):
        self.feed.append((t, parts))

    def _spark(self, pos, col, t, n=5):
        n = max(3, int(n * QUALITY[self.q]["parts"]))
        parts = []
        for _ in range(n):
            ang = self.rnd.uniform(0, 2 * math.pi)
            e = self.rnd.uniform(-0.5, 1.0)
            sp = self.rnd.uniform(1.5, 4.0)
            parts.append((sp * math.cos(ang) * math.cos(e), sp * math.sin(ang) * math.cos(e), sp * math.sin(e)))
        self.sparks.append({"t0": t, "pos": pos, "col": col, "parts": parts})

    def _boom(self, pos, col, t, big=False):
        n = int((22 if big else 12) * QUALITY[self.q]["parts"])
        parts = []
        for _ in range(n):
            ang = self.rnd.uniform(0, 2 * math.pi)
            e = self.rnd.uniform(-0.3, 1.2)
            sp = self.rnd.uniform(2.0, 8.0 if big else 4.5)
            parts.append((sp * math.cos(ang) * math.cos(e), sp * math.sin(ang) * math.cos(e), sp * math.sin(e)))
        self.booms.append({"t0": t, "pos": pos, "col": col, "parts": parts, "big": big})

    # ---- the state now ------------------------------------------------------
    def _state(self):
        """The match as it is on the board now (LAG_MS behind its clock, mapped
        through self.off), interpolated between the two cycles around that
        moment, or carried on past the newest one (_carry) when the cycles are
        late: in Wokwi the link stops for ~0.4 s every ~2.6 s, and the picture
        used to stop with it.  Your own drone is then predicted (_predict).
        Before 2026-12-02 the picture ran ~1.3 cycles (~160 ms) behind the
        newest cycle and froze when none came."""
        L = self.last
        if L is None:
            return None
        now = time.monotonic()
        dt, self.t_play = max(0.0, min(0.25, now - self.t_play)), now
        hist = self.hist
        if self.off is not None:
            target = now * 1000.0 - self.off - LAG_MS
        else:
            target = L.ms + (now - L.arrived) * 1000.0 - LAG_MS
        if self.play_ms is None or abs(target - self.play_ms) > 1500.0:
            self.play_ms = target                                   # first cycle, or far off: jump
        else:
            self.play_ms += dt * 1000.0
            self.play_ms += (target - self.play_ms) * min(1.0, dt * 4.0)
        self.play_ms = min(self.play_ms, L.ms + EXTRAP_MS)
        P, k, ahead = None, 1.0, 0.0
        for i in range(len(hist) - 1, 0, -1):
            A, B = hist[i - 1], hist[i]
            if A.ms <= self.play_ms <= B.ms and B.ms > A.ms:
                P, L, k = A, B, (self.play_ms - A.ms) / (B.ms - A.ms)
                break
        else:
            if hist and self.play_ms < hist[0].ms:
                L = hist[0]
            elif self.play_ms > L.ms:                  # past the newest cycle: carry it all on
                ahead = (self.play_ms - L.ms) / 1000.0
                P = hist[-2] if len(hist) >= 2 and hist[-2].ms < L.ms else None
        drones = {}
        for slot, d in L.d.items():
            if ahead > 0.0:
                d = self._carry(d, ahead)
            else:
                o = P.d.get(slot) if P is not None else None
                if o is not None and o["alive"] and d["alive"] and abs(o["x"] - d["x"]) + abs(o["y"] - d["y"]) < 10:
                    d = dict(d)
                    for key in ("x", "y", "z", "af", "ar", "pitch"):
                        d[key] = o[key] + (d[key] - o[key]) * k
                    d["hdg"] = (o["hdg"] + _wrap180(d["hdg"] - o["hdg"]) * k) % 360.0
            drones[slot] = d
        bul = []
        for bid, (team, x, y, z, lvl) in L.bul.items():
            o = P.bul.get(bid) if P is not None else None
            if o is not None and o[0] == team:
                d = s3.norm((x - o[1], y - o[2], z - o[3]))
                if ahead > 0.0:                        # straight on at the speed it had
                    span = (L.ms - P.ms) / 1000.0
                    kk = min(ahead, 0.4) / span
                    x, y, z = x + (x - o[1]) * kk, y + (y - o[2]) * kk, max(0.0, z + (z - o[3]) * kk)
                else:
                    x, y, z = o[1] + (x - o[1]) * k, o[2] + (y - o[2]) * k, o[3] + (z - o[3]) * k
            else:
                d = (0.0, 1.0, 0.0)
            bul.append((team, (x, y, z), d, lvl))
        N = self.last                       # the panels: the newest numbers
        me = N.d.get(self.me)
        if self.pred_on and me is not None and self.off is not None:
            drones[self.me] = self._predict(me, (N.ms + self.off) / 1000.0, now, N.a["phase"])
        self._smooth(drones, dt)
        return N.a, N.tw, drones, bul, N.pik

    # ---- carrying on, predicting, smoothing ------------------------------------------
    def _carry(self, d, t):
        """Drone d, t s past its cycle: on at its speed and its tilt's
        acceleration, slowed by the board's drag, toward its band's height."""
        if not d["alive"] or "vx" not in d:
            return d
        t = min(t, EXTRAP_MS / 1000.0)
        d = dict(d)
        g = (1.0 - math.exp(-DRAG_K * t)) / DRAG_K          # v0 e^-kt, integrated
        h = math.radians(d["hdg"])
        ax = d["af"] * math.sin(h) + d["ar"] * math.cos(h)
        ay = d["af"] * math.cos(h) - d["ar"] * math.sin(h)
        d["x"] = max(-LIM, min(LIM, d["x"] + d["vx"] * g + ax / DRAG_K * (t - g)))
        d["y"] = max(-LIM, min(LIM, d["y"] + d["vy"] * g + ay / DRAG_K * (t - g)))
        zt = BANDS[max(0, min(4, d["band"]))]
        d["z"] += max(-VZ_MAX * t, min(VZ_MAX * t, (zt - d["z"]) * (1.0 - math.exp(-2.0 * t))))
        d["hdg"] = (d["hdg"] + d["vh"] * min(t, 0.3)) % 360.0   # a turn: only a little way on
        return d

    def _keys_poll(self, now):
        """Your key presses and releases, as the station sends them, with when
        each should reach the board."""
        held = getattr(self.station, "held", None)
        if not isinstance(held, dict):
            return
        for k, t_press in held.items():
            if k not in self.prev_held:
                t_press = t_press if isinstance(t_press, float) and t_press <= now else now
                self.keylog.append([t_press + KEY_DELAY_S, t_press, k, True])
        for k in self.prev_held:
            if k not in held:
                self.keylog.append([now + KEY_DELAY_S, now, k, False])
        self.prev_held = dict(held)
        while self.keylog and now - self.keylog[0][1] > PRED_MAX_S + 3.0:
            self.keylog.popleft()

    def _key_down_at(self, k, t):
        """Was key k down on the board at time t (as far as this PC knows)?"""
        state = None
        first = None
        for e in self.keylog:
            if e[2] != k:
                continue
            if first is None:
                first = e
            if e[0] <= t:
                state = e[3]
        if state is not None:
            return state
        if first is not None:
            return not first[3]                 # before its first change in the log
        return k in self.prev_held

    def _predict(self, d, t_board, now, phase):
        """Your drone now: the newest state the board sent (time t_board on
        this PC's clock), flown on through your keys since, with the board's
        own model (arena.c fly() and collide(), in floats).  Keys reach the
        board KEY_DELAY_S after you press them, or when the link comes back."""
        if not d["alive"] or phase == COUNT or d["flags"] & 8 or "vx" not in d:
            return d
        T = min(now - t_board, PRED_MAX_S)
        if T <= 0.0:
            return d
        t = now - T
        x, y, z, vx, vy = d["x"], d["y"], d["z"], d["vx"], d["vy"]
        hdg, pitch, af, ar, band = d["hdg"], d["pitch"], d["af"], d["ar"], d["band"]
        down = {k: self._key_down_at(k, t) for k in HELD_KEYS}
        ev = sorted((e[0], e[2], e[3]) for e in self.keylog if t < e[0] <= now)
        turn_s = 0.0
        tr = int(down["RIGHT"]) - int(down["LEFT"])
        if tr:                                  # held since: the ramp the board is on
            pressed = max((e[0] for e in self.keylog if e[2] == ("RIGHT" if tr > 0 else "LEFT") and e[3]
                           and e[0] <= t), default=t - TURN_RAMP)
            turn_s = tr * min(TURN_RAMP, t - pressed)
        boxes = [b for b in self.city.values()
                 if b[0] - 30 < x < b[2] + 30 and b[1] - 30 < y < b[3] + 30]
        legs = [(tp["x"], tp["y"], tp["body"] + DR_M, tp["top"]) for tp in self.tpos.values()
                if abs(tp["x"] - x) < 40 and abs(tp["y"] - y) < 40]
        i = 0
        while t < now - 1e-6:
            while i < len(ev) and ev[i][0] <= t:
                _te, k, dn = ev[i]
                i += 1
                if k in down:
                    down[k] = dn
                elif dn and k in "12345":
                    band = int(k) - 1
                elif dn and k == "q":
                    band = max(0, band - 1)
                elif dn and k == "e":
                    band = min(4, band + 1)
            st = min(PRED_DT, now - t)
            fwd = int(down["w"]) - int(down["s"])
            right = int(down["d"]) - int(down["a"])
            turn = int(down["RIGHT"]) - int(down["LEFT"])
            aim = int(down["UP"]) - int(down["DOWN"])
            if turn == 0 or (turn_s > 0) != (turn > 0):
                turn_s = 0.0
            if turn:
                turn_s = turn * min(TURN_RAMP, abs(turn_s) + st)
            pct = 0.3 + 0.7 * abs(turn_s) / TURN_RAMP
            hdg = (hdg + turn * pct * YAW_RATE * st) % 360.0
            pitch = max(PITCH_MIN, min(PITCH_MAX, pitch + aim * PITCH_RATE * st))
            af += (fwd * A_MAX - af) * min(1.0, st / TAU_TILT)
            ar += (right * A_MAX - ar) * min(1.0, st / TAU_TILT)
            h = math.radians(hdg)
            sn, cs = math.sin(h), math.cos(h)
            vx += (af * sn + ar * cs) * st
            vy += (af * cs - ar * sn) * st
            vx -= vx * DRAG_K * st
            vy -= vy * DRAG_K * st
            vx, vy = max(-30.0, min(30.0, vx)), max(-30.0, min(30.0, vy))
            ox, oy = x, y
            x += vx * st
            y += vy * st
            z += max(-VZ_MAX, min(VZ_MAX, (BANDS[band] - z) * 2.0)) * st
            for x0, y0, x1, y1, bh in boxes:                 # arena.c collide()
                if z >= bh + DR_M:
                    continue
                if not (x0 - DR_M < x < x1 + DR_M and y0 - DR_M < y < y1 + DR_M):
                    continue
                was_x, was_y = x0 - DR_M < ox < x1 + DR_M, y0 - DR_M < oy < y1 + DR_M
                if was_x and was_y:
                    z = bh + DR_M
                else:
                    if not was_x:
                        x, vx = ox, 0.0
                    if not was_y:
                        y, vy = oy, 0.0
            for tx, ty, r, top in legs:
                dx, dy = x - tx, y - ty
                dd = math.hypot(dx, dy)
                if z <= top and dd < r:
                    if dd == 0.0:
                        dx, dd = 1.0, 1.0
                    x, y, vx, vy = tx + dx * r / dd, ty + dy * r / dd, 0.0, 0.0
            x, y = max(-LIM, min(LIM, x)), max(-LIM, min(LIM, y))
            t += st
        return dict(d, x=x, y=y, z=z, vx=vx, vy=vy, hdg=hdg, pitch=pitch, af=af, ar=ar, band=band)

    def _smooth(self, drones, dt):
        """No jumps: when new cycles change where a drone is drawn, the
        difference is kept and fades over SMOOTH_S (not for a respawn)."""
        fresh = self.gen != self.shown_gen
        self.shown_gen = self.gen
        fade = math.exp(-dt / SMOOTH_S)
        for slot in [s for s in self.err if s not in drones]:
            del self.err[slot]
        for slot, d in drones.items():
            if not d["alive"]:
                self.err.pop(slot, None)
                self.shown.pop(slot, None)
                continue
            e = self.err.get(slot)
            prev = self.shown.get(slot)
            if fresh and prev is not None:
                # where it would be now had nothing new come: last drawn, moved on
                ex = prev[0] + d.get("vx", 0.0) * dt - d["x"]
                ey = prev[1] + d.get("vy", 0.0) * dt - d["y"]
                ez = prev[2] - d["z"]
                eh = _wrap180(prev[3] - d["hdg"])
                if abs(ex) + abs(ey) + abs(ez) < 8.0:
                    e = [ex, ey, ez, eh]
                else:
                    e = None                            # a respawn: go there
            if e is not None:
                e = [v * fade for v in e]
                if abs(e[0]) + abs(e[1]) + abs(e[2]) < 0.005 and abs(e[3]) < 0.1:
                    e = None
            if e is not None:
                self.err[slot] = e
                d = drones[slot] = dict(d)
                d["x"] += e[0]
                d["y"] += e[1]
                d["z"] += e[2]
                d["hdg"] = (d["hdg"] + e[3]) % 360.0
            else:
                self.err.pop(slot, None)
            self.shown[slot] = (d["x"], d["y"], d["z"], d["hdg"])

    # ---- helpers -------------------------------------------------------------
    def _font(self, size, bold=False):
        f = self.fnt(size, bold)
        if f not in self.fonts:
            self.fonts[f] = tkfont.Font(family=f[0], size=f[1], weight="bold" if bold else "normal")
        return f

    def _tw(self, font, text):
        fo = self.fonts.get(font)
        return fo.measure(text) if fo else len(text) * font[1] * 0.8

    def _line3(self, a, b, fill, width=1, dash=None):
        seg = self.cam.seg(a, b)
        if seg:
            self.L.line(seg[:4], fill, width, dash)
        return seg

    def _poly3(self, pts, fill, outline="", width=1):
        flat = self.cam.poly(pts)
        if flat:
            self.L.poly(flat, fill, outline, width)
        return flat

    def _dot3(self, p, r_m, fill, lo=1.2, hi=9.0, outline=""):
        q = self.cam.project(p)
        if q:
            r = max(lo, min(hi, self.cam.f * r_m / q[2]))
            self.L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, fill=fill, outline=outline)
        return q

    def _depth(self, p):
        c = self.cam
        return (p[0] - c.pos[0]) * c.fwd[0] + (p[1] - c.pos[1]) * c.fwd[1] + (p[2] - c.pos[2]) * c.fwd[2]

    def _fogk(self, dist):
        far = self.fog_far
        return round(min(0.85, max(0.0, (dist - 25.0) / (far - 25.0) * 0.9)) * 25) / 25.0

    def _visible(self, p, r):
        """Could a sphere of radius r round p be on the picture?"""
        x, y, z = self.cam.to_cam(p)
        if z < -r:
            return False
        slack = r * 1.5
        return abs(x) <= z * self.cam.kx + slack and abs(y) <= z * self.cam.ky + slack

    # ---- the logos ---------------------------------------------------------------
    def _emblem(self, L, t, x, y, r, sx=1.0, word=False, word_col="#ffffff"):
        """A station's logo, radius r at (x, y) - squashed across by sx when it spins:
          Yandex    the red circle with the white Я
          Beeline   the black circle with two yellow bands
          Ucell     the purple rounded square with the white "Ucell"
        word: the name beside it, for Yandex and Beeline (Ucell's is in its logo)."""
        if r < 2.5:
            return
        rx = max(0.6, r * abs(sx))
        if t == 0:
            L.oval(x - rx, y - r, x + rx, y + r, fill="#fc3f1d", outline="")
            if r >= 5 and abs(sx) > 0.5:
                L.text(x + r * 0.05, y + r * 0.03, "Я", "#ffffff", ("Arial", -max(6, int(r * 1.35)), "bold"))
        elif t == 1:
            L.oval(x - rx, y - r, x + rx, y + r, fill="#141414", outline="")
            # black, yellow, black, yellow, black: the bands' edges at 16, 37, 63, 84 % down
            for ya, yb in ((-0.688, -0.266), (0.258, 0.680)) if r >= 4 else ((-0.5, 0.5),):
                ys = [ya + (yb - ya) * k / 3 for k in range(4)]
                left = [(x - rx * math.sqrt(1 - v * v), y + v * r) for v in ys]
                right = [(x + rx * math.sqrt(1 - v * v), y + v * r) for v in reversed(ys)]
                L.poly([c for p in left + right for c in p], "#ffc800")
        else:
            c = min(rx, r) * 0.42                          # the rounded corners
            pts = []
            for cx, cy, a0 in ((x + rx - c, y - r + c, -90), (x + rx - c, y + r - c, 0),
                               (x - rx + c, y + r - c, 90), (x - rx + c, y - r + c, 180)):
                for k in range(4):
                    a = math.radians(a0 + k * 30)
                    pts += [cx + c * math.cos(a), cy + c * math.sin(a)]
            L.poly(pts, "#642d86")
            if r >= 7 and abs(sx) > 0.6:
                L.text(x, y + r * 0.04, "Ucell", "#ffffff", ("Arial", -max(6, int(rx * 0.56)), "bold"))
        if word and abs(sx) > 0.7 and t < 2:
            L.text(x + rx + r * 0.35, y, ("Yandex", "beeline")[t], word_col, ("Arial", -max(7, int(r * 1.1)), "bold"),
                   anchor="w")

    # ---- the city's shape, worked out once -----------------------------------------
    def _geometry(self):
        self.geo_dirty = False
        self.blds = []
        for i, (x0, y0, x1, y1, h) in sorted(self.city.items()):
            area = (x1 - x0) * (y1 - y0)
            glass = i % 3 == 1 and h >= 14
            self.blds.append({
                "i": i, "box": (x0, y0, x1, y1, h),
                "col": GLASS_COLS[i % len(GLASS_COLS)] if glass else BLD_COLS[i % len(BLD_COLS)], "glass": glass,
                "c": ((x0 + x1) / 2, (y0 + y1) / 2, h / 2), "r": math.hypot(x1 - x0, y1 - y0, h) / 2 + 4.5,
                "neon": NEON[i % len(NEON)] if (i % 4 == 1 and h >= 12) else None,
                "tank": (x0 + 1.2, y0 + 1.2, x0 + 3.2, y0 + 3.2, h, h + 2.4) if i % 3 == 0 else None,
                "heli": i % 5 == 2 and h >= 14 and area > 160,
                "ac": ((x1 - 3.0, y1 - 3.0, x1 - 1.4, y1 - 1.4, h, h + 1.1),
                       (x1 - 5.4, y1 - 3.0, x1 - 3.8, y1 - 1.4, h, h + 1.1)) if i % 4 == 3 else (),
                "board": i % 6 == 4 and h >= 15 and (x1 - x0) >= 8,
                "antenna": h >= 18})
        self.subst, self.cables, self.trees = [], [], []
        for t, tp in self.tpos.items():
            x, y = tp["x"], tp["y"]
            n = math.hypot(x, y) or 1.0
            ox, oy = x / n, y / n                         # outward, away from the centre
            px, py = -oy, ox                              # across
            cx, cy = x + ox * 7.5, y + oy * 7.5           # the substation house, outward of the legs
            self.subst.append((t, "house", (cx - 2.6, cy - 2.6, cx + 2.6, cy + 2.6, 0.0, 3.6)))
            for s in (-1, 1):                             # two transformers beside it
                tx, ty = cx + px * s * 4.6, cy + py * s * 4.6
                self.subst.append((t, "trafo", (tx - 0.9, ty - 0.9, tx + 0.9, ty + 0.9, 0.0, 2.4)))
            # power lines leaving the station, over the fence to a pylon at the edge
            ex, ey = x + ox * 30.0, y + oy * 30.0
            lines = []
            for z, s in ((20.0, -1), (20.0, 1), (14.0, -1), (14.0, 1)):
                ax, ay = x + px * s * 5.5, y + py * s * 5.5
                bx, by = ex + px * s * 3.0, ey + py * s * 3.0
                bz = z - 7.0
                pts = []
                for k in range(7):
                    u = k / 6.0
                    pts.append((ax + (bx - ax) * u, ay + (by - ay) * u, z + (bz - z) * u - 3.2 * 4 * u * (1 - u)))
                lines.append(pts)
            self.cables.append((t, lines, (ex, ey), (px, py)))
            base = math.atan2(oy, ox)
            for da in (1.35, 1.75, -1.35, -1.75):         # trees round the plaza, clear of the house and the spawn
                a = base + da
                self.trees.append((x + 9.6 * math.cos(a), y + 9.6 * math.sin(a)))
        for k in range(12):                               # and round the central square
            a = k * math.pi / 6 + math.pi / 12
            self.trees.append((18.5 * math.cos(a), 18.5 * math.sin(a)))

    # ---- the world -------------------------------------------------------------
    def _sky_point(self, az, el, dist=900.0):
        c = self.cam.pos
        return (c[0] + dist * math.sin(az) * math.cos(el), c[1] + dist * math.cos(az) * math.cos(el),
                c[2] + dist * math.sin(el))

    def _sky_and_ground(self, x0, y0, w, h, Q, drones, tw, now):
        L, cam = self.L, self.cam
        hy = max(y0, min(y0 + h, cam.horizon_y()))
        n = Q["sky"]
        for i in range(n):
            ya, yb = y0 + (hy - y0) * i / n, y0 + (hy - y0) * (i + 1) / n
            k = (i + 0.5) / n * (len(SKY) - 1)
            j = min(len(SKY) - 2, int(k))
            L.rect(x0, ya, x0 + w, yb + 1, fill=_blend(SKY[j], SKY[j + 1], k - j))
        L.rect(x0, hy, x0 + w, y0 + h, fill=ASPHALT)
        if Q["stars"]:
            for az, el, size, ph in self.stars[:Q["stars"]]:
                q = cam.project(self._sky_point(az, el))
                if q and q[1] < hy - 4:
                    tw_ = 0.55 + 0.45 * math.sin(now * 2.3 + ph) if size > 1.2 else 1.0
                    s = size * (0.8 + 0.4 * tw_)
                    L.rect(q[0] - s / 2, q[1] - s / 2, q[0] + s / 2, q[1] + s / 2,
                           fill=_blend("#3b4170", "#ffffff", tw_))
        if Q["moon"]:
            q = cam.project(self._sky_point(math.radians(205), math.radians(30)))
            if q:
                r = cam.f * 0.045
                if Q["bloom"]:
                    for k, c in ((2.6, "#1d2350"), (1.8, "#2c3366"), (1.35, "#4a4f7c")):
                        L.oval(q[0] - r * k, q[1] - r * k, q[0] + r * k, q[1] + r * k, fill=c, outline="")
                L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, fill="#f3ecd2", outline="")
                for cx, cy, cr in ((-0.3, -0.2, 0.22), (0.25, 0.3, 0.16), (0.35, -0.35, 0.1)):
                    L.oval(q[0] + cx * r - cr * r, q[1] + cy * r - cr * r, q[0] + cx * r + cr * r,
                           q[1] + cy * r + cr * r, fill="#d9d0b4", outline="")
        if Q["clouds"]:
            for az, el, wk, hk in self.clouds[:Q["clouds"]]:
                q = cam.project(self._sky_point(az + now * 0.004, el))
                if q and q[1] < hy:
                    cw, ch = cam.f * wk, cam.f * hk
                    L.oval(q[0] - cw, q[1] - ch, q[0] + cw, q[1] + ch, fill="#221d3f", outline="#3d3360")
                    L.oval(q[0] - cw * 0.55, q[1] - ch * 1.5, q[0] + cw * 0.35, q[1] + ch * 0.4, fill="#262145",
                           outline="")
        if Q["skyline"]:                                   # the city beyond the edge
            px, py = cam.pos[0], cam.pos[1]
            fwd_a = math.radians(cam.heading_deg)
            half = math.radians(cam.fov_deg) * 0.75
            blink = int(now * 1.5)
            layers = ((560.0, self.skyline_b, SKYLINE2), (420.0, self.skyline, SKYLINE)) if Q["skyline2"] else \
                ((420.0, self.skyline, SKYLINE),)
            for R, segs, col in layers:                     # one silhouette polygon a layer
                ring, tips = [], []
                for a0, a1, ht, wins in segs:
                    rel = (((a0 + a1) / 2 - fwd_a) + math.pi) % (2 * math.pi) - math.pi
                    if abs(rel) > half:
                        continue
                    p0 = (px + R * math.sin(a0), py + R * math.cos(a0))
                    p1 = (px + R * math.sin(a1), py + R * math.cos(a1))
                    ring.append((rel, [(p0[0], p0[1], -2.0), (p0[0], p0[1], ht), (p1[0], p1[1], ht), (p1[0], p1[1], -2.0)]))
                    if Q["skyline2"] and R < 500:
                        for u, v in wins:
                            tips.append(((p0[0] + (p1[0] - p0[0]) * u, p0[1] + (p1[1] - p0[1]) * u, ht * v), "#e0b860", 1))
                    if ht > 60 and (blink + int(a0 * 10)) % 2:
                        tips.append((((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2, ht + 2), ALARM, 1.5))
                ring.sort(key=lambda r: -r[0])                  # left to right on the screen
                pts = [p for _rel, quad in ring for p in quad]
                if len(pts) >= 4:
                    self._poly3(pts, col)
                for p, c, s in tips:
                    q = cam.project(p)
                    if q:
                        L.rect(q[0] - s, q[1] - s, q[0] + s, q[1] + s, fill=c)
        self._poly3([(-LIM - 6, -LIM - 6, 0), (LIM + 6, -LIM - 6, 0), (LIM + 6, LIM + 6, 0), (-LIM - 6, LIM + 6, 0)],
                    "#1d2029")
        if Q["blocks"]:
            for bx in range(-3, 4):
                for by in range(-3, 4):
                    if bx == 0 and by == 0:
                        continue
                    x, y = bx * BLOCK_PITCH, by * BLOCK_PITCH
                    if abs(cam.pos[0] - x) + abs(cam.pos[1] - y) > Q["far"] + 20 or not self._visible((x, y, 0.0), 17.0):
                        continue
                    e = BLOCK_HALF + 0.6
                    self._poly3([(x - e, y - e, 0), (x + e, y - e, 0), (x + e, y + e, 0), (x - e, y + e, 0)],
                                SIDEWALK, "#353a46" if Q["modern"] else "")
        if Q["lanes"]:
            for s in STREETS:
                self._line3((s, -LIM, 0.01), (s, LIM, 0.01), LANE, 1, (6, 6) if Q["modern"] else None)
                self._line3((-LIM, s, 0.01), (LIM, s, 0.01), LANE, 1, (6, 6) if Q["modern"] else None)
        # the central square: a pedestal under the pickups, a fountain round it
        self._poly3([(16.0 * math.cos(a), 16.0 * math.sin(a), 0.02) for a in [i * math.pi / 8 for i in range(16)]],
                    "#252a38", "#3a4256")
        if Q["extras"]:
            ring = [(6.5 * math.cos(a), 6.5 * math.sin(a), 0.35) for a in [i * math.pi / 8 for i in range(16)]]
            self._poly3(ring, "#1d4f63", "#7fdbff", 2)
        for t, tp in self.tpos.items():                    # the plazas, each in its station's colour
            pts = [(tp["x"] + 10.5 * math.cos(a), tp["y"] + 10.5 * math.sin(a), 0.02)
                   for a in [i * math.pi / 8 for i in range(16)]]
            self._poly3(pts, TEAM_DEEP[t], _blend(TEAM_COL[t], ASPHALT, 0.4), 2)
        for a, b in (((-LIM, -LIM), (LIM, -LIM)), ((LIM, -LIM), (LIM, LIM)), ((LIM, LIM), (-LIM, LIM)),
                     ((-LIM, LIM), (-LIM, -LIM))):
            self._line3((a[0], a[1], 0.05), (b[0], b[1], 0.05), "#3fa7d6", 2)
        if Q["shadows"]:
            for d in drones.values():
                if d["alive"]:
                    s = (0.5 + 0.15 * d.get("lvl", 1)) * DRONE_K
                    self._poly3([(d["x"] - s, d["y"], 0.03), (d["x"], d["y"] - s, 0.03), (d["x"] + s, d["y"], 0.03),
                                 (d["x"], d["y"] + s, 0.03)], "#101217")

    def _box(self, box, base, fk, roof=None, edges=True):
        """An upright box (x0, y0, x1, y1, z0, z1): the walls the camera sees,
        and the roof if it is above it.  Returns the walls drawn."""
        cam, L = self.cam, self.L
        x0, y0, x1, y1, z0, z1 = box
        px, py, pz = cam.pos
        faces = []
        if px < x0:
            faces.append(((x0, y1), (x0, y0), "w"))
        elif px > x1:
            faces.append(((x1, y0), (x1, y1), "e"))
        if py < y0:
            faces.append(((x0, y0), (x1, y0), "s"))
        elif py > y1:
            faces.append(((x1, y1), (x0, y1), "n"))
        drawn = []
        edge = edges and fk < 0.3                         # an outline only close up: each costs a paint
        for (ax, ay), (bx, by), side in faces:
            col = _blend(_blend("#000000", base, SHADE[side]), FOG, fk)
            flat = cam.poly([(ax, ay, z0), (bx, by, z0), (bx, by, z1), (ax, ay, z1)])
            if flat:
                L.poly(flat, col, _blend(col, "#000000", 0.35) if edge else "")
                drawn.append(((ax, ay), (bx, by), side, col))
        if pz > z1:
            col = _blend(_blend("#000000", roof or base, SHADE["u"]), FOG, fk)
            flat = cam.poly([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)])
            if flat:
                L.poly(flat, col, _blend("#5d6b82", FOG, fk) if edge else "")
        return drawn

    def _silhouette(self, box, col):
        """A far building as ONE polygon: the outline of its eight corners on
        the screen.  Fog has flattened its walls' shading by then, and each
        canvas item costs a paint.  False if a corner is behind the camera."""
        x0, y0, x1, y1, z0, z1 = box
        pr = self.cam.project
        pts = []
        for x in (x0, x1):
            for y in (y0, y1):
                for z in (z0, z1):
                    q = pr((x, y, z))
                    if q is None:
                        return False
                    pts.append((q[0], q[1]))
        pts.sort()
        lo, hi = [], []                                  # the convex hull (monotone chain)
        for p in pts:
            while len(lo) >= 2 and (lo[-1][0] - lo[-2][0]) * (p[1] - lo[-2][1]) - (lo[-1][1] - lo[-2][1]) * (p[0] - lo[-2][0]) <= 0:
                lo.pop()
            lo.append(p)
        for p in reversed(pts):
            while len(hi) >= 2 and (hi[-1][0] - hi[-2][0]) * (p[1] - hi[-2][1]) - (hi[-1][1] - hi[-2][1]) * (p[0] - hi[-2][0]) <= 0:
                hi.pop()
            hi.append(p)
        hull = lo[:-1] + hi[:-1]
        if len(hull) >= 3:
            self.L.poly([v for p in hull for v in p], col)
        return True

    def _building(self, b, dist, Q, now):
        cam, L = self.cam, self.L
        x0, y0, x1, y1, h = b["box"]
        fk = self._fogk(dist)
        glass = b["glass"] and Q["modern"]
        if dist > max(Q["win"], Q["solid"]) and not (b["neon"] and Q["extras"]):
            base = b["col"] if glass else BLD_COLS[b["i"] % 7]
            if self._silhouette((x0, y0, x1, y1, 0.0, h), _blend(_blend("#000000", base, 0.62), FOG, fk)):
                if Q["billboards"] and b["board"] and dist < 170:
                    self._billboard(b, dist, fk, now)
                if Q["extras"] and b["antenna"] and int(now * 1.3 + b["i"]) % 2:
                    self._dot3(((x0 + x1) / 2, (y0 + y1) / 2, h + 4), 0.25, ALARM, 1.5, 5.0)
                return
        walls = self._box((x0, y0, x1, y1, 0.0, h), b["col"] if glass or not b["glass"] else BLD_COLS[b["i"] % 7], fk,
                          "#3a3f4a" if b["glass"] else None, Q["edges"])
        if walls and glass and dist < Q["win"]:           # a glass tower: mullions and floor lines
            mc = _blend("#9fd8ff", FOG, fk * 0.8 + 0.25)
            fc = _blend("#6fb6d8", FOG, fk * 0.8 + 0.35)
            for (ax, ay), (bx, by), side, _col in walls:
                ln = abs(bx - ax) + abs(by - ay)
                nx, ny = NUDGE[side]
                steps = max(2, int(ln / 4.0))
                for k in range(1, steps):
                    u = k / steps
                    px, py = ax + (bx - ax) * u + nx, ay + (by - ay) * u + ny
                    self._line3((px, py, 0.5), (px, py, h - 0.4), mc)
                z = 3.2
                while z < h - 1.0:
                    self._line3((ax + nx, ay + ny, z), (bx + nx, by + ny, z), fc)
                    z += 6.4
        elif walls and dist < Q["win"]:
            wdt = max(1, min(4, int(cam.f * 0.6 / max(dist, 1.0))))
            near = dist < Q["win_near"]
            for (ax, ay), (bx, by), side, col in walls:
                ln = abs(bx - ax) + abs(by - ay)
                ux, uy = (bx - ax) / ln, (by - ay) / ln
                nx, ny = NUDGE[side]
                fl, z = 0, 2.6
                while z < h - 1.0:
                    seed = (b["i"] * 31 + fl * 7 + int(ax + ay)) % 10
                    if seed < 8:
                        wc = _blend(_blend(col, WIN_WARM if seed < 6 else WIN_COOL, 0.85), FOG, fk)
                        if near:                    # separate windows: one dashed line a floor
                            on = max(2, min(255, int(cam.f * 1.5 / max(dist, 1.0))))
                            off = max(1, min(255, int(cam.f * 0.9 / max(dist, 1.0))))
                            self._line3((ax + ux * 0.9 + nx, ay + uy * 0.9 + ny, z),
                                        (bx - ux * 0.6 + nx, by - uy * 0.6 + ny, z), wc, wdt, (on, off))
                        else:
                            self._line3((ax + ux * 0.8 + nx, ay + uy * 0.8 + ny, z),
                                        (bx - ux * 0.8 + nx, by - uy * 0.8 + ny, z), wc, wdt)
                    z += 3.2
                    fl += 1
        if Q["extras"] and walls and b["neon"] and dist < 140:       # a neon sign high on the wall
            glow = _blend(b["neon"], FOG, fk * 0.6)
            for (ax, ay), (bx, by), side, _col in walls:
                nx, ny = NUDGE[side]
                ax2, ay2 = ax + (bx - ax) * 0.22 + nx, ay + (by - ay) * 0.22 + ny
                bx2, by2 = ax + (bx - ax) * 0.78 + nx, ay + (by - ay) * 0.78 + ny
                self._poly3([(ax2, ay2, h - 3.6), (bx2, by2, h - 3.6), (bx2, by2, h - 1.4), (ax2, ay2, h - 1.4)],
                            _blend(glow, "#000000", 0.55), glow, 2)
                if Q["reflect"] and dist < 110:            # its light on the wet street
                    ox, oy = nx * 80, ny * 80
                    self._poly3([(ax2, ay2, 0.03), (bx2, by2, 0.03), (bx2 + ox, by2 + oy, 0.03),
                                 (ax2 + ox, ay2 + oy, 0.03)], _blend(b["neon"], ASPHALT, 0.78))
        roof_seen = cam.pos[2] > h and dist < 90
        if Q["props"] and b["tank"] and roof_seen:          # a water tank on the roof
            self._box(b["tank"], "#5b6170", fk)
        if Q["modern"] and roof_seen:
            for ac in b["ac"]:                              # air conditioners
                self._box(ac, "#6b7280", fk)
            if b["heli"]:                                   # a helipad
                mx, my = (x0 + x1) / 2, (y0 + y1) / 2
                self._poly3([(mx + 3.2 * math.cos(a), my + 3.2 * math.sin(a), h + 0.05)
                             for a in [i * math.pi / 8 for i in range(16)]], _blend("#2f3542", FOG, fk), "#ffd54f", 2)
                for a, b2 in (((-1.0, -1.2), (-1.0, 1.2)), ((1.0, -1.2), (1.0, 1.2)), ((-1.0, 0.0), (1.0, 0.0))):
                    self._line3((mx + a[0], my + a[1], h + 0.08), (mx + b2[0], my + b2[1], h + 0.08), "#ffd54f", 2)
        if Q["billboards"] and b["board"] and dist < 170:   # a screen on the roof, showing a station
            self._billboard(b, dist, fk, now)
        if Q["extras"] and b["antenna"]:
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            self._line3((mx, my, h), (mx, my, h + 4), _blend("#7c8696", FOG, fk))
            if int(now * 1.3 + b["i"]) % 2:
                q = cam.project((mx, my, h + 4))
                if q:
                    r = max(1.5, min(5.0, cam.f * 0.25 / q[2]))
                    if Q["bloom"]:
                        L.oval(q[0] - r * 2.2, q[1] - r * 2.2, q[0] + r * 2.2, q[1] + r * 2.2, fill="", outline="#5a1f2a",
                               width=2)
                    L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, fill=ALARM)

    def _billboard(self, b, dist, fk, now):
        """A big screen standing on the roof, facing the middle of the city."""
        x0, y0, x1, y1, h = b["box"]
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        n = math.hypot(mx, my) or 1.0
        fx, fy = -mx / n, -my / n                          # faces the centre
        ax, ay = -fy, fx
        hw = min(5.0, (x1 - x0) * 0.35)
        z0, z1 = h + 1.2, h + 6.0
        pts = [(mx - ax * hw, my - ay * hw, z0), (mx + ax * hw, my + ay * hw, z0), (mx + ax * hw, my + ay * hw, z1),
               (mx - ax * hw, my - ay * hw, z1)]
        cp = self.cam.pos
        facing = (cp[0] - mx) * fx + (cp[1] - my) * fy > 0
        self._line3((mx - ax * hw * 0.6, my - ay * hw * 0.6, h), (mx - ax * hw * 0.6, my - ay * hw * 0.6, z0), "#4a5060", 2)
        self._line3((mx + ax * hw * 0.6, my + ay * hw * 0.6, h), (mx + ax * hw * 0.6, my + ay * hw * 0.6, z0), "#4a5060", 2)
        if not facing:
            self._poly3(pts, _blend("#20242c", FOG, fk), "#3a404c")
            return
        t = (int(now / 4.0) + b["i"]) % 3
        self._poly3(pts, _blend(TEAM_DEEP[t], FOG, fk * 0.7), _blend(TEAM_COL[t], FOG, fk * 0.5), 2)
        q = self.cam.project((mx, my, (z0 + z1) / 2))
        if q:
            r = min(70.0, self.cam.f * 1.7 / q[2])
            self._emblem(self.L, t, q[0] - r * 0.9, q[1], r, word=r > 9, word_col="#ffffff")

    def _substation(self, t, kind, box, dist, Q):
        fk = self._fogk(dist)
        if kind == "house":
            walls = self._box(box, "#3b4150", fk, edges=Q["edges"])
            if not Q["props"]:                             # LOW: the house alone, no band
                return
            col = _blend(TEAM_COL[t], FOG, fk)
            z1 = box[5]
            for (ax, ay), (bx, by), side, _c in walls:     # a band in the station's colour
                nx, ny = NUDGE[side]
                self._poly3([(ax + nx, ay + ny, z1 - 1.0), (bx + nx, by + ny, z1 - 1.0), (bx + nx, by + ny, z1 - 0.4),
                             (ax + nx, ay + ny, z1 - 0.4)], col)
        elif Q["props"]:
            self._box(box, "#59606e", fk)

    def _cables(self, lines, end, across, dist):
        col = _blend("#5d6577", FOG, self._fogk(dist))
        for pts in lines:                                 # one item a cable: each item costs a paint
            for run in self.cam.polyline(pts if dist < 80 else pts[::3]):
                self.L.line(run, col)
        ex, ey = end                                      # the pylon at the edge
        px, py = across
        self._line3((ex, ey, 0.0), (ex, ey, 16.0), col, 2)
        for z in (13.0, 7.0):
            self._line3((ex - px * 3.4, ey - py * 3.4, z), (ex + px * 3.4, ey + py * 3.4, z), col, 2)

    def _tower(self, t, tw, dist, now, Q):
        L, cam = self.L, self.cam
        tp = self.tpos[t]
        x, y, z0, z1, top = tp["x"], tp["y"], tp["z0"], tp["z1"], tp["top"]
        active, hp, _place = tw.get(t, (1, 100, 0))
        fallen = active and hp <= 0
        col = TEAM_COL[t] if active else "#5b6573"
        fk = self._fogk(dist)
        steel = _blend(STEEL if not fallen else "#4a4f57", FOG, fk)
        lw = max(1, min(6, int(cam.f * 0.18 / max(dist, 1.0))))
        corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
        for sx, sy in corners:                              # the legs
            self._line3((x + sx * 3.4, y + sy * 3.4, 0), (x + sx * 1.5, y + sy * 1.5, z0), steel, lw + 1)
        # 2026-12-02: a station does not animate - nothing here depends on the time
        if Q["modern"] and not fallen and active:           # LED strips up the legs
            led = _blend(_blend(col, "#ffffff", 0.1), FOG, fk)
            for sx, sy in corners:
                self._line3((x + sx * 3.1, y + sy * 3.1, 0.5), (x + sx * 1.3, y + sy * 1.3, z0 - 0.5), led, max(1, lw - 1))
        nlev = Q["lattice"] if dist < 90 else min(Q["lattice"], 2)
        if nlev:                                            # the lattice: two zigzags a face make the X's
            lv = [(z0 * i / nlev, 3.4 - 1.9 * i / nlev) for i in range(nlev + 1)]
            for k in range(4):
                (ax, ay), (bx, by) = corners[k], corners[(k + 1) % 4]
                for flip in (0, 1):
                    pts = []
                    for i, (zz, hh) in enumerate(lv):
                        cx_, cy_ = (ax, ay) if (i + flip) % 2 == 0 else (bx, by)
                        pts.append((x + cx_ * hh, y + cy_ * hh, zz))
                    for run in cam.polyline(pts):
                        L.line(run, steel)
        n = math.hypot(x, y) or 1.0
        px, py = -y / n, x / n
        if Q["extras"] and not fallen:                      # crossarms, insulators, warning lights
            for z in (14.0, 20.0):
                self._line3((x - px * 5.8, y - py * 5.8, z), (x + px * 5.8, y + py * 5.8, z), steel, lw)
                for s in (-1, 1):
                    tip = (x + px * s * 5.5, y + py * s * 5.5, z)
                    self._line3(tip, (tip[0], tip[1], z - 1.2), "#cfd8dc", max(1, lw - 1))
                    if z == 20.0:                           # warning lights, steady
                        self._dot3((x + px * s * 5.8, y + py * s * 5.8, z + 0.3), 0.2, ALARM, 1.5, 4.0)
        if Q["modern"] and not fallen:                      # a deck round the bottom of the core
            ring = [(x + 4.4 * math.cos(a), y + 4.4 * math.sin(a), z0 - 0.6) for a in [i * math.pi / 6 for i in range(12)]]
            self._poly3(ring, _blend("#2b313c", FOG, fk), _blend(col, FOG, fk), 2)
        # the core: a glowing block, brighter the more HP it has
        r = 1.8
        if fallen:
            core = "#26272b"
            edge = "#ff7043"
        else:
            core = _blend(TEAM_DEEP[t], col, (0.35 + 0.65 * hp / 100.0) * 0.85) if active else "#3a414b"
            edge = _blend(col, "#ffffff", 0.35) if active else "#6b7480"
        cx, cy, cz = cam.pos
        sides = []
        if cx < x - r:
            sides.append(((x - r, y + r), (x - r, y - r)))
        elif cx > x + r:
            sides.append(((x + r, y - r), (x + r, y + r)))
        if cy < y - r:
            sides.append(((x - r, y - r), (x + r, y - r)))
        elif cy > y + r:
            sides.append(((x + r, y + r), (x - r, y + r)))
        for (ax, ay), (bx, by) in sides:
            self._poly3([(ax, ay, z0), (bx, by, z0), (bx, by, z1), (ax, ay, z1)], core, edge, 2)
        if cz > z1:
            self._poly3([(x - r, y - r, z1), (x + r, y - r, z1), (x + r, y + r, z1), (x - r, y + r, z1)], core, edge, 2)
        mid = (x, y, (z0 + z1) / 2)
        q = cam.project(mid)
        if q and active and not fallen and Q["glow"]:       # the glow and the energy ring, still
            for rr, wd in ((5.5, 1), (4.2, 2)):
                rad = cam.f * rr / q[2]
                L.oval(q[0] - rad, q[1] - rad, q[0] + rad, q[1] + rad,
                       outline=_blend(col, FOG, 0.45 if rr > 5 else 0.15), width=wd)
            nring = 8 if Q["extras"] else 4
            ring_col = _blend(col, "#ffffff", 0.4)
            for i in range(nring):
                a = t + i * 2 * math.pi / nring
                b = a + math.pi / nring
                self._line3((x + 3.6 * math.cos(a), y + 3.6 * math.sin(a), mid[2]),
                            (x + 3.6 * math.cos(b), y + 3.6 * math.sin(b), mid[2]), ring_col, 2)
        qe = cam.project((x, y, z0 - 4.0))                  # the logo, a sign just under the core
        if qe:
            rr = min(60.0, cam.f * 2.3 / qe[2])
            self._emblem(L, t, qe[0], qe[1], rr)
            if Q["modern"] and rr > 12:
                fw = ("Arial", -max(8, int(rr * 0.55)), "bold")
                if t < 2:
                    L.text(qe[0], qe[1] + rr * 1.45, ("Yandex", "beeline")[t], "#ffffff", fw)
        if not fallen:                                       # the spire and its light, steady
            self._line3((x, y, z1), (x, y, top), steel, lw)
            qt = cam.project((x, y, top))
            if qt:
                rad = max(2.0, min(9.0, cam.f * 0.4 / qt[2]))
                L.oval(qt[0] - rad, qt[1] - rad, qt[0] + rad, qt[1] + rad, fill=ALARM)
            if Q["modern"] and active:                       # the holo-logo over the top, facing you
                qh = cam.project((x, y, top + 6.0))
                if qh:
                    rr = min(80.0, cam.f * 3.0 / qh[2])
                    self._emblem(L, t, qh[0], qh[1], rr)
                    if Q["glow"]:
                        L.oval(qh[0] - rr * 1.15, qh[1] - rr * 0.25 + rr * 1.3, qh[0] + rr * 1.15,
                               qh[1] + rr * 0.25 + rr * 1.3, outline=_blend(col, FOG, 0.3), width=2)
        ql = cam.project((x, y, top + (12.0 if Q["modern"] else 3.5)))   # the label: name, HP bar
        if ql and ql[2] < 300:
            fl = self._font(11 if ql[2] > 70 else 13, bold=True)
            status = "OFFLINE" if not active else ("FALLEN" if fallen else f"{hp} HP")
            L.text(ql[0], ql[1] - fl[1] * 1.3, f"{TEAMS[t]}  {status}", col, fl)
            if active:
                bw, bh = max(60.0, min(200.0, cam.f * 9 / ql[2])), max(5.0, fl[1] * 0.55)
                L.rect(ql[0] - bw / 2, ql[1], ql[0] + bw / 2, ql[1] + bh, fill="#1b1e24", outline="#000000")
                L.rect(ql[0] - bw / 2, ql[1], ql[0] - bw / 2 + bw * max(0, hp) / 100.0, ql[1] + bh, fill=col)
            for m in self.marks:                             # "+5": it mended itself (shown, not floated)
                if m["team"] == t:
                    age = now - m["t0"]
                    if 0 <= age < 1.2:
                        L.text(ql[0] + bw / 2 + 18 if active else ql[0], ql[1], m["txt"], HEAL_COL,
                               self._font(12, bold=True))

    def _car(self, car, now, dist, Q):
        L, cam = self.L, self.cam
        axis, s, d, sp, ph, col = car
        along = (ph + sp * now) % 260.0 - 130.0
        if abs(along) > 121.0:
            return
        along *= d
        if axis == 0:
            x, y, hx, hy = along, s - d * 1.8, d, 0.0
        else:
            x, y, hx, hy = s + d * 1.8, along, 0.0, d
        lx, ly, wx, wy = hx * 2.1, hy * 2.1, -hy * 0.9, hx * 0.9
        if dist < 90:
            self._poly3([(x - lx - wx, y - ly - wy, 1.2), (x + lx - wx, y + ly - wy, 1.2),
                         (x + lx + wx, y + ly + wy, 1.2), (x - lx + wx, y - ly + wy, 1.2)],
                        _blend(col, FOG, self._fogk(dist)), "#0b0d10")
        if Q["reflect"] and dist < 70:                        # headlight beams on the road
            self._poly3([(x + lx - wx * 0.6, y + ly - wy * 0.6, 0.03), (x + lx + wx * 0.6, y + ly + wy * 0.6, 0.03),
                         (x + lx * 4 + wx * 1.6, y + ly * 4 + wy * 1.6, 0.03), (x + lx * 4 - wx * 1.6, y + ly * 4 - wy * 1.6, 0.03)],
                        "#3b3a33")
        for (px, py, pz), lc in (((x + lx, y + ly, 0.7), "#fff6c8"), ((x - lx, y - ly, 0.8), "#ff3b30")):
            self._dot3((px, py, pz), 0.22, lc, 1.2, 4.0)

    def _tree(self, x, y, dist):
        L, cam = self.L, self.cam
        q = cam.project((x, y, 3.4))
        if not q:
            return
        fk = self._fogk(dist)
        self._line3((x, y, 0.0), (x, y, 2.4), _blend("#4e342e", FOG, fk), max(1, min(5, int(cam.f * 0.25 / q[2]))))
        r = min(120.0, cam.f * 1.8 / q[2])
        L.oval(q[0] - r, q[1] - r * 1.1, q[0] + r, q[1] + r * 0.9, fill=_blend(TREE, FOG, fk),
               outline=_blend(TREE_HI, FOG, fk))

    def _lamp(self, p, Q):
        L, cam = self.L, self.cam
        x, y, _z = p
        if Q["modern"]:                                      # the light it casts on the street
            self._poly3([(x + 3.6 * math.cos(a), y + 3.6 * math.sin(a), 0.03) for a in [i * math.pi / 4 for i in range(8)]],
                        "#2e2a25")
            self._line3((x, y, 0.0), (x, y, 5.0), "#555b66")
        q = cam.project(p)
        if q:
            r = max(1.5, min(5.0, cam.f * 0.22 / q[2]))
            if Q["bloom"]:
                L.oval(q[0] - r * 3, q[1] - r * 3, q[0] + r * 3, q[1] + r * 3, outline="#4a3d26", width=2)
            L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, fill="#ffcf7a")

    def _plinth(self, dist, now, Q, pik):
        """The middle of the city: a pedestal, and a beam of light up through
        the pickup points while any is out."""
        cam = self.cam
        fk = self._fogk(dist)
        px, py, _pz = cam.pos
        for (ax, ay), (bx, by), side, (nx, ny) in (((-1, 1), (-1, -1), "w", (-1, 0)), ((1, -1), (1, 1), "e", (1, 0)),
                                                   ((-1, -1), (1, -1), "s", (0, -1)), ((1, 1), (-1, 1), "n", (0, 1))):
            if nx * px + ny * py <= 2.4:
                continue
            col = _blend(_blend("#000000", "#8796a8", SHADE[side]), FOG, fk)
            self._poly3([(ax * 2.4, ay * 2.4, 0.3), (bx * 2.4, by * 2.4, 0.3), (bx * 1.8, by * 1.8, 1.6),
                         (ax * 1.8, ay * 1.8, 1.6)], col, "#263238")
        self._poly3([(-1.8, -1.8, 1.6), (1.8, -1.8, 1.6), (1.8, 1.8, 1.6), (-1.8, 1.8, 1.6)], "#38465a", "#7fdbff")
        if Q["extras"] and any(pik[:3]):
            pulse = 0.5 + 0.5 * math.sin(now * 2.5)
            col = _blend("#1e6b80", "#7fdbff", pulse * 0.5)
            self._line3((0.0, 0.0, 1.6), (0.0, 0.0, 27.0), col, 3 if Q["glow"] else 1)

    def _pickup(self, k, kind, pos, live, now, Q, dist, pik):
        L, cam = self.L, self.cam
        bob = 0.35 * math.sin(now * 2.2 + k)
        p = (pos[0], pos[1], pos[2] + bob)
        q = cam.project(p)
        if not q:
            return
        r = min(140.0, cam.f * 1.25 / q[2])
        if not live:                                         # an empty spot: a faint ring
            if r > 3:
                L.oval(q[0] - r, q[1] - r * 0.35, q[0] + r, q[1] + r * 0.35, outline="#2f4a5a", width=1)
            if kind == 1 and r > 8 and dist < 80:
                L.text(q[0], q[1], f"{max(0, pik[4]) / 10:.0f}s", "#5f7d8c", self._font(9))
            return
        if kind == 0:                                        # a heal: a green cross in a ring
            if Q["glow"]:
                for kk, c in ((1.7, "#123a24"), (1.35, "#1b5c34")):
                    L.oval(q[0] - r * kk, q[1] - r * kk, q[0] + r * kk, q[1] + r * kk, outline=c, width=max(1, int(r / 8)))
            L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, fill="#0f2a1a", outline=HEAL_COL, width=max(2, int(r / 9)))
            a, b = r * 0.55, r * 0.18
            L.rect(q[0] - a, q[1] - b, q[0] + a, q[1] + b, fill="#eafff1", outline="")
            L.rect(q[0] - b, q[1] - a, q[0] + b, q[1] + a, fill="#eafff1", outline="")
            if Q["modern"] and r > 6:
                for i in range(3):
                    ang = now * 2.0 + i * 2.094
                    dx, dy = math.cos(ang) * r * 1.25, math.sin(ang) * r * 0.45
                    L.oval(q[0] + dx - 2.5, q[1] + dy - 2.5, q[0] + dx + 2.5, q[1] + dy + 2.5, fill=HEAL_COL)
            return
        # the upgrade: a spinning gold diamond with a chevron
        if Q["glow"]:
            self._line3((pos[0], pos[1], 1.6), p, "#5c4a12", 4)
            for kk, c in ((1.9, "#3b300d"), (1.45, "#6b5514")):
                L.oval(q[0] - r * kk, q[1] - r * kk, q[0] + r * kk, q[1] + r * kk, outline=c, width=max(1, int(r / 8)))
        spin = now * 1.8
        R = 1.1
        top, bot = (p[0], p[1], p[2] + R * 1.3), (p[0], p[1], p[2] - R * 1.3)
        ring = [(p[0] + R * math.cos(spin + i * math.pi / 2), p[1] + R * math.sin(spin + i * math.pi / 2), p[2])
                for i in range(4)]
        faces = []
        for i in range(4):
            a, b = ring[i], ring[(i + 1) % 4]
            for apex, shade in ((top, 1.0), (bot, 0.6)):
                cen = ((a[0] + b[0] + apex[0]) / 3, (a[1] + b[1] + apex[1]) / 3, (a[2] + b[2] + apex[2]) / 3)
                nrm = s3.cross(s3.sub(b, a), s3.sub(apex, a))
                if apex is bot:
                    nrm = s3.mul(nrm, -1.0)
                if s3.dot(nrm, s3.sub(cam.pos, cen)) > 0:
                    lit = 0.45 + 0.55 * max(0.0, s3.dot(s3.norm(nrm), LIGHT))
                    faces.append((self._depth(cen), [a, b, apex], _blend("#000000", GOLD, lit * shade)))
        for _dd, pts, col in sorted(faces, key=lambda f: -f[0]):
            self._poly3(pts, col, "#fff3b0")
        if r > 7:
            L.text(q[0], q[1] - r * 1.9, "▲ GUN UP", GOLD, self._font(9, bold=True))

    def _quad(self, pos, yaw, roll, pitch, size, accent, thrust, Q, lvl=1, hp=100, now=0.0):
        """A quadcopter, as the range view draws it - more of one at each gun
        level.  Body x right, y forward, z up."""
        L, cam = self.L, self.cam
        depth = self._depth(pos)
        if depth < 0.4:
            return
        arm = 0.34 * size
        px_arm = cam.f * arm / depth
        if px_arm < 3.5 or self.q == 0:                     # far, or the lowest detail: a dot
            q = cam.project(pos)
            if q:
                r = max(4.0, min(14.0, px_arm * 1.4)) + (lvl - 1)
                L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, fill=accent, outline=GOLD if lvl > 1 else "#000000")
            return
        R = s3.attitude(roll, pitch, yaw)

        def W(v):
            return s3.add(pos, R(v))
        lw = max(2, min(8, int(cam.f * 0.03 * size / depth)))
        frame_col = "#1a1f26" if lvl == 1 else ("#3a3f48" if lvl == 2 else "#4a4030")
        for sx, sy in SPOTS:
            self._line3(pos, W((sx * arm, sy * arm, 0.0)), frame_col, lw + 1)
        if lvl >= 2:                                        # the gun barrels, and side pods
            blen = 0.42 if lvl == 2 else 0.62
            for sx in (-1, 1):
                self._line3(W((sx * 0.09 * size, 0.12 * size, -0.03 * size)),
                            W((sx * 0.09 * size, blen * size, -0.03 * size)), "#2a2f37", lw + (1 if lvl == 3 else 0))
                self._line3(W((sx * 0.17 * size, -0.12 * size, 0.0)), W((sx * 0.17 * size, 0.1 * size, 0.0)), accent,
                            lw + 1)
            if lvl == 3:
                for sx in (-1, 1):
                    self._dot3(W((sx * 0.09 * size, blen * size, -0.03 * size)), 0.05 * size,
                               _blend(GOLD, "#ffffff", 0.5 + 0.5 * math.sin(now * 8)), 1.5, 5.0)
        hx, hy, hz = 0.11 * size, 0.17 * size, 0.05 * size
        if lvl == 3:
            hz *= 1.5
        corners = [(sx * hx, sy * hy, sz * hz) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
        faces = (((0, 1, 3, 2), (-1, 0, 0)), ((4, 6, 7, 5), (1, 0, 0)), ((0, 4, 5, 1), (0, -1, 0)),
                 ((2, 3, 7, 6), (0, 1, 0)), ((0, 2, 6, 4), (0, 0, -1)), ((1, 5, 7, 3), (0, 0, 1)))
        light = s3.norm((-0.4, -0.5, 1.0))
        wc = [W(p) for p in corners]
        for idx, nrm in faces:
            wn = R(nrm)
            centre = s3.mul(s3.add(wc[idx[0]], wc[idx[2]]), 0.5)
            if s3.dot(wn, s3.sub(cam.pos, centre)) <= 0:
                continue
            pts = [cam.project(wc[k]) for k in idx]
            if not all(pts):
                continue
            base = accent if nrm in ((0, 1, 0), (0, 0, 1)) else ("#3a4250" if lvl < 3 else "#5a4a2a")
            shade = 0.35 + 0.65 * max(0.0, s3.dot(wn, light))
            L.poly([v for q in pts for v in q[:2]], _blend("#000000", base, shade), GOLD if lvl == 3 else "#11151a")
        if lvl == 3:                                        # an energy core on top
            pulse = 0.5 + 0.5 * math.sin(now * 6.0)
            self._dot3(W((0.0, 0.0, hz + 0.04 * size)), 0.07 * size, _blend(accent, "#ffffff", pulse), 2.0, 9.0)
        ux, uy = R((1, 0, 0)), R((0, 1, 0))
        hubs = sorted(((W((sx * arm, sy * arm, 0.05 * size)), sx) for sx, sy in SPOTS), key=lambda h: -self._depth(h[0]))
        npts = 12 if Q["props"] else 6
        for i, (hub, sx) in enumerate(hubs):
            ring = [cam.project(p) for p in s3.circle(hub, ux, uy, 0.17 * size, npts)]
            if all(ring):
                guard = GOLD if lvl == 3 else accent
                L.poly([v for q in ring for v in q[:2]], _blend("#151a20", accent, 0.15 + 0.5 * thrust), guard,
                       2 if lvl >= 2 else 1)
            if Q["props"]:
                a = self.spin * (1 if i % 2 else -1)
                d = s3.add(s3.mul(ux, math.cos(a) * 0.16 * size), s3.mul(uy, math.sin(a) * 0.16 * size))
                self._line3(s3.sub(hub, d), s3.add(hub, d), "#e8eef4", max(1, lw - 1))
            if Q["rotor"]:                                  # navigation lights: red port, green starboard
                self._dot3(s3.add(hub, (0.0, 0.0, 0.03)), 0.035 * size, "#ff3b30" if sx < 0 else "#39ff88", 1.2, 3.5)
        if Q["bloom"]:                                      # the motors' glow underneath
            self._dot3(W((0.0, 0.0, -hz - 0.05 * size)), 0.09 * size, _blend(accent, "#ffffff", 0.3), 2.0, 10.0)
        if Q["smoke"] and hp < 40:                          # badly hit: it smokes
            for k in range(3):
                age = (now * 1.3 + k / 3.0) % 1.0
                qs = cam.project((pos[0] - 0.3 * k, pos[1], pos[2] + 0.4 + age * 2.4))
                if qs:
                    rr = cam.f * (0.18 + age * 0.5) / qs[2]
                    L.oval(qs[0] - rr, qs[1] - rr, qs[0] + rr, qs[1] + rr, outline=_blend("#7a7a7a", FOG, age), width=2)

    def _dancer(self, d, pos, size, accent, Q, now):
        """T: the drone stands up on its rear arms and dances the lezginka -
        one arm out straight, one raised, quick steps and spins - then folds
        back into a drone."""
        L, cam = self.L, self.cam
        left = max(0.0, d["dance"] / 10.0)
        p = max(0.0, min(1.0, 1.0 - left / 2.6))            # 0 .. 1 through the dance
        k = min(1.0, p / 0.15, (1.0 - p) / 0.15)            # 0 = a drone, 1 = the dancer
        k = k * k * (3 - 2 * k)
        beat = p * 2.6 * 2.2                                 # steps a second
        side = 1 if int(beat) % 2 else -1                    # which arm is up
        spin = 0.0
        if 0.35 < p < 0.55:                                  # a fast spin in the middle
            spin = (p - 0.35) / 0.2 * 720.0
        yaw = d["hdg"] + k * (spin + 25 * math.sin(beat * math.pi))
        hop = k * 0.18 * abs(math.sin(beat * math.pi)) * size
        R = s3.attitude(0.0, 0.0, yaw)
        base = (pos[0], pos[1], pos[2] + hop)

        def W(v):
            return s3.add(base, R(s3.mul(v, size)))

        def lerp(a, b):
            return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k)
        a = 0.34
        kick = 0.22 * max(0.0, math.sin(beat * math.pi * 2))
        # one arm straight out to the side, the other raised high; they swap each step
        out_hand, up_hand = 0.62, (0.3, 0.12, 0.74)
        left_hand = (-up_hand[0], up_hand[1], up_hand[2]) if side > 0 else (-out_hand, 0.05, 0.36)
        right_hand = (out_hand, 0.05, 0.36) if side > 0 else up_hand
        # quad arm tips -> hands and feet; the centre -> shoulders and hips
        limbs = (((0, 0, 0), (-a, a, 0), (-0.16, 0, 0.28), left_hand),
                 ((0, 0, 0), (a, a, 0), (0.16, 0, 0.28), right_hand),
                 ((0, 0, 0), (-a, -a, 0), (-0.09, 0, -0.26), (-0.16, kick if side > 0 else 0.0, -0.72)),
                 ((0, 0, 0), (a, -a, 0), (0.09, 0, -0.26), (0.16, kick if side < 0 else 0.0, -0.72)))
        depth = self._depth(base)
        if depth < 0.5:
            return
        lw = max(2, min(9, int(cam.f * 0.04 * size / depth)))
        self._line3(W(lerp((0, 0, -0.05), (0, 0, -0.26))), W(lerp((0, 0, 0.05), (0, 0, 0.3))), accent, lw + 4)   # body
        if k > 0.3:                                          # a belt, a head and a papakha
            self._line3(W((-0.1, 0.0, -0.08)), W((0.1, 0.0, -0.08)), GOLD, max(1, lw - 1))
            self._dot3(W((0.0, 0.0, 0.45)), 0.11 * size * k, "#cfd8dc", 2.0, 30.0, "#11151a")
            hq = cam.project(W((0.0, 0.0, 0.58)))
            if hq:
                hw = max(2.0, cam.f * 0.1 * size * k / hq[2])
                L.rect(hq[0] - hw, hq[1] - hw * 0.8, hq[0] + hw, hq[1] + hw * 0.4, fill="#2b2522", outline="#11151a")
        for c0, tip0, c1, tip1 in limbs:
            root, tip = W(lerp(c0, c1)), W(lerp(tip0, tip1))
            self._line3(root, tip, "#2a2f37", lw)
            self._dot3(tip, 0.1 * size, accent, 2.0, 14.0, "#e8eef4")   # the rotors, now hands and boots
        if Q["notes"]:
            for i in range(3):
                age = (now * 0.8 + i / 3.0) % 1.0
                qn = cam.project((base[0] + 0.6 * math.sin(i * 2.3), base[1], base[2] + 0.7 * size + age * 2.0))
                if qn:
                    L.text(qn[0], qn[1], "♪♫"[i % 2], _blend(GOLD, FOG, age), self._font(12, bold=True))

    def _drone(self, d, me, Q, now):
        L, cam = self.L, self.cam
        pos = (d["x"], d["y"], d["z"])
        col = TEAM_COL[d["team"] % 3]
        mine = d["slot"] == self.me
        lvl = max(1, min(3, d.get("lvl", 1)))
        size = (1.15 + 0.12 * (lvl - 1)) * DRONE_K
        if d["flags"] & 8:
            self._dancer(d, pos, size, col, Q, now)
        else:
            pitch = -math.degrees(math.atan2(d["af"], G))
            roll = math.degrees(math.atan2(d["ar"], G))
            thrust = min(1.0, 0.5 + math.hypot(d["af"], d["ar"]) / 12.0)
            self._quad(pos, d["hdg"], roll, pitch, size, col, thrust, Q, lvl, d["hp"], now)
        q = cam.project(pos)
        if not q:
            return
        if d["flags"] & 4:                                   # the spawn shield
            r = min(300.0, cam.f * 1.1 * DRONE_K / q[2])
            L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, outline=SHIELD, width=2)
        if mine or q[2] > Q["labels"]:
            return
        if me is not None and d["team"] != self._my_team() and self._in_line(me, pos):   # in your line of fire
            s = max(12.0, min(120.0, cam.f * 0.8 * DRONE_K / q[2]))
            k = s * 0.45
            for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                cx, cy = q[0] + dx * s, q[1] + dy * s
                L.line((cx - dx * k, cy, cx, cy, cx, cy - dy * k), GOOD, 2)
        fl = self._font(9, bold=True)
        ty = q[1] - max(18.0, min(120.0, cam.f * 0.9 * DRONE_K / q[2]))
        L.text(q[0], ty - fl[1] * 1.6, self._name(d["slot"]) + ("  ★" * (lvl - 1)), col, fl)
        bw = max(30.0, min(90.0, cam.f * 1.6 / q[2]))
        L.rect(q[0] - bw / 2, ty - 4, q[0] + bw / 2, ty + 1, fill="#111111")
        L.rect(q[0] - bw / 2, ty - 4, q[0] - bw / 2 + bw * d["hp"] / 100.0, ty + 1, fill=col)

    def _aim(self, me):
        hd, pt = math.radians(me["hdg"]), math.radians(me.get("pitch", 0.0))
        return (math.sin(hd) * math.cos(pt), math.cos(hd) * math.cos(pt), math.sin(pt))

    def _in_line(self, me, p, r=HIT_R * 1.2):
        """Is p on my gun's line, within range?"""
        aim = self._aim(me)
        rel = (p[0] - me["x"], p[1] - me["y"], p[2] - me["z"])
        along = rel[0] * aim[0] + rel[1] * aim[1] + rel[2] * aim[2]
        if not 0.5 < along < BUL_RANGE:
            return False
        off = (rel[0] - aim[0] * along, rel[1] - aim[1] * along, rel[2] - aim[2] * along)
        return off[0] * off[0] + off[1] * off[1] + off[2] * off[2] < r * r

    def _boom_draw(self, b, now, Q):
        L, cam = self.L, self.cam
        age = now - b["t0"]
        life = 1.4 if b["big"] else 0.9
        if age < 0 or age > life:
            return
        k = age / life
        q = cam.project(b["pos"])
        if q:
            r = min(600.0, cam.f * (0.4 + (7.0 if b["big"] else 2.4) * k) / q[2])
            col = _blend("#ffffff", b["col"], min(1.0, k * 2.5))
            L.oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, outline=col, width=max(1, int(5 * (1 - k)) + 1))
            if k < 0.4:
                rf = r * 0.65
                if Q["bloom"]:
                    L.oval(q[0] - rf * 1.3, q[1] - rf * 1.3, q[0] + rf * 1.3, q[1] + rf * 1.3,
                           fill=_blend("#ff9e40", b["col"], k * 2.0), outline="")
                L.oval(q[0] - rf, q[1] - rf, q[0] + rf, q[1] + rf, fill=_blend("#fff8e1", b["col"], k * 2.4))
        if b["big"] and Q["modern"]:                        # a shock ring along the ground
            rr = 2.0 + 22.0 * k
            ring = [(b["pos"][0] + rr * math.cos(a), b["pos"][1] + rr * math.sin(a), 0.1)
                    for a in [i * math.pi / 10 for i in range(21)]]
            for run in cam.polyline(ring):
                L.line(run, _blend(b["col"], FOG, k), 2)
        for v in b["parts"]:
            p = (b["pos"][0] + v[0] * age, b["pos"][1] + v[1] * age, max(0.02, b["pos"][2] + v[2] * age - 4.9 * age * age))
            qp = cam.project(p)
            if qp:
                s = max(1.5, min(12.0, cam.f * 0.09 / qp[2]))
                L.rect(qp[0] - s, qp[1] - s, qp[0] + s, qp[1] + s, fill=b["col"])

    def _spark_draw(self, sp, now):
        age = now - sp["t0"]
        if age > 0.45:
            return
        col = _blend("#ffffff", sp["col"], age / 0.45)
        for v in sp["parts"]:
            q = self.cam.project(s3.add(sp["pos"], s3.mul(v, age)))
            if q:
                s = max(1.2, min(8.0, self.cam.f * 0.05 / q[2]))
                self.L.rect(q[0] - s, q[1] - s, q[0] + s, q[1] + s, fill=col)

    def _bullet(self, team, p, dv, lvl, Q):
        cam = self.cam
        tail = s3.sub(p, s3.mul(dv, Q["trail"] * (1.0 + 0.3 * (lvl - 1))))
        wdt = max(2, min(9, int(cam.f * 0.05 * (1 + 0.4 * (lvl - 1)) / max(0.5, self._depth(p)))))
        col = TEAM_COL[team % 3]
        if Q["glow"]:
            self._line3(tail, p, _blend(col, "#000000", 0.2), wdt + 2 + 2 * lvl)
        if lvl >= 2:
            self._line3(tail, p, "#ff9e40" if lvl == 2 else _blend(col, "#ffffff", 0.3), wdt + 1)
        self._line3(tail, p, _blend(col, "#ffffff", 0.6 if lvl < 3 else 0.9), max(1, wdt - (1 if lvl >= 2 else 0)))

    # ---- the picture ------------------------------------------------------------
    def _camera(self, st, w, h, x0, y0, dt, now):
        _a, tw, drones, _bl, _pk = st
        cam = self.cam
        me = drones.get(self.me)
        mine = self._my_team()
        out = mine is not None and tw.get(mine, (1, 1, 0))[0] and tw.get(mine, (1, 1, 0))[1] <= 0
        if me is not None and me["alive"] and not out:
            hd = me["hdg"]
            if self.cam_pos is None:
                self.cam_hdg = hd
            self.cam_hdg = (self.cam_hdg + _wrap180(hd - self.cam_hdg) * (1.0 - math.exp(-dt * 5.0))) % 360.0
            ch = math.radians(self.cam_hdg)
            aim = me.get("pitch", 0.0)
            # (10 m behind, 3.8 up: the drone is drawn twice the size it was - 7.5 and 3.0 before)
            target = (me["x"] - 10.0 * math.sin(ch), me["y"] - 10.0 * math.cos(ch), me["z"] + 3.8 - aim * 0.04)
            pitch = max(-14.0, min(32.0, 13.0 - aim * 0.6))      # the camera looks where the gun points
        elif me is not None and not me["alive"] and not out and self.cam_pos is not None:
            target, pitch = self.cam_pos, cam.pitch_deg          # shot down: hold the view a moment
        else:                                                    # watching: circle the city
            ang = now * 0.05
            R = 160.0
            target = (R * math.sin(ang), R * math.cos(ang), 85.0)
            self.cam_hdg = (math.degrees(math.atan2(-target[0], -target[1]))) % 360.0
            pitch = math.degrees(math.atan2(target[2] - 14.0, R))
        if self.cam_pos is None:
            self.cam_pos = target
        self.cam_pos = s3.add(self.cam_pos, s3.mul(s3.sub(target, self.cam_pos), 1.0 - math.exp(-dt * 7.0)))
        cam.pitch_deg += (pitch - cam.pitch_deg) * (1.0 - math.exp(-dt * 6.0))
        cam.pos, cam.heading_deg = self.cam_pos, self.cam_hdg
        cam.fit(w, h, x0, y0)
        # Clip the picture just past its border, not 40 px: Tk repaints the one
        # rectangle round everything that changed, and a picture reaching into the
        # panels made it repaint every card, the map and the feed every frame.
        cam.kx, cam.ky = (w / 2.0 + 6.0) / cam.f, (h / 2.0 + 6.0) / cam.f

    def _scene(self, x0, y0, w, h, st, now, dt):
        L, cam = self.L, self.cam
        Q = QUALITY[self.q]
        a, tw, drones, bl, pik = st
        self.fog_far = Q["far"]
        self.spin += dt * 40.0
        self._camera(st, w, h, x0, y0, dt, now)
        if self.geo_dirty:
            self._geometry()
        self._sky_and_ground(x0, y0, w, h, Q, drones, tw, now)

        me = drones.get(self.me)
        if me is not None and not me["alive"]:
            me = None
        cp = cam.pos
        cx, cy, cz = cp
        far = Q["far"]
        items = []
        for b in self.blds:
            x0b, y0b, x1b, y1b, hb = b["box"]
            nx = x0b if cx < x0b else x1b if cx > x1b else cx
            ny = y0b if cy < y0b else y1b if cy > y1b else cy
            nz = 0.0 if cz < 0.0 else hb if cz > hb else cz
            d = math.sqrt((nx - cx) ** 2 + (ny - cy) ** 2 + (nz - cz) ** 2)
            if d < far and self._visible(b["c"], b["r"] + (6.0 if b["board"] else 0.0)):
                items.append((d, 0, 0, b))
        for t, kind, box in self.subst:
            c3 = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 1.5)
            d = math.dist(c3, cp)
            if d < far and self._visible(c3, 4.0):
                items.append((d, 0, 1, (t, kind, box)))
        for t, tp in self.tpos.items():
            n = (tp["x"], tp["y"], min(max(cz, 0.0), tp["top"]))
            if self._visible((tp["x"], tp["y"], tp["top"] / 2), tp["top"] / 2 + 14.0):
                items.append((math.dist(n, cp), 1, 2, t))
        if Q["extras"]:
            for _t, lines, end, across in self.cables:
                mid = lines[0][3]
                if self._visible(mid, 22.0):
                    items.append((math.dist(mid, cp) + 3.0, 1, 3, (lines, end, across)))
        if self._visible((0.0, 0.0, 12.0), 16.0):
            items.append((math.dist((0.0, 0.0, 1.0), cp), 1, 4, None))
        for k, (kind, pos) in self.picks.items():
            if self._visible(pos, 3.0):
                items.append((math.dist(pos, cp) - 0.5, 2, 12, (k, kind, pos)))
        for d in drones.values():
            if d["alive"] and self._visible((d["x"], d["y"], d["z"]), 2.0 * DRONE_K):
                items.append((math.dist((d["x"], d["y"], d["z"]), cp), 2, 5, d))
        for team, p, dv, lvl in bl:
            items.append((math.dist(p, cp), 3, 6, (team, p, dv, lvl)))
        if Q["lamps"]:
            for lx, ly in self.lamps:
                dd = math.dist((lx, ly, 5.0), cp)
                if dd < 140 and self._visible((lx, ly, 2.5), 5.0):
                    items.append((dd, 1, 7, (lx, ly, 5.0)))
        for car in self.cars[:Q["cars"]]:
            axis, s, dr, sp, ph, _c = car
            along = ((ph + sp * now) % 260.0 - 130.0) * dr
            p = (along, s, 0.8) if axis == 0 else (s, along, 0.8)
            dd = math.dist(p, cp)
            if dd < 150 and self._visible(p, 4.0):
                items.append((dd, 1, 8, car))
        if Q["trees"]:
            for tx, ty in self.trees:
                dd = math.dist((tx, ty, 3.0), cp)
                if dd < 150 and self._visible((tx, ty, 2.5), 3.0):
                    items.append((dd, 1, 9, (tx, ty)))
        for b in self.booms:
            items.append((math.dist(b["pos"], cp) - 1.0, 4, 10, b))
        for sp in self.sparks:
            items.append((math.dist(sp["pos"], cp) - 0.5, 4, 11, sp))
        items.sort(key=lambda it: (-it[0], it[1]))
        for dist, _o, kind, data in items:
            if kind == 0:
                self._building(data, dist, Q, now)
            elif kind == 1:
                self._substation(data[0], data[1], data[2], dist, Q)
            elif kind == 2:
                self._tower(data, tw, dist, now, Q)
            elif kind == 3:
                self._cables(data[0], data[1], data[2], dist)
            elif kind == 4:
                self._plinth(dist, now, Q, pik)
            elif kind == 5:
                self._drone(data, me, Q, now)
            elif kind == 6:
                self._bullet(data[0], data[1], data[2], data[3], Q)
            elif kind == 7:
                self._lamp(data, Q)
            elif kind == 8:
                self._car(data, now, dist, Q)
            elif kind == 9:
                self._tree(data[0], data[1], dist)
            elif kind == 10:
                self._boom_draw(data, now, Q)
            elif kind == 11:
                self._spark_draw(data, now)
            else:
                k, pkind, pos = data
                self._pickup(k, pkind, pos, bool(pik[k]) if k < 3 else False, now, Q, dist, pik)
        self.booms = [b for b in self.booms if now - b["t0"] < 1.5]
        self.sparks = [s for s in self.sparks if now - s["t0"] < 0.5]
        self.marks = [m for m in self.marks if now - m["t0"] < 1.3]
        if me is not None:
            self._crosshair(me, drones, tw)
        self._hud(x0, y0, w, h, a, tw, drones.get(self.me), now, pik)

    def _crosshair(self, me, drones, tw):
        L, cam = self.L, self.cam
        aim = self._aim(me)
        pos = (me["x"], me["y"], me["z"])
        self._line3(s3.add(pos, s3.mul(aim, 0.7)), s3.add(pos, s3.mul(aim, BUL_RANGE)), "#8899aa", 1, (2, 6))
        lock = None
        for d in drones.values():
            if not d["alive"] or d["team"] == me["team"]:
                continue
            p = (d["x"], d["y"], d["z"])
            if self._in_line(me, p):
                along = (p[0] - pos[0]) * aim[0] + (p[1] - pos[1]) * aim[1] + (p[2] - pos[2]) * aim[2]
                if lock is None or along < lock[0]:
                    lock = (along, self._name(d["slot"]), TEAM_COL[d["team"] % 3])
        for t, tp in self.tpos.items():                     # walk the line: does it reach a core?
            active, hp, _p = tw.get(t, (1, 100, 0))
            if t == me["team"] or not active or hp <= 0:
                continue
            if math.hypot(tp["x"] - pos[0], tp["y"] - pos[1]) > BUL_RANGE + tp["hit"]:
                continue
            s = 0.5
            while s < BUL_RANGE:
                x, y, z = pos[0] + aim[0] * s, pos[1] + aim[1] * s, pos[2] + aim[2] * s
                if z < 0:
                    break
                r = math.hypot(x - tp["x"], y - tp["y"])
                if tp["z0"] <= z <= tp["z1"] and r < tp["hit"]:
                    if lock is None or s < lock[0]:
                        lock = (s, f"{TEAMS[t]} CORE  -{TOWER_DMG.get(me.get('lvl', 1), 10)}", TEAM_COL[t])
                    break
                if r < tp["body"] and z <= tp["top"]:
                    break                                   # the steel first
                s += 0.5
        qa = cam.project(s3.add(pos, s3.mul(aim, min(BUL_RANGE, lock[0] if lock else 20.0))))
        if not qa:
            return
        col = ALARM if lock else "#ffffff"
        r = 17 if lock else 13
        L.oval(qa[0] - r, qa[1] - r, qa[0] + r, qa[1] + r, outline=col, width=2)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            L.line((qa[0] + dx * (r - 6), qa[1] + dy * (r - 6), qa[0] + dx * (r + 8), qa[1] + dy * (r + 8)), col, 2)
        cool = me.get("cool", 0)
        if cool > 0 or me["flags"] & 2:                     # the fire cooldown: a ring filling back up
            k = 0.0 if me["flags"] & 2 else 1.0 - min(1.0, cool / COOL_CS)
            L.arc(qa[0] - r - 6, qa[1] - r - 6, qa[0] + r + 6, qa[1] + r + 6, 90, -359.0 * max(0.01, k),
                  "#ffb454" if not me["flags"] & 2 else ALARM, 3)
        if time.monotonic() < self.hitmark_until:           # your shot landed
            for dx, dy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
                L.line((qa[0] + dx * 5, qa[1] + dy * 5, qa[0] + dx * 12, qa[1] + dy * 12), "#ffffff", 3)
        if lock:
            L.text(qa[0] + r + 12, qa[1] - r, f"LOCK  {lock[1]}", lock[2], self._font(11, bold=True), anchor="w")

    def _hud(self, x0, y0, w, h, a, tw, me, now, pik):
        L = self.L
        fbig = self._font(24, bold=True)
        fmid = self._font(14, bold=True)
        fsm = self._font(10)
        fsb = self._font(10, bold=True)
        phase = a["phase"] if 0 <= a["phase"] < 4 else 0
        play = a["play"] / 10.0
        clock = f"{int(play // 60):02d}:{int(play % 60):02d}"
        L.text(x0 + w / 2, y0 + 10, clock if phase >= PLAY else PHASE[phase], "#ffffff", fbig, anchor="n")
        if a.get("test") and phase in (COUNT, PLAY):
            L.text(x0 + w / 2, y0 + 12 + fbig[1] * 1.5, "TEST MATCH - every tower a target", "#7fdbff", fsb, anchor="n")
        if me is not None:                                   # your drone: HP, gun, ammo, altitude, aim
            t = me["team"] % 3
            col = TEAM_COL[t]
            bx, by, bw, bh = x0 + 14, y0 + 14, min(270.0, w * 0.27), fmid[1] * 1.4
            self._emblem(L, t, bx + fmid[1] * 0.75, by + fmid[1] * 0.7, fmid[1] * 0.75)
            L.text(bx + fmid[1] * 1.9, by, f"{self.my_name}  -  {TEAMS[t]}", col, fmid, anchor="nw")
            by += fmid[1] * 2.0
            L.rect(bx, by, bx + bw, by + bh, fill="#14161b", outline="#000000")
            hpk = max(0, me["hp"]) / 100.0
            L.rect(bx, by, bx + bw * hpk, by + bh, fill=GOOD if hpk > 0.5 else "#ffb454" if hpk > 0.25 else ALARM)
            L.text(bx + 8, by + bh / 2, f"DRONE {me['hp']} HP", "#000000" if hpk > 0.3 else "#ffffff", fsb, anchor="w")
            by += bh + 8
            lvl = max(1, min(3, me.get("lvl", 1)))
            gw = bw / 3.0
            for i in range(3):                               # the gun level: three bars
                on = i < lvl
                L.rect(bx + i * gw + 1, by, bx + (i + 1) * gw - 2, by + fsb[1] * 1.6,
                       fill=GOLD if on else "#1d2026", outline="#000000")
            flash = now < self.up_until and int(now * 10) % 2
            L.text(bx + 6, by + fsb[1] * 0.8, f"GUN LV {lvl}  -  {TOWER_DMG[lvl]} HP a station hit",
                   "#ffffff" if flash else ("#000000" if lvl >= 2 else "#cfd8dc"), fsb, anchor="w")
            by += fsb[1] * 2.2
            ammo = "RELOADING" if me["flags"] & 2 else f"AMMO {me['ammo']} / {MAG}"
            L.text(bx, by, ammo, ALARM if me["flags"] & 2 else "#ffffff", fmid, anchor="nw")
            by += fmid[1] * 1.8
            band = me["band"]
            aimd = me.get("pitch", 0.0)
            L.text(bx, by, f"ALT {band + 1}: {BANDS[band]} m   ·   GUN {aimd:+.0f}°", "#cfd8dc", fsm, anchor="nw")
            by += fsm[1] * 1.8
            if me["flags"] & 8:
                L.text(bx, by, "♪ LEZGINKA! ♪", GOLD, fsb, anchor="nw")
        if phase == PLAY and any(pik[:3]):                   # what is out over the centre
            bits = []
            if pik[0] or pik[2]:
                where = " and ".join(m for m, on in (("12 m", pik[0]), ("24 m", pik[2])) if on)
                bits.append((f"✚ HEAL at {where}", HEAL_COL))
            if pik[1]:
                bits.append(("▲ GUN UPGRADE at 18 m", GOLD))
            yy = y0 + h - fsb[1] * 1.6
            xx = x0 + 14
            for text, c in bits:
                L.text(xx, yy, text, c, fsb, anchor="w")
                xx += self._tw(fsb, text) + 24
            L.text(xx, yy, "over the centre", DIM, fsm, anchor="w")
        msg = None
        mine = self._my_team()
        my_tw = tw.get(mine) if mine is not None else None
        if phase == COUNT:
            n = max(1, math.ceil(a["count"] / 10.0))
            L.text(x0 + w / 2, y0 + h * 0.42, str(n), "#ffffff", self._font(72, bold=True))
            msg = ("get ready - shoot the other stations' cores (26-34 m up), and keep them off yours", "#37474f")
        elif phase in (OVER, LOBBY):
            pass
        elif my_tw is not None and my_tw[0] and my_tw[1] <= 0:
            msg = ("YOUR STATION HAS FALLEN - you have lost.  Watching the rest of the match.", "#6d1b1b")
        elif me is not None and not me["alive"] and phase == PLAY:
            msg = (f"SHOT DOWN - back at {TEAMS[me['team'] % 3]} in {max(0.0, me['resp'] / 10.0):.1f} s", "#7a1f1f")
        elif self.banner and now < self.banner[2]:
            msg = (self.banner[0], self.banner[1])
        elif self.me == NOBODY and phase == PLAY:
            msg = ("you are watching this match - you can join the next one", "#37474f")
        if now - self.proto_bad < 2.0:
            msg = ("This server runs an OLDER version of the game, so your drone cannot be shown.  "
                   "Close every server.py window and start server.py again.", "#8d3b00")
        if msg:
            fm = self._font(15, bold=True)
            my = y0 + h * 0.74
            L.rect(x0 + w * 0.1, my - fm[1] * 1.6, x0 + w * 0.9, my + fm[1] * 1.6, fill=msg[1])
            L.text(x0 + w / 2, my, msg[0], "#ffffff", fm, width=w * 0.78, justify="center")
        if now < self.hurt_until:
            k = (self.hurt_until - now) / 0.35
            for i in range(3):
                L.rect(x0 + i * 6, y0 + i * 6, x0 + w - i * 6, y0 + h - i * 6, outline=ALARM, width=max(1, int(7 * k)))
        if now < self.alarm_until and int(now * 6) % 2:
            L.text(x0 + w / 2, y0 + fbig[1] * 2.4, "⚠ YOUR STATION IS UNDER ATTACK", ALARM,
                   self._font(13, bold=True), anchor="n")

    # ---- the lobby and the table ---------------------------------------------------
    def _roster(self, t):
        """(player (name, online) or None, bots) for station t."""
        now = time.monotonic()
        human, bots = None, 0
        for _slot, (team, bot, online, name, seen) in self.players.items():
            if team != t or now - seen > 6.0:          # the board repeats the roster every 2 s
                continue
            if bot:
                bots += 1
            else:
                human = (name, online)
        return human, bots

    def _bot_pips(self, L, x, y, n, size, col):
        """n of BOTS_PER_TEAM small marks: a station's helper bots at a glance."""
        for k in range(BOTS_PER_TEAM):
            cx = x + (k - (BOTS_PER_TEAM - 1) / 2) * size * 2.6
            L.oval(cx - size, y - size, cx + size, y + size, fill=col if k < n else "",
                   outline=col if k < n else "#55606e", width=2)

    def _lobby_panel(self, x0, y0, w, h):
        L = self.L
        pw, ph = w * 0.86, h * 0.66
        px, py = x0 + (w - pw) / 2, y0 + h * 0.11
        L.rect(px, py, px + pw, py + ph, fill="#0d111a", outline="#3fa7d6", width=2)
        ft, fm, fs = self._font(20, bold=True), self._font(13, bold=True), self._font(11)
        y = py + ft[1] * 1.2
        L.text(px + pw / 2, y, "LOBBY - POWER STATION WARS", "#ffffff", ft)
        y += ft[1] * 1.8
        who = "you are the ADMINISTRATOR" if self.admin else f"administrator: {self.lobby[0]}"
        L.text(px + pw / 2, y, who, "#ffd54f" if self.admin else DIM, fm)
        y += fm[1] * 2.0
        cw = (pw - 40) / 3.0
        ch = ph * 0.46
        for t in range(3):
            cx = px + 20 + t * cw
            human, bots = self._roster(t)
            mine = t == self._my_team()
            L.rect(cx + 6, y, cx + cw - 6, y + ch, fill=TEAM_DEEP[t], outline="#ffffff" if mine else TEAM_COL[t],
                   width=3 if mine else 2)
            r = min(cw * 0.13, ch * 0.15)
            yy = y + r + 10
            self._emblem(L, t, cx + cw / 2 - r * 1.6, yy, r, word=True)
            yy += r + fm[1] * 1.3
            L.text(cx + cw / 2, yy, TEAMS[t], TEAM_COL[t], self._font(16, bold=True))
            yy += fm[1] * 2.0
            if human:
                name, c = human[0] + ("" if human[1] else " (offline)"), "#ffffff"
            else:
                name, c = "- no player -", DIM
            L.text(cx + cw / 2, yy, name, c, fm)
            yy += fm[1] * 1.9
            if bots:                                       # the board has none (3 players)
                self._bot_pips(L, cx + cw / 2, yy, bots, fs[1] * 0.5, TEAM_COL[t])
                yy += fs[1] * 1.5
                L.text(cx + cw / 2, yy, f"{bots} bot" + ("s" if bots != 1 else ""), FG, fs)
            if mine:
                L.text(cx + cw / 2, y + ch - fs[1] * 1.2, "◀ YOU ▶", "#ffffff", fm)
        y += ch + fs[1] * 1.6
        if self.admin:
            lines = ("type in the console:  start  ·  test  ·  reset   (the PC server also takes  bots <station> 0-2)",
                     "two stations need a player  ·  or type  test  to play alone"
                     if not self.lobby[1] else
                     "ready - type  start  to begin (3 s countdown), or  test  for a test match")
        else:
            lines = ("waiting for the host to start the match",
                     "type  team <station>  to change station  ·  name <you>  ·  help")
        for ln in lines:
            L.text(px + pw / 2, y, ln, FG, fs)
            y += fs[1] * 1.8
        L.text(px + pw / 2, py + ph - fs[1] * 1.2,
               "warm up meanwhile: W A S D fly, arrows aim, T dances - the guns go live at GO", DIM, fs)

    def _results_panel(self, x0, y0, w, h, a):
        L = self.L
        rows = sorted(self.results.values(), key=lambda r: (r["place"] == 0, r["place"], r["team"]))
        pw = w * 0.88
        ft, fh, fr = self._font(22, bold=True), self._font(10, bold=True), self._font(13, bold=True)
        rh = fr[1] * 2.6
        ph = ft[1] * 5.5 + rh * (len(rows) + 1) + fr[1] * 3
        px, py = x0 + (w - pw) / 2, y0 + max(10.0, (h - ph) / 2 - h * 0.05)
        L.rect(px, py, px + pw, py + ph, fill="#0b0e15", outline="#ffd54f", width=3)
        win = a["winner"]
        y = py + ft[1] * 1.3
        if win < 3:
            self._emblem(L, win, px + pw * 0.07, y, ft[1] * 1.0)
            self._emblem(L, win, px + pw * 0.93, y, ft[1] * 1.0)
        L.text(px + pw / 2, y, f"GAME OVER  -  {TEAMS[win]} WINS" if win < 3 else "GAME OVER",
               TEAM_COL[win] if win < 3 else "#ffffff", ft)
        y += ft[1] * 1.6
        mine = self._my_team()
        if mine is not None:
            L.text(px + pw / 2, y, "you WON!" if mine == win else "you lost", GOOD if mine == win else "#ff8a80", fr)
        y += ft[1] * 1.6
        cols = (("PLACE", 0.03), ("STATION", 0.13), ("DEFENDER", 0.33), ("BOTS", 0.52), ("STATION HP", 0.61),
                ("KILLS", 0.76), ("STATION DMG", 0.86))
        for label, fx in cols:
            L.text(px + pw * fx, y, label, DIM, fh, anchor="w")
        y += fh[1] * 1.6
        L.line((px + pw * 0.02, y, px + pw * 0.98, y), GRID, 2)
        for r in rows:
            t = r["team"]
            y0r = y + 4
            if r["place"] == 1:
                L.rect(px + pw * 0.015, y0r, px + pw * 0.985, y0r + rh - 6, fill=TEAM_DEEP[t], outline=TEAM_COL[t],
                       width=2)
            yc = y0r + (rh - 6) / 2
            place = {1: "★ 1st", 2: "2nd", 3: "3rd"}.get(r["place"], "-")
            cells = (place, TEAMS[t], r["human"], str(r["bots"]),
                     str(r["hp"]) if r["active"] else "not in play", str(r["kills"]), str(r["tdmg"]))
            for (label, fx), text in zip(cols, cells):
                colr = TEAM_COL[t] if label in ("STATION", "PLACE") else "#ffffff"
                if not r["active"]:
                    colr = DIM
                if label == "STATION":
                    self._emblem(L, t, px + pw * fx + fr[1] * 0.8, yc, fr[1] * 0.75)
                    L.text(px + pw * fx + fr[1] * 2.0, yc, text, colr, fr, anchor="w")
                else:
                    L.text(px + pw * fx, yc, text, colr, fr, anchor="w")
            y += rh
        L.text(px + pw / 2, py + ph - fr[1] * 1.3, "the administrator types  start  for a rematch, or  reset  for the lobby",
               FG, self._font(11))

    # ---- the frame around the picture ----------------------------------------------
    def _layout(self):
        w, h = self.w, self.h
        fb, fk = self._font(15, bold=True), self._font(10)
        top = fb[1] * 2.6 + 6
        bottom = h - fk[1] * 2.6 - 6
        sw = int(w * 0.7)
        x0 = sw + 12
        rw = max(170, w - x0 - 10)
        card_h = self._font(12, bold=True)[1] * 5.6
        map_y = top + 3 * (card_h + 6) + 4
        mh = max(60.0, min(rw, (bottom - map_y) * 0.58))
        return dict(top=top, bottom=bottom, sw=sw, x0=x0, rw=rw, card_h=card_h, map_y=map_y, mh=mh,
                    feed_y=map_y + mh + 10, fb=fb, fk=fk)

    def _static(self, lay):
        """The "m" layer: masks round the picture, the key list, the map's city."""
        L = self.Lm
        w, h = self.w, self.h
        top, bottom, sw = lay["top"], lay["bottom"], lay["sw"]
        for box in ((0, 0, w, top), (0, bottom, w, h), (0, 0, 10, h), (sw, 0, w, h)):
            L.rect(*box, fill=BG)
        L.rect(10, top, sw, bottom, outline=DIM, width=2)
        fk = lay["fk"]
        kx, ky = 10, h - fk[1] * 2.6 + 4
        for key, what in self.KEYS:
            kw = self._tw(fk, key) + fk[1] * 1.2
            L.rect(kx, ky, kx + kw, ky + fk[1] * 1.9, fill=GRID, outline=DIM)
            L.text(kx + kw / 2, ky + fk[1] * 0.95, key, FG, fk)
            L.text(kx + kw + 6, ky + fk[1] * 0.95, what, DIM, fk, anchor="w")
            kx += kw + 18 + self._tw(fk, what)
        x, y, mw, mh = lay["x0"], lay["map_y"], lay["rw"], lay["mh"]
        L.rect(x, y, x + mw, y + mh, fill="#0b0f16", outline=DIM)
        k = min(mw - 10, mh - 10) / (2 * LIM + 4)
        ox, oy = x + mw / 2, y + mh / 2
        for b in self.city.values():
            L.rect(ox + b[0] * k, oy - b[3] * k, ox + b[2] * k, oy - b[1] * k, fill="#2c3444")
        L.rect(ox - LIM * k, oy - LIM * k, ox + LIM * k, oy + LIM * k, outline="#1f5f7a")
        self.map_k = (ox, oy, k)

    def _chip(self, L, x, y, text, bg, font, fg="#ffffff", action=None, outline=""):
        w = self._tw(font, text) + font[1] * 1.6
        h = font[1] * 2.1
        L.rect(x, y, x + w, y + h, fill=bg, outline=outline)
        L.text(x + w / 2, y + h / 2, text, fg, font)
        if action is not None:
            self.buttons.append((x, y, x + w, y + h, action))
        return x + w + font[1] * 0.5

    def _settings_bar(self, L, fb):
        """GRAPHICS auto / low / medium / high, right-aligned on the top bar (no frame cap to pick)."""
        f = self._font(10, bold=True)
        fs = self._font(10)
        y = 8 + (fb[1] * 2.1 - f[1] * 2.1) / 2
        auto = f"AUTO: {QUALITY[self.q]['name'].upper()}" if self.auto else "AUTO"
        chips = [("GRAPHICS", None, None), (auto, "auto", "q")] + \
                [(n.upper(), q, "q") for q, n in ((1, "low"), (2, "medium"), (3, "high"))]
        rate = "   000 fps now"                         # (drawn by _panel_fast; room kept for it)
        width = sum(self._tw(f, c[0]) + (f[1] * 2.1 if c[1] is not None else f[1] * 0.5) for c in chips) + self._tw(fs, rate)
        x = self.w - 10 - width
        for text, val, kind in chips:
            if val is None:
                L.text(x, y + f[1] * 1.05, text, DIM, f, anchor="w")
                x += self._tw(f, text) + f[1] * 0.5
                continue
            on = self.auto if val == "auto" else not self.auto and self.q == val
            act = lambda v=val: self._set_quality(v)  # noqa: E731
            x = self._chip(L, x, y, text, "#3fa7d6" if on else "#263238", f, "#000000" if on else FG, act,
                           "" if on else "#3c4a54")

    def _cards_key(self, st, now):
        """Everything the slow panel shows: it is redrawn only when this changes."""
        a, tw, _d, _b, _p = st
        stale = self.last is None or now - self.last.arrived > 1.5
        last = self.feed[-1][0] if self.feed else 0
        return (a["phase"], self.me, self.admin, self.my_name, self.q, self.auto, stale, tuple(sorted(tw.items())),
                tuple(self._roster(t) for t in range(3)), len(self.feed), last, self.w, self.h)

    def _panel_slow(self, st, lay, now):
        """The "c" layer, redrawn only when it changes: the bar along the top,
        the station cards, the feed.  Text is what Tk paints slowest."""
        L = self.L
        a, tw, drones, bl, pik = st
        fb = lay["fb"]
        self.buttons = []
        x = 10
        phase = a["phase"] if 0 <= a["phase"] < 4 else 0
        x = self._chip(L, x, 8, PHASE[phase], ("#455a64", "#ef6c00", "#2e7d32", "#6d4c41")[phase], fb)
        mine = self._my_team()
        if mine is not None:
            x = self._chip(L, x, 8, f"{self.my_name} - {TEAMS[mine]}", TEAM_DEEP[mine], fb, TEAM_COL[mine])
        else:
            x = self._chip(L, x, 8, f"{self.my_name or '?'} - watching", "#37474f", fb)
        if self.admin:
            self._chip(L, x, 8, "ADMIN", "#8d6e00", fb)
        self._settings_bar(L, fb)
        stale = self.last is None or now - self.last.arrived > 1.5
        if stale:
            L.text(self.w / 2, lay["top"] - 4, "no data from the server - typed quiet, or the link is down?", ALARM,
                   self._font(11), anchor="s")
        # station cards
        fm, fs = self._font(12, bold=True), self._font(9)
        x0, rw, ch = lay["x0"], lay["rw"], lay["card_h"]
        for t in range(3):
            active, hp, place = tw.get(t, (1, 100, 0))
            human, bots = self._roster(t)
            yy = lay["top"] + t * (ch + 6)
            me = t == mine
            L.rect(x0, yy, x0 + rw, yy + ch, fill="#141922", outline="#ffffff" if me else TEAM_COL[t], width=2 if me else 1)
            er = fm[1] * 0.85
            self._emblem(L, t, x0 + 8 + er, yy + 6 + er, er)
            L.text(x0 + 16 + 2 * er, yy + 6, TEAMS[t] + ("  (you)" if me else ""), TEAM_COL[t], fm, anchor="nw")
            sfx = {1: "st", 2: "nd", 3: "rd"}.get(place, "th")
            state = "OFFLINE" if not active else (f"FALLEN - {place}{sfx}" if hp <= 0 else f"{hp} HP")
            L.text(x0 + rw - 8, yy + 6, state, ALARM if active and hp <= 0 else FG, fm, anchor="ne")
            by = yy + fm[1] * 2.3
            L.rect(x0 + 8, by, x0 + rw - 8, by + fs[1] * 1.0, fill="#0a0c10")
            if active:
                L.rect(x0 + 8, by, x0 + 8 + (rw - 16) * max(0, hp) / 100.0, by + fs[1] * 1.0, fill=TEAM_COL[t])
            who = (human[0] + ("" if human[1] else " (offline)")) if human else "no player"
            L.text(x0 + 8, by + fs[1] * 1.6, who, FG if human else DIM, fs, anchor="nw")
            if bots:                                   # (the board has none: no empty marks for them)
                self._bot_pips(L, x0 + rw - 8 - fs[1] * 2.0, by + fs[1] * 2.3, bots, fs[1] * 0.38, TEAM_COL[t])
        x0 = lay["x0"]
        y, bottom = lay["feed_y"], lay["bottom"]
        if bottom - y > 40:
            f = self._font(10)
            L.text(x0, y, "what happened", FG, self._font(10, bold=True), anchor="nw")
            y += f[1] * 2
            for _t, parts in list(self.feed)[-max(1, int((bottom - y) // (f[1] * 1.8))):]:
                xx = x0
                for text, col in parts:
                    L.text(xx, y, text, col, f, anchor="nw")
                    xx += self._tw(f, text)
                y += f[1] * 1.8


    def _panel_fast(self, st, lay, now):
        """The "p" layer, 5 times a second: the map's moving parts and the frame rate."""
        L = self.L
        a, tw, drones, bl, pik = st
        f = self._font(10)
        L.text(self.w - 10, 8 + lay["fb"][1] * 1.05, f"{self._measured_fps():3.0f} fps now", DIM, f, anchor="e")
        ox, oy, k = self.map_k
        for t, tp in self.tpos.items():
            active, hp, _pl = tw.get(t, (1, 100, 0))
            cx, cy = ox + tp["x"] * k, oy - tp["y"] * k
            if active and hp > 0:
                self._emblem(L, t, cx, cy, 7)
            else:
                L.oval(cx - 6, cy - 6, cx + 6, cy + 6, fill="#333333", outline="#777777")
        if pik[0] or pik[2]:
            L.text(ox - 7, oy, "✚", HEAL_COL, self._font(10, bold=True))
        if pik[1]:
            L.text(ox + 7, oy, "▲", GOLD, self._font(10, bold=True))
        for d in drones.values():
            if not d["alive"]:
                continue
            qx, qy = ox + d["x"] * k, oy - d["y"] * k
            hd = math.radians(d["hdg"])
            s = 7 if d["slot"] == self.me else 5
            pts = [(math.sin(hd) * s, math.cos(hd) * s), (math.sin(hd + 2.5) * s * 0.7, math.cos(hd + 2.5) * s * 0.7),
                   (math.sin(hd - 2.5) * s * 0.7, math.cos(hd - 2.5) * s * 0.7)]
            L.poly([v for dx, dy in pts for v in (qx + dx, qy - dy)], TEAM_COL[d["team"] % 3],
                   "#ffffff" if d["slot"] == self.me else (GOLD if d.get("lvl", 1) > 1 else "#000000"))

    # ---- detail, by the frame rate (only with --quality auto) ---------------------------
    def _measured_fps(self):
        if len(self.ticks) < 2 or self.ticks[-1] - self.ticks[0] < 0.3:
            return 0.0
        return (len(self.ticks) - 1) / (self.ticks[-1] - self.ticks[0])

    def _tune(self, now, draw_ms):
        """AUTO graphics: the real frame rate against AUTO_FPS (there is no cap
        any more: the picture is redrawn as fast as it can be).  Down a level
        when it has stayed under 80 % of AUTO_FPS for 2 s, as far as the
        plainest; up a level after 4 s above 160 % with drawing quick, so the
        level above still keeps it near AUTO_FPS.  (The frame rate, not the
        drawing time, decides: on Windows Tk's painting, after the drawing,
        often costs more.)  A level just left for being too slow is not tried
        again for a minute."""
        if now < self.warm_until:
            return
        self.ema_ms = draw_ms if self.ema_ms is None else self.ema_ms * 0.95 + draw_ms * 0.05
        if not self.auto or now - self.q_t < 2.0 or len(self.ticks) < self.ticks.maxlen:
            return
        target = AUTO_FPS
        fps = self._measured_fps()
        if fps < target * 0.8 and self.q > 0:
            if self.slow_since is None:
                self.slow_since = now
            elif now - self.slow_since > 2.0:
                self.cap_until[self.q] = now + 60.0
                self.q -= 1
                self.q_t, self.slow_since, self.fast_since, self.ema_ms = now, None, None, None
                self.panel_t = 0.0
            return
        self.slow_since = None
        if fps > target * 1.6 and self.ema_ms < 350.0 / target and self.q < 3 and now > self.cap_until[self.q + 1]:
            if self.fast_since is None:
                self.fast_since = now
            elif now - self.fast_since > 4.0:
                self.q += 1
                self.q_t, self.fast_since, self.ema_ms = now, None, None
                self.panel_t = 0.0
        else:
            self.fast_since = None

    # ---- the whole window ----------------------------------------------------------------
    def draw(self):
        t0 = time.perf_counter()
        c, w, h = self.c, self.w, self.h
        now = time.monotonic()
        dt, self.t_draw = max(0.0, min(0.1, now - self.t_draw)), now
        self._keys_poll(now)
        st = self._state()
        if st is None:
            c.delete("all")
            self.static_key = None
            c.configure(bg=BG)
            c.create_text(w / 2, h / 2, fill=DIM, font=self._font(16), justify="center",
                          text="waiting for the server ...\n\nstart it:   python projects2026_arm/20_Drone_Shooting_Range/"
                               "arena/server.py\nthen:   python tools/station/station.py --join --name <you>")
            return
        self.ticks.append(now)
        lay = self._layout()
        key = (w, h, len(self.city))
        if key != self.static_key:
            c.delete("all")
            c.configure(bg=BG)
            self._static(lay)
            self.static_key = key
            self.panel_t = self.over_t = 0.0
            self.cards_key = None
            self.warm_until = max(self.warm_until, now + 1.0)   # a resize: one slow frame, not a trend
            self.ema_ms = None
        c.delete("s")
        self.L = self.Ls
        self._scene(10, lay["top"], lay["sw"] - 10, lay["bottom"] - lay["top"], st, now, dt)
        if now >= self.panel_t:
            c.delete("p")
            self.L = self.Lp
            self._panel_fast(st, lay, now)
            self.panel_t = now + 0.2
            ck = self._cards_key(st, now)
            if ck != self.cards_key or now >= self.cards_t:
                c.delete("c")
                self.L = self.Lc
                self._panel_slow(st, lay, now)
                self.cards_key, self.cards_t = ck, now + 3.0
        phase = st[0]["phase"]
        over_key = (phase, len(self.results), self.admin, self.lobby, self.me,
                    tuple(self._roster(t) for t in range(3)) if phase == LOBBY else ())
        if now >= self.over_t or over_key != self.over_key:
            c.delete("o")
            self.L = self.Lo
            if phase == LOBBY:
                self._lobby_panel(10, lay["top"], lay["sw"] - 10, lay["bottom"] - lay["top"])
            elif phase == OVER:
                self._results_panel(10, lay["top"], lay["sw"] - 10, lay["bottom"] - lay["top"], st[0])
            self.over_t, self.over_key = now + 2.0, over_key
        self.L = self.Ls
        c.tag_lower("s")                                    # the picture under the panels and the masks
        self._tune(now, (time.perf_counter() - t0) * 1000.0)
