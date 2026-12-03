#!/usr/bin/env python3
"""
server.py - POWER STATION WARS: project 20's drone game for three players
over the network.

    python projects2026_arm/20_Drone_Shooting_Range/arena/server.py          on the server PC
    python tools/station/station.py --join --name Aziz                       on every player's PC
(or `uv run` in place of `python`.)  --join finds the server on the local
network by itself (a UDP broadcast the server answers); --join 192.168.1.20
names it when the network blocks that.

Three power stations - YANDEX, BEELINE, UCELL - stand on towers above a city.
Each player defends one, and every station can have 0 to 2 bots besides, set
by the administrator - so a station nobody joined is flown by bots alone, and
with no players at all the bots play each other while everyone watches.  The
bots hunt drones first, players before bots: 3 hits on drones, then 1 on a
station.  The rules (damage, weapon upgrades, heals, a station mending
itself) are in arena.h.  The last station standing wins, and every station
shows the table.

The rules live in arena.c, compiled here with the PC's gcc into arena.dll.
This file only routes: keys in from each player to that player's drone, the
match's frames out to everyone, the lobby and its commands.

The ADMINISTRATOR is the first player to connect (or whoever the admin hands
it to with `admin <name>`), and also anyone typing into this terminal.  In
the lobby the admin sets the bots, then starts the match:

    bots ucell 2        Ucell gets 2 bots (0-2)           bots 2      every station 2
    bot ucell           one more bot, for Ucell           unbot ucell one fewer
    start               3, 2, 1, GO                       reset       back to the lobby
    test                a TEST match: one player is enough, no bots, every tower a target

Players type into the station's console box:  name <you>,  team <station>,
who,  help.  Names are Latin letters, digits, _ and -, 12 at most (the
station's frames are ASCII).

THE NETWORK.  One thread, select() over every socket, nothing blocks: a
player whose PC stops reading is skipped and then dropped, a silent
connection (no station heartbeat for 20 s: Wi-Fi gone, lid shut) is closed,
a line longer than a $ frame or a flood of them closes the connection, and at
most 16 connections are taken.  Each socket sends with Nagle off (keys and
frames go at once) and TCP keepalive on.
"""

import argparse
import ctypes
import glob
import os
import queue
import re
import select
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
SRC = [os.path.join(HERE, "arena.c")]
DLL = os.path.join(HERE, "arena.dll" if os.name == "nt" else "arena.so")

TEAMS = ("Yandex", "Beeline", "Ucell")
HUMANS, BOTS_PER_TEAM = 3, 2
BOT_SLOTS = tuple(range(3, 3 + 3 * BOTS_PER_TEAM))     # arena.h: slots 3-8
FIND_ASK, FIND_ANSWER = b"POWERSTATIONWARS?", b"POWERSTATIONWARS!"   # LAN discovery, UDP
LOBBY, COUNT, PLAY, OVER = range(4)
PHASE = ("lobby", "countdown", "match", "game over")
STEP_MS, TEL_MS, CITY_MS, ROSTER_MS = 20, 50, 5000, 250
KEY_HELP = 3                                 # arena.h AR_KEY_HELP
SPECTATOR = 255
NAME_OK = re.compile(r"[^A-Za-z0-9_\-]")
BOT_LIKE = re.compile(r"^[ybu]-bot\d*$", re.I)

# the network's limits
MAX_CLIENTS = 16                             # connections at once
MAX_LINE = 512                               # bytes in one line: a $KEY frame is ~15
MAX_PENDING = 4096                           # bytes waiting for a newline before we give up
SLOW_OUT = 256 * 1024                        # a client this far behind gets no new picture frames...
MAX_OUT = 1024 * 1024                        # ... and this far behind is dropped
SEND_CHUNK = 64 * 1024
IDLE_S = 20.0                                # the station says $MIRROR every second
LINES_PER_S, LINES_BURST = 120.0, 400.0      # keys and commands: a token bucket a client
CMDS_PER_S, CMDS_BURST = 8.0, 20.0           # typed commands, of those
UDP_GAP_S = 0.2                              # one discovery answer an address this often

HELP = """commands - type them in the station's console box, then Enter:
  name <you>        your name: Latin letters, digits, _ -   (12 at most)
  team <station>    move to Yandex, Beeline or Ucell (in the lobby, if no player has it)
  who               who flies for what
  quiet / loud      stop / resume the picture's data
 the administrator also:
  bots <station> <0-2>   that station's bots     bots <0-2>   every station's bots
  bot <station>     add a bot to that station        unbot <station>   remove one
  start             start the match (3 s countdown)   reset            back to the lobby
  test              a TEST match: you alone is enough, no bots needed, every tower a target
  kick <name>       admin <name>  hand the admin role over
keys - click the picture first:
  W A S D   fly: forward, left, back, right       arrows   aim: turn, and tilt the gun up / down
  Space     fire (hold): a shot every 0.45 s, 8 a magazine, 2 s to reload
  1-5       altitude 6 12 18 24 30 m              Q / E    one altitude down / up
  T         dance!                                ?        this list
the stations' cores are 26-34 m up; a hit costs 10 HP, 15 or 20 with an upgraded gun.
over the centre: a HEAL (+40 HP) at 12 m and 24 m, a gun UPGRADE at 18 m (every 5 s).
your station mends 5 HP every 1.5 s.  Shot down, your gun goes back to level 1."""


# ---- the game, as a DLL ---------------------------------------------------
def gcc_env():
    """The environment gcc runs in, minus the terminal's locale.

    gcc itself lives under C:\\Users\\<Cyrillic name>\\... here (winget).  With a
    UTF-8 locale variable set (LANG=C.UTF-8, LC_ALL=..., as some terminals do),
    MinGW's linker decodes that folder name as UTF-8, gets garbage ("Illegal
    byte sequence") and cannot find its own libraries.  In the C locale it
    uses Windows' code page, which has those letters."""
    env = {k: v for k, v in os.environ.items() if not (k == "LANG" or k.startswith("LC_"))}
    env["LC_ALL"] = "C"
    return env


def build():
    deps = SRC + glob.glob(os.path.join(HERE, "*.h"))
    for old in glob.glob(os.path.join(HERE, "arena.old-*")):   # replaced DLLs no server holds any more
        try:
            os.remove(old)
        except OSError:
            pass
    if os.path.exists(DLL) and os.path.getmtime(DLL) >= max(os.path.getmtime(p) for p in deps):
        return
    # gcc gets paths relative to projects2026_arm: MinGW's linker cannot open a
    # path with non-ASCII letters (C:\Users\<Cyrillic name>\...), the relative
    # part is plain ASCII.  (sitl.py's trick.)
    base = os.path.dirname(PROJ)
    rel = lambda p: os.path.relpath(p, base)  # noqa: E731
    new = DLL + ".new"
    cmd = ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-shared", "-I", rel(HERE), "-o", rel(new)] + [rel(p) for p in SRC]
    if os.name != "nt":
        cmd.insert(1, "-fPIC")
    print("building", os.path.basename(DLL), "...")
    try:
        subprocess.run(cmd, check=True, cwd=base, env=gcc_env())
    except (OSError, subprocess.CalledProcessError) as e:
        sys.exit(f"could not build {DLL}: {e}\n(needs gcc on PATH - MinGW-w64 on Windows)")
    try:
        os.replace(new, DLL)
    except OSError:
        # Another server still has the old DLL loaded.  Windows will not let it be
        # overwritten, but will let it be renamed: move it aside, then put ours in.
        aside = os.path.join(HERE, f"arena.old-{os.getpid()}-{int(time.time())}.dll")
        os.replace(DLL, aside)
        os.replace(new, DLL)


def load():
    lib = ctypes.CDLL(DLL)
    u32, i32p, buf, sz = ctypes.c_uint32, ctypes.POINTER(ctypes.c_int32), ctypes.c_char_p, ctypes.c_size_t
    ci, cu = ctypes.c_int, ctypes.c_uint
    lib.arena_init.argtypes = [u32]
    lib.arena_set_slot.argtypes, lib.arena_set_slot.restype = [cu, ci, ci], ci
    lib.arena_start.restype = ci
    lib.arena_start_test.restype = ci
    lib.arena_key.argtypes, lib.arena_key.restype = [cu, buf, u32], ci
    lib.arena_release.argtypes = [cu]
    lib.arena_step.argtypes = [u32, u32]
    lib.arena_telemetry.argtypes, lib.arena_telemetry.restype = [cu, buf, sz], ci
    lib.arena_city.argtypes, lib.arena_city.restype = [cu, buf, sz], ci
    lib.arena_team_info.argtypes, lib.arena_team_info.restype = [cu, i32p], ci
    lib.arena_slot_info.argtypes, lib.arena_slot_info.restype = [cu, i32p], ci
    lib.arena_phase.restype = ci
    lib.arena_test_place.argtypes, lib.arena_test_place.restype = [cu, ctypes.c_int32, ctypes.c_int32, cu,
                                                                  ctypes.c_int32], ci
    lib.arena_test_set.argtypes, lib.arena_test_set.restype = [cu, ci, ci, ci], ci
    lib.arena_test_tower.argtypes, lib.arena_test_tower.restype = [cu, ci], ci
    return lib


class Game:
    """The DLL with Python names."""

    def __init__(self, seed):
        build()
        self.lib = load()
        self.lib.arena_init(seed)
        self.buf = ctypes.create_string_buffer(256)

    def phase(self):
        return self.lib.arena_phase()

    def team(self, t):
        a = (ctypes.c_int32 * 6)()
        self.lib.arena_team_info(t, a)
        return dict(zip(("active", "hp", "place", "fall_ds", "kills", "tdmg"), a))

    def slot(self, i):
        a = (ctypes.c_int32 * 10)()
        self.lib.arena_slot_info(i, a)
        return dict(zip(("used", "team", "bot", "alive", "hp", "kills", "deaths", "tdmg", "lvl", "picks"), a))

    def frames(self, fn):
        out, k = [], 0
        while True:
            n = fn(k, self.buf, len(self.buf))
            if n <= 0:
                return out
            out.append(self.buf.raw[:min(n, len(self.buf) - 1)])
            k += 1

    def telemetry(self):
        self.lib.arena_snapshot()
        return self.frames(self.lib.arena_telemetry)

    def city(self):
        return self.frames(self.lib.arena_city)


def frame(body):
    if isinstance(body, str):
        body = body.encode("ascii", "replace")
    cs = 0
    for b in body:
        cs ^= b
    return b"$" + body + b"*%02X\r\n" % cs


def team_of(word):
    """'y', 'Yan', 'UCELL' ... -> 0..2, or None."""
    w = word.strip().lower()
    for i, t in enumerate(TEAMS):
        if w and t.lower().startswith(w):
            return i
    return None


# ---- the players ------------------------------------------------------------
class Client:
    next_id = 1

    def __init__(self, conn, addr):
        self.conn, self.addr = conn, addr
        self.rx, self.out = bytearray(), bytearray()
        self.id = Client.next_id
        Client.next_id += 1
        self.name = f"Player{self.id}"
        self.slot = None                     # 0-2: the station this player flies for; None: watching
        self.quiet = False
        self.seen = time.monotonic()         # the last bytes from them
        self.lines = LINES_BURST             # token buckets: lines, and typed commands
        self.cmds = CMDS_BURST
        self.bucket_t = self.seen
        self.skipped = 0                     # picture frames not sent: they were behind

    def say(self, text):
        for line in text.split("\n"):
            self.out.extend(line.encode("ascii", "replace") + b"\r\n")

    def send(self, data):
        self.out.extend(data)

    def refill(self, now):
        dt = now - self.bucket_t
        self.bucket_t = now
        self.lines = min(LINES_BURST, self.lines + dt * LINES_PER_S)
        self.cmds = min(CMDS_BURST, self.cmds + dt * CMDS_PER_S)


def _tune_socket(conn):
    """Keys and frames go out at once (no Nagle); a dead peer is noticed (keepalive)."""
    for level, opt in ((socket.IPPROTO_TCP, socket.TCP_NODELAY), (socket.SOL_SOCKET, socket.SO_KEEPALIVE)):
        try:
            conn.setsockopt(level, opt, 1)
        except OSError:
            pass
    if hasattr(socket, "SIO_KEEPALIVE_VALS"):        # Windows: probe after 10 s quiet, every 3 s
        try:
            conn.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 10000, 3000))
        except OSError:
            pass


class Server:
    def __init__(self, game, srv, log=print, udp=None):
        self.g, self.srv, self.log, self.udp = game, srv, log, udp
        self.clients = []
        self.admin = None                    # a Client; the terminal is always admin too
        self.reserved = {}                   # slot -> name: a player who dropped out mid-match
        self.bots = {s: None for s in BOT_SLOTS}    # bot slot -> team, or None
        self.results = []                    # the table, once the match is over
        self.last_phase = LOBBY
        self.t0 = time.monotonic()
        self.terminal = queue.Queue()
        self.next = None                     # when the next step, frames, city, roster are due
        self.roster = []
        self.idle_s = IDLE_S
        self.udp_last = {}                   # address -> when it was last answered
        try:
            self.srv.setblocking(False)      # accept() never waits for a peer that gave up
        except OSError:
            pass
        if udp is not None and hasattr(socket, "SIO_UDP_CONNRESET"):
            try:                             # Windows: an unreachable asker must not break recvfrom()
                udp.ioctl(socket.SIO_UDP_CONNRESET, False)
            except (OSError, ValueError):
                pass

    def now(self):
        return int((time.monotonic() - self.t0) * 1000)

    # -- who is where --------------------------------------------------------
    def holder(self, slot):
        """The online client flying for this slot, or None."""
        for c in self.clients:
            if c.slot == slot:
                return c
        return None

    def defender_name(self, slot):
        c = self.holder(slot)
        return c.name if c else self.reserved.get(slot)

    def defenders(self, t):
        """(player name or None, number of bots) for station t."""
        return self.defender_name(t), len(self.team_bots(t))

    def defender_text(self, t):
        name, nb = self.defenders(t)
        return (name or "-") + (f" + {nb} bot(s)" if nb else "")

    def broadcast(self, text):
        self.log(text)
        for c in self.clients:
            c.say(text)

    def in_lobby(self):
        return self.g.phase() in (LOBBY, OVER)

    def take_slot(self, c, t):
        if c.slot is not None:
            self.g.lib.arena_set_slot(c.slot, -1, 0)
        c.slot = t
        if t is not None:
            self.g.lib.arena_set_slot(t, t, 0)

    def place(self, c):
        """A newcomer gets the first station no player has, or watches."""
        if not self.in_lobby():
            c.say("a match is on: you are watching.  It is yours to join at the next lobby.")
            return
        for t in range(HUMANS):
            if self.defender_name(t) is None:
                self.take_slot(c, t)
                c.say(f"you fly for {TEAMS[t].upper()}.  Type  team <station>  to move, help for the rest.")
                return
        c.say("all three stations have a player: you are watching.")

    def admin_name(self):
        return self.admin.name if self.admin else "the server terminal"

    # -- connections ---------------------------------------------------------
    def accept(self):
        for _ in range(8):                   # a few at once, then back to the game
            try:
                conn, addr = self.srv.accept()
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:             # the peer gave up between select() and accept()
                self.log(f"accept failed: {e}")
                return
            if len(self.clients) >= MAX_CLIENTS:
                try:
                    conn.sendall(b"the server is full (%d connections) - try again later\r\n" % MAX_CLIENTS)
                except OSError:
                    pass
                conn.close()
                self.log(f"{addr[0]}:{addr[1]} refused: full")
                continue
            conn.setblocking(False)
            _tune_socket(conn)
            c = Client(conn, addr)
            self.clients.append(c)
            self.log(f"{addr[0]}:{addr[1]} connected as {c.name}")
            c.say("")
            c.say("=== SOC3050 project 20 - POWER STATION WARS: Yandex vs Beeline vs Ucell (arena/server.py) ===")
            if self.admin is None:
                self.admin = c
                c.say("you are the ADMINISTRATOR: set the bots (bots <station> 0-2, bots 0-2), then type  start")
            self.place(c)
            c.say("help = the commands and the keys.  Click the picture so the keys go to your drone.")
            for f in self.g.city():
                c.send(frame(f))

    def drop(self, c, why):
        if c not in self.clients:
            return
        self.clients.remove(c)
        try:
            c.conn.close()
        except OSError:
            pass
        if c.slot is not None:
            if self.in_lobby():
                self.g.lib.arena_set_slot(c.slot, -1, 0)
            else:                            # mid-match: the drone waits for them to come back
                self.g.lib.arena_release(c.slot)
                self.reserved[c.slot] = c.name
        self.broadcast(f"{c.name} left ({why})" + ("" if c.slot is None or self.in_lobby() else
                                                    f" - reconnect as {c.name} to fly for {TEAMS[c.slot]} again"))
        if self.admin is c:
            self.admin = self.clients[0] if self.clients else None
            if self.admin:
                self.broadcast(f"{self.admin.name} is the administrator now")

    # -- commands ------------------------------------------------------------
    def command(self, c, text):
        """One typed line, from a client (c) or the terminal (c None)."""
        reply = (c.say if c else self.log)
        words = text.split()
        if not words:
            return
        cmd, arg = words[0].lower(), " ".join(words[1:])
        admin = c is None or c is self.admin

        if cmd in ("help", "?"):
            reply(HELP)
        elif cmd == "who":
            reply(self.who())
        elif cmd == "quiet" and c:
            c.quiet = True
            c.say("quiet: no picture data - type loud to resume")
        elif cmd == "loud" and c:
            c.quiet = False
            c.say("loud: picture data on")
        elif cmd == "name" and c:
            self.rename(c, arg)
        elif cmd == "team" and c:
            t = team_of(arg)
            if t is None:
                c.say("team Yandex, team Beeline or team Ucell")
            elif not self.in_lobby():
                c.say("not during a match")
            elif self.defender_name(t) is not None and self.holder(t) is not c:
                c.say(f"{TEAMS[t]} already has a player: {self.defender_name(t)}")
            else:
                self.take_slot(c, t)
                self.broadcast(f"{c.name} flies for {TEAMS[t].upper()}")
        elif cmd in ("bots", "bot", "unbot", "start", "test", "reset", "kick", "admin"):
            if not admin:
                reply(f"only the administrator ({self.admin_name()}) can do that")
                return
            self.admin_command(c, cmd, arg)
        elif c is None and cmd in ("quit", "exit"):
            raise KeyboardInterrupt
        else:
            reply(f"unknown: {text[:40]!r} - type help")

    def admin_command(self, c, cmd, arg):
        reply = (c.say if c else self.log)
        if cmd in ("bots", "bot", "unbot") and not self.in_lobby():
            reply("bots are set in the lobby, before the match")
            return
        if cmd == "bots":
            words = arg.split()
            t = team_of(words[0]) if len(words) == 2 else None
            try:
                n = int(words[-1]) if words else -1
            except ValueError:
                n = -1
            if not 0 <= n <= BOTS_PER_TEAM or (len(words) == 2 and t is None) or len(words) not in (1, 2):
                reply(f"bots <station> <0-{BOTS_PER_TEAM}>  (bots ucell 2), or  bots <0-{BOTS_PER_TEAM}>  for every station")
                return
            for team in ([t] if t is not None else range(3)):
                self.set_station_bots(team, n)
            self.broadcast(f"bots: {self.bot_text()}")
        elif cmd == "bot":
            t = team_of(arg)
            if t is None:
                reply("bot Yandex, bot Beeline or bot Ucell")
            elif len(self.team_bots(t)) >= BOTS_PER_TEAM:
                reply(f"{TEAMS[t]} already has {BOTS_PER_TEAM} bots, the most a station can have")
            else:
                self.set_station_bots(t, len(self.team_bots(t)) + 1)
                self.broadcast(f"bots: {self.bot_text()}")
        elif cmd == "unbot":
            t = team_of(arg)
            if t is None or not self.team_bots(t):
                reply("unbot <station>: a station that has a bot")
            else:
                self.set_station_bots(t, len(self.team_bots(t)) - 1)
                self.broadcast(f"bots: {self.bot_text()}")
        elif cmd in ("start", "test"):
            if self.g.phase() == OVER:
                self.to_lobby()
            test = cmd == "test"
            r = self.g.lib.arena_start_test() if test else self.g.lib.arena_start()
            if r == -2 and test:
                reply("a test match needs one player at least - nobody flies for any station")
            elif r == -2:
                reply("at least two stations need a defender (a player or a bot) - add a bot: bot <station>, "
                      "or type  test  for a test match on your own")
            elif r < 0:
                reply("a match is already on (reset to stop it)")
            else:
                self.results = []
                lines = [f"{TEAMS[t].upper()}: {self.defender_text(t)}" for t in range(3) if any(self.defenders(t))]
                self.broadcast(("TEST MATCH (every tower a target) STARTS IN 3 s -  " if test else
                                "MATCH STARTS IN 3 s -  ") + "   ".join(lines))
        elif cmd == "reset":
            self.to_lobby()
            self.broadcast("back to the lobby")
        elif cmd == "kick":
            for k in self.clients:
                if k.name.lower() == arg.lower():
                    k.say("the administrator removed you")
                    self.flush(k)
                    self.drop(k, "kicked")
                    return
            reply(f"nobody called {arg[:20]!r}")
        elif cmd == "admin":
            for k in self.clients:
                if k.name.lower() == arg.lower():
                    self.admin = k
                    self.broadcast(f"{k.name} is the administrator now")
                    return
            reply(f"nobody called {arg[:20]!r}")

    def set_bot(self, s, t):
        self.bots[s] = t
        self.g.lib.arena_set_slot(s, -1 if t is None else t, 1)

    def team_bots(self, t):
        return [s for s in BOT_SLOTS if self.bots[s] == t]

    def set_station_bots(self, t, n):
        """Give station t exactly n helper bots (0-2)."""
        mine = self.team_bots(t)
        for s in mine[n:]:
            self.set_bot(s, None)
        for _ in range(n - len(mine)):
            free = [s for s in BOT_SLOTS if self.bots[s] is None]
            self.set_bot(free[0], t)

    def bot_name(self, s):
        t = self.bots[s]
        return f"{TEAMS[t][0]}-bot{self.team_bots(t).index(s) + 1}"

    def bot_text(self):
        n = [len(self.team_bots(t)) for t in range(3)]
        return "none" if not sum(n) else ", ".join(f"{TEAMS[t]} {n[t]}" for t in range(3))

    def who(self):
        rows = [f"{PHASE[self.g.phase()]}; administrator: {self.admin_name()}"]
        for t in range(3):
            off = " (offline)" if t in self.reserved and self.holder(t) is None else ""
            rows.append(f"  {TEAMS[t]:8s} {self.defender_text(t)}{off}")
        watching = [c.name for c in self.clients if c.slot is None]
        if watching:
            rows.append("  watching: " + ", ".join(watching))
        return "\n".join(rows)

    def rename(self, c, arg):
        name = NAME_OK.sub("", arg)[:12]
        if not name:
            c.say("name: Latin letters, digits, _ and - (the station's frames are ASCII)")
            return
        if BOT_LIKE.match(name):
            c.say(f"{name} is a bot's name - pick another")
            return
        if any(k is not c and k.name.lower() == name.lower() for k in self.clients):
            c.say(f"{name} is taken")
            return
        old = c.name
        c.name = name
        # a player coming back mid-match takes their drone back
        for slot, who in list(self.reserved.items()):
            if who.lower() == name.lower() and self.holder(slot) is None:
                if c.slot is not None and c.slot != slot and self.in_lobby():
                    self.g.lib.arena_set_slot(c.slot, -1, 0)
                c.slot = slot
                del self.reserved[slot]
                self.broadcast(f"{name} is back, flying for {TEAMS[slot].upper()}")
                return
        if old != name:
            self.broadcast(f"{old} is now {name}")

    def to_lobby(self):
        self.g.lib.arena_reset()
        for slot in list(self.reserved):          # the ones who never came back
            self.g.lib.arena_set_slot(slot, -1, 0)
        self.reserved.clear()
        for c in self.clients:                    # watchers take any station no player has
            if c.slot is None:
                self.place(c)
        self.results = []

    # -- the match ends: the table -----------------------------------------
    def make_results(self):
        rows = []
        for t in range(3):
            info = self.g.team(t)
            name, nb = self.defenders(t)
            rows.append({"team": t, "place": info["place"], "active": info["active"], "hp": info["hp"],
                         "bots": nb, "kills": info["kills"], "tdmg": info["tdmg"], "human": name or "-"})
        rows.sort(key=lambda r: (r["place"] == 0, r["place"], r["team"]))
        self.results = rows
        out = ["", "=================== POWER STATION WARS - RESULTS ===================",
               f"{'place':6s}{'station':10s}{'HP':>5s}  {'defender':14s}{'bots':>5s}{'kills':>7s}{'station dmg':>13s}"]
        for r in rows:
            place = {1: "1st", 2: "2nd", 3: "3rd"}.get(r["place"], "-")
            hp = f"{r['hp']}" if r["active"] else "-"
            out.append(f"{place:6s}{TEAMS[r['team']]:10s}{hp:>5s}  {r['human'].replace('_', ' '):14s}{r['bots']:>5d}"
                       f"{r['kills']:>7d}{r['tdmg']:>13d}" + ("" if r["active"] else "   (not in play)"))
        win = next((r for r in rows if r["place"] == 1), None)
        out.append(f"WINNER: {TEAMS[win['team']].upper()} - {win['human'].replace('_', ' ')}" if win else "no winner")
        out.append("the administrator types  start  for another match, or  reset  for the lobby")
        self.broadcast("\n".join(out))

    # -- the loop --------------------------------------------------------------
    def roster_frames(self):
        out = []
        for t in range(HUMANS):
            c = self.holder(t)
            name = c.name if c else self.reserved.get(t)
            if name:
                out.append(frame(f"PLR,{t},{t},0,{1 if c else 0},{name}"))
        for s in BOT_SLOTS:
            if self.bots[s] is not None:
                out.append(frame(f"PLR,{s},{self.bots[s]},1,1,{self.bot_name(s)}"))
        watching = sum(1 for c in self.clients if c.slot is None)
        can = sum(1 for t in range(3) if any(self.defenders(t))) >= 2
        out.append(frame(f"LOB,{self.admin_name().replace(' ', '_')},{1 if can else 0},{watching}"))
        for r in self.results:
            out.append(frame(f"RES,{r['place']},{r['team']},{r['active']},{r['hp']},{r['bots']},{r['kills']},"
                             f"{r['tdmg']},{r['human']}"))
        return out

    def handle(self, c, data):
        """Bytes from a client: whole lines are acted on, the rest waits."""
        if not c.rx and re.match(rb"(GET|POST|HEAD|OPTIONS|PUT|CONNECT) ", data):
            self.drop(c, "a web browser, not the station")
            return
        c.rx += data
        now = time.monotonic()
        c.refill(now)
        while True:
            nl = c.rx.find(b"\n")
            if nl < 0:
                if len(c.rx) > MAX_PENDING:
                    self.drop(c, "too much without a newline")
                return
            line = bytes(c.rx[:nl]).strip(b"\r\0 \t")
            del c.rx[:nl + 1]
            if len(line) > MAX_LINE:
                self.drop(c, "a line too long")
                return
            if not line:
                continue
            c.lines -= 1.0
            if c.lines < -LINES_BURST:           # far past the limit: a flood, not a player
                self.drop(c, "flooding")
                return
            if c.lines < 0:
                continue                         # over the limit: dropped quietly
            if line.startswith(b"$KEY,"):
                if c.slot is not None:
                    if self.g.lib.arena_key(c.slot, line, self.now()) == KEY_HELP:
                        c.say(HELP)
                elif line.startswith(b"$KEY,?,1"):
                    c.say(HELP)
            elif line.startswith(b"$"):
                pass                             # $MIRROR, the heartbeat: there is no OLED here
            else:
                c.cmds -= 1.0
                if c.cmds < 0:
                    if c.cmds > -1.0:            # said once, not once a line
                        c.say("slow down - one command at a time")
                    continue
                self.command(c, line.decode("ascii", "replace").strip())

    def answer(self):
        """Stations looking for a game on the network (station.py --join)."""
        for _ in range(16):
            try:
                data, addr = self.udp.recvfrom(512)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return
            if data.strip() != FIND_ASK:
                continue                         # not ours: ignored
            now = time.monotonic()
            if now - self.udp_last.get(addr, -9.0) < UDP_GAP_S:
                continue
            self.udp_last[addr] = now
            if len(self.udp_last) > 256:
                self.udp_last = {a: t for a, t in self.udp_last.items() if now - t < 5.0}
            players = sum(1 for c in self.clients if c.slot is not None)
            reply = b"%s,%d,%d,%d" % (FIND_ANSWER, self.srv.getsockname()[1], players, self.g.phase())
            try:
                self.udp.sendto(reply, addr)
            except OSError:
                pass

    def flush(self, c):
        if not c.out:
            return True
        try:
            n = c.conn.send(memoryview(c.out)[:SEND_CHUNK])
            del c.out[:n]
        except (BlockingIOError, InterruptedError):
            pass
        except OSError as e:
            self.drop(c, e.__class__.__name__)
            return False
        if len(c.out) > MAX_OUT:
            self.drop(c, "not reading")
            return False
        return True

    def run(self):
        while True:
            self.tick(wait=True)

    def _readable(self, socks, timeout):
        try:
            return select.select(socks, [], [], timeout)[0]
        except (OSError, ValueError):
            # a socket closed under us: find it, drop it, carry on
            for c in list(self.clients):
                try:
                    select.select([c.conn], [], [], 0)
                except (OSError, ValueError):
                    self.drop(c, "socket error")
            return []

    def tick(self, wait=False):
        """One pass: commands, sockets, the game's steps, the frames out."""
        if self.next is None:
            now = self.now()
            self.next = {"step": now, "tel": now, "city": now + CITY_MS, "roster": now, "idle": now + 250}
        nx = self.next
        for text in iter_queue(self.terminal):
            try:
                self.command(None, text)
            except KeyboardInterrupt:
                raise
            except Exception as e:  # noqa: BLE001 - a typo must not stop the game
                self.log(f"command failed: {e!r}")
        socks = [self.srv] + [c.conn for c in self.clients] + ([self.udp] if self.udp else [])
        timeout = max(0.0, min(nx["step"], nx["tel"]) - self.now()) / 1000.0 if wait else 0.0
        readable = self._readable(socks, min(timeout, 0.02))
        if self.srv in readable:
            self.accept()
        if self.udp is not None and self.udp in readable:
            self.answer()
        for c in list(self.clients):
            if c.conn not in readable:
                continue
            try:
                data = c.conn.recv(8192)
            except (BlockingIOError, InterruptedError):
                continue
            except OSError as e:
                self.drop(c, e.__class__.__name__)
                continue
            if not data:
                self.drop(c, "closed")
                continue
            c.seen = time.monotonic()
            try:
                self.handle(c, data)
            except Exception as e:  # noqa: BLE001 - one bad client must not stop the game
                self.log(f"{c.name}: {e!r}")
                self.drop(c, "error")

        now = self.now()
        for _ in range(10):                      # catch up, never spiral
            if now < nx["step"]:
                break
            self.g.lib.arena_step(STEP_MS, nx["step"])
            nx["step"] += STEP_MS
        if now >= nx["step"]:
            nx["step"] = now + STEP_MS
        ph = self.g.phase()
        if ph != self.last_phase:
            if ph == PLAY:
                self.broadcast("GO!")
            elif ph == OVER:
                self.make_results()
            self.last_phase = ph

        if now >= nx["idle"]:                    # connections that went silent
            t = time.monotonic()
            for c in list(self.clients):
                if t - c.seen > self.idle_s:
                    self.drop(c, f"nothing heard for {self.idle_s:.0f} s")
            nx["idle"] = now + 250
        if now >= nx["roster"]:
            self.roster = self.roster_frames()
            nx["roster"] = now + ROSTER_MS
        if now >= nx["tel"]:
            cycle = b"".join(self.roster) + b"".join(frame(f) for f in self.g.telemetry())
            for c in self.clients:
                if c.quiet:
                    continue
                if len(c.out) > SLOW_OUT:        # behind: skip this picture, it is stale anyway
                    c.skipped += 1
                    continue
                admin = 1 if c is self.admin else 0
                slot = SPECTATOR if c.slot is None else c.slot
                c.send(frame(f"YOU,{slot},{admin},{c.name}") + cycle)
            nx["tel"] = max(nx["tel"] + TEL_MS, now)
        if now >= nx["city"]:
            city = b"".join(frame(f) for f in self.g.city())
            for c in self.clients:
                if not c.quiet and len(c.out) <= SLOW_OUT:
                    c.send(city)
            nx["city"] = now + CITY_MS
        for c in list(self.clients):
            self.flush(c)


def iter_queue(q):
    while True:
        try:
            yield q.get_nowait()
        except queue.Empty:
            return


def lan_addresses():
    found = set()
    try:
        for a in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not a.startswith("127."):
                found.add(a)
    except OSError:
        pass
    try:                                         # the address the default route uses
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))         # nothing is sent: UDP connect only picks a route
        found.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(a for a in found if not a.startswith("127."))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=4100, help="TCP port (default 4100)")
    ap.add_argument("--host", default="0.0.0.0", help="address to listen on (default: every network)")
    ap.add_argument("--bots", default="0", help="bots in the first lobby: 2 (every station) or 1,0,2 "
                                                "(Yandex, Beeline, Ucell), 0-2 each")
    ap.add_argument("--seed", type=int, default=0x2026, help="the game's random seed")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)     # the log shows at once, even through a pipe
    except AttributeError:
        pass
    try:
        counts = [int(x) for x in args.bots.split(",")]
    except ValueError:
        counts = []
    if len(counts) == 1:
        counts *= 3
    if len(counts) != 3 or not all(0 <= n <= BOTS_PER_TEAM for n in counts):
        sys.exit(f"--bots: one number 0-{BOTS_PER_TEAM}, or three like 1,0,2")

    game = Game(args.seed)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)   # a 2nd server fails loudly
    else:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((args.host, args.port))
    except OSError as e:
        sys.exit(f"cannot use TCP port {args.port}: {e}\n"
                 f"Is another server.py already running?  Close it, or start this one with --port {args.port + 1} "
                 f"(players then use  --join <address>:{args.port + 1}).")
    srv.listen(16)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:                                           # answers station.py --join
        udp.bind((args.host, args.port))
        udp.setblocking(False)
    except OSError as e:
        print(f"(no LAN discovery: UDP port {args.port}: {e}; players use --join <this PC's address>)")
        udp = None
    server = Server(game, srv, udp=udp)
    for t, n in enumerate(counts):
        server.set_station_bots(t, n)

    print(f"POWER STATION WARS is up on port {args.port}.  Each player runs:")
    print("    python tools/station/station.py --join --name <their name>          (finds this server)")
    for a in lan_addresses() or ["<this-pc's-address>"]:
        print(f"    python tools/station/station.py --join {a} --name <their name>")
    print("Windows may ask to let Python through the firewall: allow it (private networks).")
    print(f"bots: {server.bot_text()}.  This terminal is the administrator too:")
    print("    bots <station> 0-2, bots 0-2, bot/unbot <station>, start, reset, who, help; Ctrl+C stops.")
    print("    With no players at all, set bots on two or more stations and  start : the bots play each other.")

    def read_terminal():
        try:
            for line in sys.stdin:
                server.terminal.put(line.strip())
        except (OSError, ValueError):
            pass
    threading.Thread(target=read_terminal, daemon=True).start()
    try:
        server.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
