"""
l20_range.py - project 20, the drone shooting range, in 3D.

The board (projects2026_arm/20_Drone_Shooting_Range/app.c) flies the drone,
moves the enemy, flies the bullets and keeps the score; this view only draws.
Every 100 ms it sends one CYCLE of frames:

    $RNG,ms,state,x,y,z,hdg,af,ar,score,ammo,hp,left,wave,kills,shots,best,flags,band
    $TGT,slot,kind,x,y,z                     one per live enemy drone
    $REV,type,slot,kind,pts,x,y,z            events: HIT RAM WAVE START OVER
    $BUL,id,x,y,z[,id,x,y,z ...]             live bullets, three a frame
    $END,ms                                  the cycle is complete
    $RSY,ms,idle,switches,i2c,oled,feeds     once a second: the system

cm, 0.1 deg, cm/s^2, `left` in 0.1 s; flags 1 strafe, 2 reloading, 4 hit
(invulnerable).  x east, y north, z up; the heading is a compass heading.

The view draws 100 ms IN THE PAST, between the last two complete cycles: a
bullet moves 3 m between two cycles and would jump if drawn from them alone;
interpolated, everything moves smoothly for a tenth of a second of delay.
The drone's tilt comes from its acceleration: tilt = atan(a / g).
"""

import math
import random
import time
from collections import deque

from . import scene3d as s3
from .base import BG, COLOURS, DIM, FG, GRID, View, num

KIND_NAME = ("HOVER", "PATROL", "ORBIT", "HUNTER")
KIND_COL = ("#e6db74", "#ff9e64", "#c792ea", "#f07178")
STATE_NAME = ("READY", "PLAY", "GAME OVER")
X_LIM, Y_MIN, Y_MAX = 40.0, -12.0, 40.0
ZONE_Y0, ZONE_Y1 = 10.0, 36.0
PAD_Y = -6.0
BANDS = (2.0, 4.0, 6.0, 8.0, 10.0)
G = 9.81
MAG = 12
HP_MAX = 3
BUL_RANGE = 27.0                     # m: 30 m/s for 0.9 s
HIT_R = 0.9                          # m: app.c's HIT_R

SKY_TOP, SKY_LOW = "#16304d", "#86aecf"
GRASS_FAR, GRASS_NEAR = "#62804c", "#2c4524"
GRID_NEAR, GRID_FAR = "#46663a", "#6f8c5c"
FENCE = "#ff9e64"
LINE_COL = "#ffd54f"
ZONE = "#e57373"
PLAYER = "#5ec4ff"
BODY = "#3a4250"
TRACER = "#fff3a0"
TRACER_GLOW = "#ffb454"
ALARM = "#c62828"
OK_COL = "#2e7d32"
OFF_COL = "#455a64"
GOOD = "#9ad36a"
SPOTS = ((-1, 1), (1, 1), (1, -1), (-1, -1))   # (right, forward) of the four motors


def _wrap180(a):
    return (a + 180.0) % 360.0 - 180.0


def _lerp(a, b, k):
    return a + (b - a) * k


class Snap:
    """One complete cycle of frames."""
    __slots__ = ("ms", "p", "tgt", "bul", "arrived")

    def __init__(self, ms, p):
        self.ms, self.p = ms, p
        self.tgt = {}                 # slot -> (kind, x, y, z) m
        self.bul = {}                 # id -> (x, y, z) m
        self.arrived = 0.0


class Range(View):
    name = "range"
    title = "Project 20 - drone shooting range"
    frames = ("RNG", "TGT", "BUL", "END", "REV", "RSY")
    help = "a = start / hold to fire, arrows = fly, s = turn/strafe, 1-5 = altitude, b = restart"
    layout = "view"
    KEYS = (("↑ ↓", "forward / back"), ("← →", "turn (strafe)"), ("a", "start · hold = fire"),
            ("s", "turn ↔ strafe"), ("1-5", "altitude band"), ("b", "restart"))

    def __init__(self, canvas, station):
        super().__init__(canvas, station)
        self.building = None
        self.prev = self.last = None
        self.born = {}                   # slot -> time a new drone appeared
        self.booms = []                  # explosions
        self.log = deque(maxlen=9)
        self.banner = None               # (text, colour, until)
        self.flash_until = 0.0
        self.sys = None
        self.bad = 0
        self.cam = s3.Camera(pitch_deg=14.0, fov_deg=64.0)
        self.cam_pos = None
        self.cam_hdg = 0.0
        self.t_draw = time.monotonic()
        self.spin = 0.0
        self.rnd = random.Random(20)

    # ---- frames ------------------------------------------------------------
    def frame(self, name, f, t):
        if name == "RNG":
            keys = ("ms", "state", "x", "y", "z", "hdg", "af", "ar", "score", "ammo", "hp", "left",
                    "wave", "kills", "shots", "best", "flags", "band")
            v = [num(x) for x in f[:len(keys)]]
            if len(v) < len(keys) or any(not isinstance(x, int) for x in v):
                self.bad += 1
                self.building = None
                return
            p = dict(zip(keys, v))
            for k in ("x", "y", "z"):
                p[k] = p[k] / 100.0
            p["hdg"] = p["hdg"] / 10.0
            p["af"], p["ar"] = p["af"] / 100.0, p["ar"] / 100.0
            self.building = Snap(p["ms"], p)
        elif name == "TGT" and self.building is not None:
            v = [num(x) for x in f[:5]]
            if len(v) == 5 and all(isinstance(x, int) for x in v) and 0 <= v[1] < 4:
                self.building.tgt[v[0]] = (v[1], v[2] / 100.0, v[3] / 100.0, v[4] / 100.0)
        elif name == "BUL" and self.building is not None:
            v = [num(x) for x in f]
            for i in range(0, len(v) - 3, 4):
                if all(isinstance(x, int) for x in v[i:i + 4]):
                    self.building.bul[v[i]] = (v[i + 1] / 100.0, v[i + 2] / 100.0, v[i + 3] / 100.0)
        elif name == "END" and self.building is not None:
            self._commit(self.building, t)
            self.building = None
        elif name == "REV":
            self._event(f, t)
        elif name == "RSY":
            v = [num(x) for x in f[:6]]
            if len(v) == 6 and all(isinstance(x, int) for x in v):
                self.sys = v

    def _commit(self, b, t):
        b.arrived = t
        if self.last is not None and b.ms < self.last.ms:      # the board reset
            self.last = None
            self.born.clear()
        prev_tgt = self.last.tgt if self.last else {}
        for slot, tg in b.tgt.items():
            old = prev_tgt.get(slot)
            if old is None or old[0] != tg[0] or math.dist(old[1:], tg[1:]) > 6.0:
                self.born[slot] = t
        self.prev, self.last = self.last, b

    def _event(self, f, t):
        if len(f) < 7:
            return
        kind_s = f[0]
        v = [num(x) for x in f[1:7]]
        if any(not isinstance(x, int) for x in v):
            return
        slot, kind, pts, x, y, z = v
        pos = (x / 100.0, y / 100.0, z / 100.0)
        kind = kind if 0 <= kind < 4 else 0
        ms = self.last.ms / 1000.0 if self.last else 0.0
        if kind_s == "HIT":
            self._boom(pos, KIND_COL[kind], f"+{pts}", t, big=kind == 3)
            self._log(ms, f"{KIND_NAME[kind].lower()} down  +{pts}", KIND_COL[kind])
        elif kind_s == "RAM":
            self._boom(pos, ALARM, "-1 LIFE", t, big=True)
            self.flash_until = t + 0.6
            self._log(ms, "rammed by a hunter!", ALARM)
        elif kind_s == "WAVE":
            self.banner = (f"WAVE {pts}", "#7e57c2", t + 2.2)
            self._log(ms, f"wave {pts}: faster, more drones", "#c792ea")
        elif kind_s == "START":
            self.booms.clear()
            self.banner = ("GO!", OK_COL, t + 1.2)
            self.log.clear()
            self._log(ms, "round started", GOOD)
        elif kind_s == "OVER":
            self._log(ms, f"round over: {pts} kills", FG)

    def _boom(self, pos, col, text, t, big=False):
        n = 18 if big else 12
        parts = []
        for _ in range(n):
            a = self.rnd.uniform(0, 2 * math.pi)
            e = self.rnd.uniform(-0.3, 1.2)
            sp = self.rnd.uniform(2.0, 6.0 if big else 4.5)
            parts.append((sp * math.cos(a) * math.cos(e), sp * math.sin(a) * math.cos(e), sp * math.sin(e)))
        self.booms.append({"t0": t, "pos": pos, "col": col, "text": text, "parts": parts, "big": big})

    def _log(self, ms, text, col):
        self.log.append((f"{ms:6.1f}s", text, col))

    def text(self, line):
        if line.startswith("health:"):
            self.banner = (line[:60], ALARM, time.monotonic() + 3.0)

    # ---- the state now: between the last two cycles ------------------------
    def _state(self):
        L, P = self.last, self.prev
        if L is None:
            return None
        k = 1.0
        if P is not None and L.ms > P.ms:
            span = (L.ms - P.ms) / 1000.0
            k = max(0.0, min(1.0, (time.monotonic() - L.arrived) / max(span, 0.02)))
        else:
            P = None
        p = dict(L.p)
        if P is not None:
            for key in ("x", "y", "z", "af", "ar"):
                p[key] = _lerp(P.p[key], L.p[key], k)
            p["hdg"] = (P.p["hdg"] + _wrap180(L.p["hdg"] - P.p["hdg"]) * k) % 360.0
        tg = []
        for slot, (kind, x, y, z) in L.tgt.items():
            vel = (0.0, 0.0, 0.0)
            o = P.tgt.get(slot) if P is not None else None
            if o is not None and o[0] == kind and math.dist(o[1:], (x, y, z)) < 6.0:
                span = (L.ms - P.ms) / 1000.0
                vel = ((x - o[1]) / span, (y - o[2]) / span, (z - o[3]) / span)
                x, y, z = _lerp(o[1], x, k), _lerp(o[2], y, k), _lerp(o[3], z, k)
            tg.append((slot, kind, (x, y, z), vel))
        bl = []
        hd = math.radians(p["hdg"])
        for bid, pos in L.bul.items():
            o = P.bul.get(bid) if P is not None else None
            if o is not None:
                d = s3.sub(pos, o)
                pos = tuple(_lerp(o[i], pos[i], k) for i in range(3))
            else:
                d = (math.sin(hd), math.cos(hd), 0.0)
            bl.append((pos, s3.norm(d)))
        return p, tg, bl

    # ---- the 3D picture ----------------------------------------------------
    def _ground(self, x0, y0, w, h):
        c, cam = self.c, self.cam
        hy = max(y0, min(y0 + h, cam.horizon_y()))
        bands = 8
        for i in range(bands):
            ya, yb = y0 + (hy - y0) * i / bands, y0 + (hy - y0) * (i + 1) / bands
            c.create_rectangle(x0, ya, x0 + w, yb + 1, fill=s3.blend(SKY_TOP, SKY_LOW, (i + 0.5) / bands), outline="")
        for i in range(bands):
            ya, yb = hy + (y0 + h - hy) * i / bands, hy + (y0 + h - hy) * (i + 1) / bands
            c.create_rectangle(x0, ya, x0 + w, yb + 1, fill=s3.blend(GRASS_FAR, GRASS_NEAR, (i + 0.5) / bands),
                               outline="")
        step = 4.0
        for i in range(25):                          # the grid, 4 m
            gx = -48.0 + i * step
            seg = cam.segment((gx, -20.0, 0.0), (gx, 48.0, 0.0))
            if seg:
                c.create_line(*seg[:4], fill=s3.blend(GRID_NEAR, GRID_FAR, seg[4] / 70.0))
        for i in range(18):
            gy = -20.0 + i * step
            seg = cam.segment((-48.0, gy, 0.0), (48.0, gy, 0.0))
            if seg:
                c.create_line(*seg[:4], fill=s3.blend(GRID_NEAR, GRID_FAR, seg[4] / 70.0))

    def _line3(self, a, b, **kw):
        seg = self.cam.segment(a, b)
        if seg:
            self.c.create_line(*seg[:4], **kw)
        return seg

    def _label3(self, p, text, col, size, bold=True):
        q = self.cam.project(p)
        if q and q[2] < 70:
            self.c.create_text(q[0], q[1], text=text, fill=col, font=self.fnt(size, bold=bold))

    def _range(self, band):
        """The fence, the firing line, the target zone, the pad, the band poles."""
        for a, b in (((-X_LIM, Y_MIN), (X_LIM, Y_MIN)), ((X_LIM, Y_MIN), (X_LIM, Y_MAX)),
                     ((X_LIM, Y_MAX), (-X_LIM, Y_MAX)), ((-X_LIM, Y_MAX), (-X_LIM, Y_MIN))):
            self._line3((a[0], a[1], 0.0), (b[0], b[1], 0.0), fill=FENCE, width=2)
        for x in range(-40, 41, 8):                  # fence posts and rails
            for y in (Y_MIN, Y_MAX):
                self._line3((x, y, 0.0), (x, y, 1.4), fill=FENCE, width=2)
        for y in range(-12, 41, 8):
            for x in (-X_LIM, X_LIM):
                self._line3((x, y, 0.0), (x, y, 1.4), fill=FENCE, width=2)
        for y in (Y_MIN, Y_MAX):
            self._line3((-X_LIM, y, 1.4), (X_LIM, y, 1.4), fill=s3.blend(FENCE, "#000000", 0.3))
        for x in (-X_LIM, X_LIM):
            self._line3((x, Y_MIN, 1.4), (x, Y_MAX, 1.4), fill=s3.blend(FENCE, "#000000", 0.3))
        self._line3((-X_LIM, 0.0, 0.0), (X_LIM, 0.0, 0.0), fill=LINE_COL, width=3)
        self._label3((-30.0, 0.6, 0.0), "FIRING LINE", LINE_COL, 9)
        for y in (ZONE_Y0, ZONE_Y1):
            self._line3((-X_LIM, y, 0.0), (X_LIM, y, 0.0), fill=ZONE, width=2, dash=(8, 6))
        for d in (10, 20, 30):
            self._label3((-37.0, float(d), 0.0), f"{d} m", "#e0e0e0", 9)
        pad = [self.cam.project(p) for p in ((-1, PAD_Y - 1, 0), (1, PAD_Y - 1, 0), (1, PAD_Y + 1, 0), (-1, PAD_Y + 1, 0))]
        if all(pad):
            self.c.create_polygon(*[v for q in pad for v in q[:2]], fill="#33404d", outline="#8fa3b5", width=2)
        for px, py in ((-36.0, ZONE_Y0), (36.0, ZONE_Y0), (-36.0, ZONE_Y1), (36.0, ZONE_Y1)):
            self._line3((px, py, 0.0), (px, py, 10.6), fill="#b0bec5", width=3)
            for i, z in enumerate(BANDS):
                mine = i == band
                col = PLAYER if mine else "#cfd8dc"
                self._line3((px - 0.8, py, z), (px + 0.8, py, z), fill=col, width=4 if mine else 2)
                self._label3((px + 1.6, py, z), str(i + 1), col, 9 if not mine else 11)

    def _depth(self, p):
        return s3.dot(s3.sub(p, self.cam.pos), self.cam.fwd)

    def _shadow(self, pos, r):
        pts = []
        for i in range(10):
            a = 2 * math.pi * i / 10
            q = self.cam.project((pos[0] + r * math.cos(a), pos[1] + r * math.sin(a), 0.01))
            if q is None:
                return
            pts += q[:2]
        self.c.create_polygon(*pts, fill="#1f3319", outline="")

    def _quad(self, pos, yaw, roll, pitch, size, accent, thrust=0.6):
        """A quadcopter.  Body axes x right, y forward, z up (scene3d.attitude)."""
        c, cam = self.c, self.cam
        depth = self._depth(pos)
        if depth < 0.4:
            return
        arm = 0.34 * size
        px_arm = cam.f * arm / depth
        if px_arm < 3.5:                             # far away: a dot is a drone
            q = cam.project(pos)
            if q:
                r = max(2.0, px_arm * 1.2)
                c.create_oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, fill=accent, outline="")
            return
        R = s3.attitude(roll, pitch, yaw)

        def W(v):
            return s3.add(pos, R(v))
        lw = max(2, int(cam.f * 0.03 * size / depth))
        for sx, sy in SPOTS:
            self._line3(pos, W((sx * arm, sy * arm, 0.0)), fill="#1a1f26", width=lw + 1)
        hx, hy, hz = 0.11 * size, 0.17 * size, 0.05 * size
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
            base = accent if nrm == (0, 1, 0) else BODY
            shade = 0.35 + 0.65 * max(0.0, s3.dot(wn, light))
            c.create_polygon(*[v for q in pts for v in q[:2]], fill=s3.blend("#000000", base, shade),
                             outline="#11151a")
        ux, uy = R((1, 0, 0)), R((0, 1, 0))
        hubs = sorted((W((sx * arm, sy * arm, 0.05 * size)) for sx, sy in SPOTS), key=lambda h: -self._depth(h))
        for i, hub in enumerate(hubs):
            ring = [cam.project(p) for p in s3.circle(hub, ux, uy, 0.17 * size, 16)]
            if all(ring):
                c.create_polygon(*[v for q in ring for v in q[:2]], fill=s3.blend("#151a20", accent, 0.15 + 0.5 * thrust),
                                 outline=accent, width=1)
            a = self.spin * (1 if i % 2 else -1)
            d = s3.add(s3.mul(ux, math.cos(a) * 0.16 * size), s3.mul(uy, math.sin(a) * 0.16 * size))
            self._line3(s3.sub(hub, d), s3.add(hub, d), fill="#e8eef4", width=max(1, lw - 1))

    def _bracket(self, pos, col, r):
        """Corner brackets around a point: 'this one is at your height'."""
        q = self.cam.project(pos)
        if not q:
            return
        s = max(8.0, self.cam.f * r / q[2])
        x, y, k = q[0], q[1], s * 0.45
        for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            cx, cy = x + dx * s, y + dy * s
            self.c.create_line(cx - dx * k, cy, cx, cy, cx, cy - dy * k, fill=col, width=2)

    def _boom_draw(self, b, now):
        c, cam = self.c, self.cam
        age = now - b["t0"]
        life = 1.1 if b["big"] else 0.9
        if age > life:
            return
        k = age / life
        q = cam.project(b["pos"])
        if q:
            r = cam.f * (0.3 + (3.2 if b["big"] else 2.2) * k) / q[2]
            col = s3.blend("#ffffff", b["col"], min(1.0, k * 2.5))
            c.create_oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, outline=col, width=max(1, int(4 * (1 - k)) + 1))
            if k < 0.35:
                rf = r * 0.6
                c.create_oval(q[0] - rf, q[1] - rf, q[0] + rf, q[1] + rf, fill=s3.blend("#fff8e1", b["col"], k * 2.8),
                              outline="")
        for v in b["parts"]:
            p = (b["pos"][0] + v[0] * age, b["pos"][1] + v[1] * age, max(0.02, b["pos"][2] + v[2] * age - 4.9 * age * age))
            qp = cam.project(p)
            if qp:
                s = max(1.5, cam.f * 0.07 / qp[2])
                c.create_rectangle(qp[0] - s, qp[1] - s, qp[0] + s, qp[1] + s, fill=b["col"], outline="")
        qt = cam.project((b["pos"][0], b["pos"][1], b["pos"][2] + 0.8 + 1.6 * k))
        if qt and qt[2] < 60:
            c.create_text(qt[0], qt[1], text=b["text"], fill=s3.blend(b["col"], "#ffffff", 0.3),
                          font=self.fnt(16 if b["big"] else 13, bold=True))

    def _scene(self, x0, y0, w, h, st):
        c, cam = self.c, self.cam
        p, tg, bl = st
        now = time.monotonic()
        dt, self.t_draw = max(0.0, min(0.1, now - self.t_draw)), now
        self.spin += dt * 40.0
        hd = math.radians(p["hdg"])
        fwd = (math.sin(hd), math.cos(hd), 0.0)
        pos = (p["x"], p["y"], p["z"])

        # the chase camera: behind and above, turning a little after the drone
        if self.cam_pos is None:
            self.cam_hdg = p["hdg"]
        self.cam_hdg = (self.cam_hdg + _wrap180(p["hdg"] - self.cam_hdg) * (1.0 - math.exp(-dt * 5.0))) % 360.0
        ch = math.radians(self.cam_hdg)
        target = (pos[0] - 7.0 * math.sin(ch), pos[1] - 7.0 * math.cos(ch), pos[2] + 2.8)
        if self.cam_pos is None:
            self.cam_pos = target
        self.cam_pos = s3.add(self.cam_pos, s3.mul(s3.sub(target, self.cam_pos), 1.0 - math.exp(-dt * 8.0)))
        cam.pos, cam.heading_deg = self.cam_pos, self.cam_hdg
        cam.fit(w, h, x0, y0)

        self._ground(x0, y0, w, h)
        self._range(p["band"])

        for _slot, _kind, tp, _v in tg:
            self._shadow(tp, 0.45)
        self._shadow(pos, 0.5)

        # the line of fire, faint, to the end of the bullets' reach
        aim = s3.add(pos, s3.mul(fwd, BUL_RANGE))
        self._line3(s3.add(pos, s3.mul(fwd, 0.6)), aim, fill="#90a4ae", dash=(2, 6))

        # everything that moves, far to near (the painter's algorithm)
        items = []
        for slot, kind, tp, vel in tg:
            items.append((self._depth(tp), "t", (slot, kind, tp, vel)))
        for bp, bd in bl:
            items.append((self._depth(bp), "b", (bp, bd)))
        items.append((self._depth(pos), "p", None))
        for b in self.booms:
            items.append((self._depth(b["pos"]) - 0.5, "x", b))
        items.sort(key=lambda it: -it[0])
        flags = p["flags"]
        for _d, kind_, data in items:
            if kind_ == "t":
                slot, kind, tp, vel = data
                sp = math.hypot(vel[0], vel[1])
                yaw = math.degrees(math.atan2(vel[0], vel[1])) if sp > 0.2 else (slot * 47.0) % 360.0
                pitch = -min(18.0, sp * 4.0)
                grow = min(1.0, (now - self.born.get(slot, 0.0)) / 0.5)
                col = KIND_COL[kind]
                if kind == 3:                        # a hunter: a pulsing red ring
                    q = self.cam.project(tp)
                    if q:
                        r = self.cam.f * (0.9 + 0.25 * math.sin(now * 9)) / q[2]
                        c.create_oval(q[0] - r, q[1] - r, q[0] + r, q[1] + r, outline=ALARM, width=2)
                self._quad(tp, yaw, 0.0, pitch, 0.9 * (0.3 + 0.7 * grow), col, 0.7)
                if abs(tp[2] - p["z"]) < 0.7:
                    self._bracket(tp, GOOD, 0.75)
                self._label3((tp[0], tp[1], tp[2] + 0.75), f"{KIND_NAME[kind]}", col, 8, bold=False)
            elif kind_ == "b":
                bp, bd = data
                tail = s3.sub(bp, s3.mul(bd, 2.2))
                dep = max(0.5, self._depth(bp))
                wdt = max(2, int(self.cam.f * 0.05 / dep))
                self._line3(tail, bp, fill=TRACER_GLOW, width=wdt + 3)
                self._line3(tail, bp, fill=TRACER, width=wdt)
            elif kind_ == "p":
                if not (flags & 4) or int(now * 8) % 2 == 0:
                    pitch = -math.degrees(math.atan2(p["af"], G))
                    roll = math.degrees(math.atan2(p["ar"], G))
                    thrust = min(1.0, 0.5 + math.hypot(p["af"], p["ar"]) / 12.0)
                    self._quad(pos, p["hdg"], roll, pitch, 1.0, PLAYER, thrust)
            else:
                self._boom_draw(data, now)
        self.booms = [b for b in self.booms if now - b["t0"] < 1.2]

        # the crosshair, where the bullets end; red when a drone is in the way
        locked = None
        for slot, kind, tp, _v in tg:
            rel = (tp[0] - pos[0], tp[1] - pos[1])
            along = rel[0] * fwd[0] + rel[1] * fwd[1]
            side = abs(rel[0] * fwd[1] - rel[1] * fwd[0])
            if 0.5 < along < BUL_RANGE and side < HIT_R and abs(tp[2] - pos[2]) < HIT_R:
                if locked is None or along < locked[0]:
                    locked = (along, kind)
        qa = self.cam.project(s3.add(pos, s3.mul(fwd, min(BUL_RANGE, (locked[0] if locked else 14.0)))))
        if qa:
            col = ALARM if locked else "#ffffff"
            r = 16 if locked else 13
            c.create_oval(qa[0] - r, qa[1] - r, qa[0] + r, qa[1] + r, outline=col, width=2)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                c.create_line(qa[0] + dx * (r - 6), qa[1] + dy * (r - 6), qa[0] + dx * (r + 8), qa[1] + dy * (r + 8),
                              fill=col, width=2)
            if locked:
                c.create_text(qa[0] + r + 10, qa[1] - r, anchor="w", text=f"LOCK  {KIND_NAME[locked[1]]}",
                              fill=col, font=self.fnt(11, bold=True))

        # big numbers on the picture: the clock, the message
        fbig = self.fnt(26, bold=True)
        left = p["left"] / 10.0
        tc = ALARM if p["state"] == 1 and left < 15 else "#ffffff"
        c.create_text(x0 + w / 2, y0 + 10, anchor="n", text=f"{left:5.1f} s", fill=tc, font=fbig)
        c.create_text(x0 + 12, y0 + 10, anchor="nw", text=f"{p['score']}", fill="#ffffff", font=fbig)
        c.create_text(x0 + 14, y0 + 10 + fbig[1] * 1.7, anchor="nw", text="score", fill="#dfe6ee", font=self.fnt(10))
        ammo_txt = "RELOADING" if flags & 2 else f"{p['ammo']:2d} / {MAG}"
        c.create_text(x0 + w - 12, y0 + 10, anchor="ne", text=ammo_txt, fill=ALARM if flags & 2 else "#ffffff",
                      font=self.fnt(18, bold=True))
        hp = max(0, min(5, p["hp"]))
        c.create_text(x0 + w - 12, y0 + 12 + fbig[1] * 1.4, anchor="ne", text="♥" * hp + "♡" * max(0, HP_MAX - hp),
                      fill="#ff5c7a", font=self.fnt(20, bold=True))

        msg = None
        if p["state"] == 0:
            msg = ("press a to start: 2 minutes, 3 lives.  Hold a to fire - bullets fly level, so match the "
                   "target's altitude band with 1-5", OFF_COL)
        elif p["state"] == 2:
            best = "  - a new best!" if p["score"] and p["score"] >= p["best"] else f"   (best {p['best']})"
            acc = 100.0 * p["kills"] / p["shots"] if p["shots"] else 0.0
            msg = (f"GAME OVER   score {p['score']}{best}\n{p['kills']} drones, {acc:.0f} % of rounds hit"
                   f"  -  press a for another round", "#37474f")
        elif self.banner and now < self.banner[2]:
            msg = (self.banner[0], self.banner[1])
        if msg:
            fm = self.fnt(16, bold=True)
            my = y0 + h * 0.70
            lines = msg[0].count("\n") + 1
            c.create_rectangle(x0 + w * 0.08, my - fm[1] * (1.3 + 0.8 * lines), x0 + w * 0.92,
                               my + fm[1] * (1.3 + 0.8 * lines), fill=msg[1], outline="")
            c.create_text(x0 + w / 2, my, text=msg[0], fill="#ffffff", font=fm, width=w * 0.80, justify="center")
        if now < self.flash_until:
            k = (self.flash_until - now) / 0.6
            for i in range(3):
                c.create_rectangle(x0 + i * 6, y0 + i * 6, x0 + w - i * 6, y0 + h - i * 6, outline=ALARM,
                                   width=max(1, int(8 * k)))
        c.create_text(x0 + w - 10, y0 + h - 8, anchor="se", fill="#cfd8dc", font=self.fnt(9), justify="right",
                      text="the board flies the drone, the enemy and the bullets; the station draws them, 100 ms behind")

    # ---- right of the picture ----------------------------------------------
    def _map(self, x, y, w, h, st):
        c = self.c
        p, tg, bl = st
        c.create_rectangle(x, y, x + w, y + h, fill="#0d1a14", outline=DIM)
        k = min((w - 12) / (2 * X_LIM), (h - 26) / (Y_MAX - Y_MIN))
        ox = x + w / 2
        oy = y + 20 + (h - 26) / 2 + (Y_MAX + Y_MIN) / 2 * k

        def P(px, py):
            return ox + px * k, oy - py * k
        c.create_text(x + w / 2, y + 3, anchor="n", text="the range from above", fill=FG, font=self.fnt(9))
        c.create_rectangle(*P(-X_LIM, Y_MAX), *P(X_LIM, Y_MIN), outline=FENCE)
        c.create_rectangle(*P(-X_LIM, ZONE_Y1), *P(X_LIM, ZONE_Y0), outline=ZONE, dash=(4, 4))
        c.create_line(*P(-X_LIM, 0), *P(X_LIM, 0), fill=LINE_COL, width=2)
        hd = math.radians(p["hdg"])
        px, py = P(p["x"], p["y"])
        reach = BUL_RANGE                           # the line of fire, stopped at the fence
        for d, lo, hi, v in ((math.sin(hd), -X_LIM, X_LIM, p["x"]), (math.cos(hd), Y_MIN, Y_MAX, p["y"])):
            if d > 1e-6:
                reach = min(reach, (hi - v) / d)
            elif d < -1e-6:
                reach = min(reach, (lo - v) / d)
        reach = max(0.0, reach)
        ex, ey = P(p["x"] + reach * math.sin(hd), p["y"] + reach * math.cos(hd))
        c.create_line(px, py, ex, ey, fill="#90a4ae", dash=(2, 4))
        for slot, kind, tp, _v in tg:
            qx, qy = P(tp[0], tp[1])
            same = abs(tp[2] - p["z"]) < 0.7
            r = 5 if kind == 3 else 4
            c.create_oval(qx - r, qy - r, qx + r, qy + r, fill=KIND_COL[kind], outline=GOOD if same else "",
                          width=2)
            band = int(round((tp[2] - 2.0) / 2.0)) + 1
            c.create_text(qx + r + 2, qy, anchor="w", text=str(max(1, min(5, band))), fill=KIND_COL[kind],
                          font=self.fnt(8))
        for bp, _bd in bl:
            qx, qy = P(bp[0], bp[1])
            c.create_oval(qx - 1.5, qy - 1.5, qx + 1.5, qy + 1.5, fill=TRACER, outline="")
        a = 9
        pts = [(math.sin(hd) * a, math.cos(hd) * a), (math.sin(hd + 2.5) * a * 0.7, math.cos(hd + 2.5) * a * 0.7),
               (math.sin(hd - 2.5) * a * 0.7, math.cos(hd - 2.5) * a * 0.7)]
        c.create_polygon(*[v for dx, dy in pts for v in (px + dx, py - dy)], fill=PLAYER, outline="#ffffff")

    def _ladder(self, x, y, w, h, st):
        """The five altitude bands: you, and how many drones are at each."""
        c = self.c
        p, tg, _bl = st
        c.create_text(x, y, anchor="nw", text="altitude bands", fill=FG, font=self.fnt(10, bold=True))
        rows = h - self.fnt(10)[1] * 2.2
        rh = rows / 5.0
        top = y + self.fnt(10)[1] * 2.2
        f = self.fnt(10)
        for i in range(5):
            band = 4 - i
            yy = top + i * rh
            mine = p["band"] == band
            c.create_rectangle(x, yy, x + w, yy + rh - 3, fill="#1c3348" if mine else "#161b21",
                               outline=PLAYER if mine else GRID)
            c.create_text(x + 8, yy + rh / 2, anchor="w", text=f"{band + 1}  {BANDS[band]:.0f} m",
                          fill=PLAYER if mine else FG, font=f)
            dx = x + w * 0.42
            for slot, kind, tp, _v in tg:
                if int(round((tp[2] - 2.0) / 2.0)) == band:
                    r = min(rh * 0.28, 7)
                    c.create_oval(dx - r, yy + rh / 2 - r, dx + r, yy + rh / 2 + r, fill=KIND_COL[kind], outline="")
                    dx += r * 2.6
            if mine:
                c.create_text(x + w - 6, yy + rh / 2, anchor="e", text="◀ you", fill=PLAYER, font=f)

    def _panel(self, x, y, w, h, st):
        c = self.c
        p, _tg, _bl = st
        f, fb = self.fnt(9), self.fnt(15, bold=True)
        acc = f"{100.0 * p['kills'] / p['shots']:.0f} %" if p["shots"] else "-"
        cells = (("drones down", f"{p['kills']}", FG), ("rounds fired", f"{p['shots']}", FG),
                 ("hit rate", acc, FG), ("wave", f"{p['wave']}", "#c792ea"),
                 ("best score", f"{p['best']}", GOOD), ("altitude", f"{p['z']:.1f} m", PLAYER))
        cw = w / 3.0
        rh = (f[1] + fb[1]) * 1.9
        for i, (label, val, col) in enumerate(cells):
            xx, yy = x + (i % 3) * cw, y + (i // 3) * rh
            c.create_rectangle(xx, yy, xx + cw - 6, yy + rh - 6, fill="#161b21", outline=GRID)
            c.create_text(xx + 8, yy + 4, anchor="nw", text=label, fill=DIM, font=f)
            c.create_text(xx + 8, yy + rh - 10, anchor="sw", text=val, fill=col, font=fb)
        return y + 2 * rh

    def _events(self, x, y, w, h):
        c = self.c
        f = self.fnt(10)
        c.create_text(x, y, anchor="nw", text="events", fill=FG, font=self.fnt(10, bold=True))
        y += f[1] * 2
        n = max(0, int(h // (f[1] * 1.7)) - 1)
        for ts, text, col in list(self.log)[-n:] if n else []:
            c.create_text(x, y, anchor="nw", text=f"{ts}  {text}", fill=col, font=f)
            y += f[1] * 1.7
        legend = "  ".join(f"{KIND_NAME[i].lower()} {pts}" for i, pts in enumerate((10, 20, 30, 50)))
        c.create_text(x, y + 4, anchor="nw", text="points: " + legend, fill=DIM, font=self.fnt(9))

    def _chip(self, x, y, text, bg, font):
        c = self.c
        w = font[1] * 0.85 * len(text) + font[1] * 1.6
        h = font[1] * 2.1
        c.create_rectangle(x, y, x + w, y + h, fill=bg, outline="")
        c.create_text(x + w / 2, y + h / 2, text=text, fill="#ffffff", font=font)
        return x + w + font[1]

    # ---- the whole window --------------------------------------------------
    def draw(self):
        c, w, h = self.c, self.w, self.h
        c.delete("all")
        c.configure(bg=BG)
        st = self._state()
        if st is None:
            c.create_text(w / 2, h / 2, fill=DIM, font=self.fnt(18), justify="center",
                          text="waiting for $RNG ...\nstart the simulation from the Wokwi VS Code extension\n"
                               "(or host/sitl.py for the PC stand-in); typed quiet?  type loud")
            return
        p = st[0]
        fb = self.fnt(16, bold=True)
        bar_h = fb[1] * 2.6
        fk = self.fnt(11)
        key_h = fk[1] * 2.6
        top, bottom = bar_h + 6, h - key_h - 6
        avail = bottom - top
        sw = int(w * 0.66)

        self._scene(10, top, sw - 10, avail, st)
        for box in ((0, 0, w, top), (0, bottom, w, h), (0, 0, 10, h), (sw, 0, w, h)):
            c.create_rectangle(*box, fill=BG, outline="")
        c.create_rectangle(10, top, sw, bottom, outline=DIM, width=2)

        # status bar
        x = 10
        state = p["state"] if 0 <= p["state"] < 3 else 0
        x = self._chip(x, 8, STATE_NAME[state], (OFF_COL, OK_COL, "#6d4c41")[state], fb)
        x = self._chip(x, 8, "STRAFE" if p["flags"] & 1 else "TURN", "#1e5f8a", fb)
        x = self._chip(x, 8, f"WAVE {p['wave']}", "#5e35b1", fb)
        if p["flags"] & 2:
            x = self._chip(x, 8, "RELOADING", ALARM, fb)
        stale = self.last is None or time.monotonic() - self.last.arrived > 1.5
        right = f"t {self.last.ms / 1000.0:.1f} s"
        if self.sys:
            right = f"CPU idle {self.sys[1] / 10:.0f} %    " + right
        if stale:
            right = "no telemetry - typed quiet?   " + right
        c.create_text(w - 10, 8 + fb[1] * 1.05, anchor="e", text=right, fill=ALARM if stale else DIM,
                      font=self.fnt(12))

        # keys along the bottom
        kx, ky = 10, h - key_h + 4
        for key, what in self.KEYS:
            kw = fk[1] * 0.85 * len(key) + fk[1] * 1.2
            c.create_rectangle(kx, ky, kx + kw, ky + fk[1] * 1.9, fill=GRID, outline=DIM)
            c.create_text(kx + kw / 2, ky + fk[1] * 0.95, text=key, fill=FG, font=fk)
            c.create_text(kx + kw + 6, ky + fk[1] * 0.95, anchor="w", text=what, fill=DIM, font=fk)
            kx += kw + 12 + fk[1] * 0.85 * len(what) + fk[1]

        # right: map, numbers, bands, events
        x0 = sw + 12
        rw = max(160, w - x0 - 10)
        mh = min(rw * 0.66, avail * 0.36)
        self._map(x0, top, rw, mh, st)
        y = self._panel(x0, top + mh + 10, rw, 0, st) + 4
        lh = min(avail * 0.30, (bottom - y) * 0.55)
        self._ladder(x0, y, rw, lh, st)
        y += lh + 8
        if bottom - y > 40:
            self._events(x0, y, rw, bottom - y)
