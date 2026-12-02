#!/usr/bin/env python3
"""
station.py - the ground station: the board's screen, keyboard and telemetry,
on the PC.

    uv run tools/station/station.py                         Wokwi in VS Code (the default port)
    uv run tools/station/station.py --port COM5             a real Nucleo on USB
    uv run tools/station/station.py --port socket://localhost:4001   tools/station/fakeboard.py
    uv run tools/station/station.py --host
                                     project 20 on the board (Wokwi): this PC is player 1,
                                     and two more laptops on the network may join (class Relay)
    uv run tools/station/station.py --join --name Aziz
                                     project 20's 2nd or 3rd player: finds the host (a station
                                     --host, or arena/server.py) on the local network
    uv run tools/station/station.py --join 192.168.1.20 --name Aziz      ... or names it

One window, three parts:

  the OLED      the board's 128 x 64 panel, drawn large.  The board sends it
                as $FB frames (_lib/mirror.c) while the station asks, with a
                $MIRROR,1 every second.  A view whose picture matters more
                than the OLED (layout = "view": the drone, the robots) gets the
                whole left side, and the OLED moves to a small panel at the top
                right.
  the view      the lesson's own picture of its telemetry, at the PC's
                resolution - an artificial horizon, a map, a pendulum.  Chosen
                by the first $ frame that a view in views/ claims; the generic
                strip chart (views/plot.py) otherwise.
  the console   every line the board prints, and a command line for its shell.

Click the OLED or the view and the KEYBOARD belongs to the board: arrows are
the stick, a / b / p / s the buttons, 1-5 the knob, - and + whatever the lesson
says.  Each key is sent as $KEY,<key>,1 when pressed and $KEY,<key>,0 when
released - which a terminal cannot do - so a held key is simply held.  A held
key's down frame is repeated every 200 ms; if the window loses the keyboard,
every held key is released.  Every press and release also goes out a second
time KEY_AGAIN_MS later: Wokwi's simulated UART can lose a received byte when
its slow CPU is late to read it (measured 2026-12-01: about 1 key line in 40,
as `unknown: KEY,w,1*1`), and a lost release held the key for up to 600 ms.
The board side is _lib/kbd.c (project 20: arena.c's arena_key).

Wokwi: the lesson's wokwi.toml must carry  rfc2217ServerPort = 4000  (all of
12-19 do).  Start the simulation first, or start this first - it keeps
retrying.  Python and pyserial come from the course's uv environment: run
uv sync once at the repository root, then  uv run tools/station/station.py.
"""

import argparse
import os
import queue
import select
import socket
import sys
import threading
import time
import tkinter as tk
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    import serial  # pyserial, from the uv environment (pyproject.toml)
except ImportError:
    sys.exit("pyserial is missing: run  uv sync  at the repository root, then\n"
             "start the station with  uv run tools/station/station.py")

import views  # noqa: E402
from views.base import BG, DIM, FG, FONT  # noqa: E402

ACCENT = "#ffb454"
OLED_ON, OLED_OFF = "#9fe8ff", "#05080b"
HOLDABLE = {"UP", "DOWN", "LEFT", "RIGHT", "a", "b", "p", "s"}
KEY_CHARS = set("abps12345-+=?")
ARROWS = {"Up": "UP", "Down": "DOWN", "Left": "LEFT", "Right": "RIGHT"}
REPEAT_MS = 200
KEY_AGAIN_MS = 60                   # every press and release is sent a second time (see the top)
GAME_PORT = 4100         # project 20's multiplayer server: TCP for the game, UDP to be found
FIND_ASK, FIND_ANSWER = b"POWERSTATIONWARS?", b"POWERSTATIONWARS!"
SMALL_SCALE = 3          # OLED pixels per board pixel when the view comes first


def checksum(body):
    x = 0
    for b in body.encode("ascii", "replace"):
        x ^= b
    return x


def make_frame(body):
    return f"${body}*{checksum(body):02X}"


def parse_frame(line):
    """'$NAME,a,b*CS' -> ['NAME', 'a', 'b'], or None if it is not a valid frame."""
    if not line.startswith("$") or "*" not in line:
        return None
    body, cs = line[1:].rsplit("*", 1)
    try:
        if int(cs[:2], 16) != checksum(body):
            return None
    except ValueError:
        return None
    return body.split(",")


def _local_ipv4():
    found = set()
    try:
        found.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    try:                                    # the address the default route uses (nothing is sent)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        found.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return [a for a in found if not a.startswith("127.")]


def find_server(timeout=1.5, hosts=None, port=GAME_PORT, pump=None):
    """Ask the local network for project 20's game server (arena/server.py):
    a UDP broadcast it answers with its TCP port.  'socket://ip:port', or None.
    `pump` is called while waiting - the tests run the server in this thread."""
    if hosts is None:                       # everyone, each subnet's broadcast, and this PC
        hosts = ["255.255.255.255", "127.0.0.1"] + \
                [".".join(a.split(".")[:3] + ["255"]) for a in _local_ipv4()]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.05)
        for h in hosts:
            try:
                s.sendto(FIND_ASK, (h, port))
            except OSError:
                pass
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pump:
                pump()
            try:
                data, addr = s.recvfrom(256)
            except OSError:                 # a timeout, or Windows reporting an unreachable port
                continue
            if data.startswith(FIND_ANSWER + b","):
                try:
                    return f"socket://{addr[0]}:{int(data.split(b',')[1])}"
                except ValueError:
                    continue
    finally:
        s.close()
    return None


class Link:
    """The serial port, on its own thread: lines in through a queue, bytes out."""

    def __init__(self, url, baud):
        self.url, self.baud = url, baud
        self.finding = url == "find"        # --join with no address: find it again if it moves
        self.port = None
        self.lines = queue.Queue()
        self.lock = threading.Lock()
        self.rx_bytes = 0
        self.state = "connecting"
        self.tap = None                     # --host: the relay sees every line too (Relay.board_line)
        self.connects = 0                   # how many times the link has come up
        threading.Thread(target=self._run, daemon=True).start()

    def _find(self):
        while self.url == "find":           # --join with no address: ask the network
            self.state = "looking for a game server on the network (--join) ..."
            url = find_server()
            if url:
                self.url = url
                self.lines.put(("info", f"found a game server: {url}"))

    def _run(self):
        buf = b""
        fails = 0
        self._find()
        while True:
            if self.port is None:
                try:
                    # write_timeout: a stalled server must never freeze the window (writes come from Tk).
                    # But pyserial's rfc2217:// (Wokwi) raises NotImplementedError for it - and the
                    # station then retried forever, "waiting for rfc2217://localhost:4000".
                    extra = {} if self.url.startswith("rfc2217://") else {"write_timeout": 0.2}
                    self.port = serial.serial_for_url(self.url, baudrate=self.baud, timeout=0.05, **extra)
                    sock = getattr(self.port, "_socket", None)
                    if sock is not None:            # socket://: keys go at once, a dead link is noticed
                        for level, opt in ((socket.IPPROTO_TCP, socket.TCP_NODELAY),
                                           (socket.SOL_SOCKET, socket.SO_KEEPALIVE)):
                            try:
                                sock.setsockopt(level, opt, 1)
                            except OSError:
                                pass
                    self.state = "connected"
                    fails = 0
                    buf = b""
                    self.connects += 1
                    self.lines.put(("info", f"connected to {self.url}"))
                except Exception as e:  # noqa: BLE001 - any failure means "try again"
                    self.state = f"waiting for {self.url} ({type(e).__name__})"
                    fails += 1
                    if self.finding and fails >= 3:  # the server we found has gone: look again
                        self.lines.put(("info", f"{self.url} does not answer - looking for the game server again"))
                        self.url, fails = "find", 0
                        self._find()
                        continue
                    time.sleep(1.0)
                    continue
            try:
                sock = getattr(self.port, "_socket", None)
                if sock is not None:
                    # socket:// (the game server): wait for data, then take all there is.
                    # pyserial's read() here came back with a few bytes at a time, tens
                    # of thousands of times a second, and starved the window's thread.
                    ready = select.select([sock], [], [], 0.1)[0]
                    data = sock.recv(65536) if ready else b""
                    if ready and not data:
                        raise ConnectionError("closed by the server")
                    if 0 < len(data) < 64:
                        # Wokwi sends ~1 byte a packet: 2 000+ wake-ups a second, each
                        # taking the GIL from the drawing.  3 ms lets ~35 bytes gather.
                        time.sleep(0.003)
                else:
                    data = self.port.read(self.port.in_waiting or 1)
            except Exception as e:  # noqa: BLE001
                self.lines.put(("info", f"link lost: {e}"))
                self._drop()
                continue
            if not data:
                continue
            self.rx_bytes += len(data)
            buf += data
            if len(buf) > 65536 and b"\n" not in buf:     # not a line-based peer: do not hoard it
                buf = b""
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                text = raw.decode("ascii", "replace").rstrip("\r")
                self.lines.put(("line", text))
                tap = self.tap
                if tap is not None:
                    try:
                        tap(text)
                    except Exception as e:  # noqa: BLE001 - the relay must never stop the link
                        self.lines.put(("info", f"relay error: {e!r}"))

    def _drop(self):
        try:
            self.port.close()
        except Exception:  # noqa: BLE001
            pass
        self.port = None
        self.state = "reconnecting"
        time.sleep(1.0)

    def write(self, text):
        with self.lock:
            if self.port is None:
                return False
            try:
                self.port.write(text.encode("ascii", "replace"))
                return True
            except Exception:  # noqa: BLE001
                return False


class Relay:
    """--host: project 20's board, shared with two more laptops.

    The board (in Wokwi, through this station's Link) runs Power Station Wars
    for three players.  Player 0 is this station.  Players 1 and 2 are
    stations on other PCs that run  station.py --join : each finds this one on
    the LAN (the UDP question arena/server.py used to answer) and connects
    over TCP.  The first two connections play; later ones watch.

      board -> player p   every line the board prints, except that $PLY,p
                          (who player p is) becomes their $YOU, and other
                          $PLY lines are dropped.  A watcher gets $YOU,255.
      player p -> board   every line, with "@p " in front (app.h) - keys,
                          commands, and the heartbeat, which keeps player p
                          in the game even if the board was restarted.
      join / leave        "@p join" when they connect, "@p leave" when they go;
                          a watcher then takes the free place.

    The map (CITY, TWP, PKP) is kept here and sent to a client the moment
    it connects: in a match the board sends only one map frame a cycle (its
    CPU is the narrow part in Wokwi), so the whole city would take ~10 s.

    One thread, select() over the sockets.  The board's serial line is the
    narrow part (~11 KB/s), so player 1's lines are rate-limited before they
    reach it, and a client that stops reading is skipped, then dropped."""

    MAX_CLIENTS = 6
    PLAYERS = (1, 2)                       # the board's players besides this station (app.h APP_PLAYERS 3)
    LINES_PER_S, BURST = 40.0, 80.0         # into the board's 64-byte receive queue: keep it gentle
    MAX_LINE, SLOW, MAX_OUT, IDLE_S = 200, 256 * 1024, 1024 * 1024, 20.0

    def __init__(self, link, port, log):
        self.link, self.port, self.log = link, port, log
        self.lock = threading.Lock()
        self.clients = []                  # dicts: sock, rx, out, p (1, 2, or 0: watching), seen, tokens, t, name, sent_join
        self.phase = 0
        self.map = {}                      # (frame name, index) -> the board's line, as sent
        self.ply = {}                      # p -> the board's last $PLY fields (a newcomer's $YOU at once)
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("0.0.0.0", port))       # raises if another server holds the port
        self.srv.listen(8)
        self.srv.setblocking(False)
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.udp.bind(("0.0.0.0", port))
            self.udp.setblocking(False)
            if hasattr(socket, "SIO_UDP_CONNRESET"):
                self.udp.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (OSError, ValueError) as e:
            log(f"(no LAN discovery on UDP {port}: {e} - the other PC uses --join <this PC's address>)")
            self.udp = None
        link.tap = self.board_line
        threading.Thread(target=self._run, daemon=True).start()

    # -- from the board (the Link's thread) --------------------------------------
    def board_line(self, text):
        if text.startswith(("$CITY,", "$TWP,", "$PKP,")):
            self._keep_map(text)
        if text.startswith("$PLY,") or text.startswith("$ARN,"):
            f = parse_frame(text)
            if f and f[0] == "ARN" and len(f) > 2:
                try:
                    self.phase = int(f[2])
                except ValueError:
                    pass
                f = None
            if f and f[0] == "PLY" and len(f) >= 5:
                self._roster(f)
                return
        data = (text + "\r\n").encode("ascii", "replace")
        with self.lock:
            for c in self.clients:
                if len(c["out"]) < self.SLOW or not text.startswith("$"):
                    c["out"] += data

    def _keep_map(self, text):
        f = parse_frame(text)
        if not f or len(f) < 3:
            return
        with self.lock:
            self.map[(f[0], f[1])] = text
            if f[0] == "CITY":                  # CITY,i,n,...: buildings n and up are gone
                try:
                    n = int(f[2])
                    for k in [k for k in self.map if k[0] == "CITY" and int(k[1]) >= n]:
                        del self.map[k]
                except ValueError:
                    pass

    def _roster(self, f):
        """$PLY,p,slot,online,name -> each client's own $YOU."""
        p, slot, name = f[1], f[2], f[4]
        with self.lock:
            self.ply[p] = f
            for c in self.clients:
                if c["p"] and p == str(c["p"]):
                    c["out"] += (make_frame(f"YOU,{slot},0,{name}") + "\r\n").encode()
                    want = c["name"]
                    if want and name.lower() != want.lower() and time.monotonic() - c["sent_join"] > 3.0:
                        c["sent_join"] = time.monotonic()      # the board forgot them (restarted): again
                        self.link.write(f"@{c['p']} join {want}\r\n")
                elif not c["p"] and p == "0":
                    c["out"] += (make_frame("YOU,255,0,watching") + "\r\n").encode()

    # -- the sockets -------------------------------------------------------------
    def _run(self):
        while True:
            try:
                self._tick()
            except Exception as e:  # noqa: BLE001 - one bad client must not stop the relay
                self.log(f"relay: {e!r}")
                time.sleep(0.1)

    def _tick(self):
        with self.lock:
            socks = [c["sock"] for c in self.clients]
            writers = [c["sock"] for c in self.clients if c["out"]]
        ins = [self.srv] + socks + ([self.udp] if self.udp else [])
        # 5 ms, not 20: a cycle the board sent while this waited went out up to 20 ms late
        r, w, _ = select.select(ins, writers, [], 0.005)
        if self.srv in r:
            self._accept()
        if self.udp is not None and self.udp in r:
            self._answer()
        now = time.monotonic()
        for c in list(self.clients):
            if c["sock"] in r:
                try:
                    data = c["sock"].recv(8192)
                except (BlockingIOError, InterruptedError):
                    data = None
                except OSError as e:
                    self._drop(c, e.__class__.__name__)
                    continue
                if data == b"":
                    self._drop(c, "closed")
                    continue
                if data:
                    c["seen"] = now
                    self._lines(c, data)
            if c in self.clients and c["sock"] in w:
                with self.lock:
                    chunk = bytes(c["out"][:65536])
                try:
                    n = c["sock"].send(chunk)
                    with self.lock:
                        del c["out"][:n]
                except (BlockingIOError, InterruptedError):
                    pass
                except OSError as e:
                    self._drop(c, e.__class__.__name__)
                    continue
            if c in self.clients and (len(c["out"]) > self.MAX_OUT or now - c["seen"] > self.IDLE_S):
                self._drop(c, "not reading" if len(c["out"]) > self.MAX_OUT else "silent for 20 s")

    def _accept(self):
        try:
            sock, addr = self.srv.accept()
        except OSError:
            return
        if len(self.clients) >= self.MAX_CLIENTS:
            try:
                sock.sendall(b"this game is full - try again later\r\n")
            except OSError:
                pass
            sock.close()
            return
        sock.setblocking(False)
        for level, opt in ((socket.IPPROTO_TCP, socket.TCP_NODELAY), (socket.SOL_SOCKET, socket.SO_KEEPALIVE)):
            try:
                sock.setsockopt(level, opt, 1)
            except OSError:
                pass
        with self.lock:
            pn = self._free_place()
        is_player = pn > 0
        c = {"sock": sock, "addr": addr, "rx": b"", "out": bytearray(), "p": pn,
             "seen": time.monotonic(), "tokens": self.BURST, "t": time.monotonic(), "name": "", "sent_join": 0.0}
        greet = ("=== Power Station Wars - on the board, hosted by this PC's station (station.py --host) ===\r\n"
                 + (f"you are PLAYER {pn + 1}.  Type  help  for the commands; click the picture so the keys fly your drone.\r\n"
                    if is_player else "three players are in already: you are WATCHING.\r\n"))
        c["out"] += greet.encode()
        with self.lock:
            for line in self.map.values():     # the whole city at once (see the class notes)
                c["out"] += (line + "\r\n").encode("ascii", "replace")
            if not is_player and "0" in self.ply:      # the board repeats PLY only every 2 s
                c["out"] += (make_frame("YOU,255,0,watching") + "\r\n").encode()
            self.clients.append(c)
        self.log(f"{addr[0]} connected - {f'player {pn + 1}' if is_player else 'watching'}")
        if is_player:
            self.link.write(f"@{pn} join\r\n")

    def _free_place(self):
        """The first of the board's places 1, 2 no client holds; 0 if both are taken."""
        taken = {c["p"] for c in self.clients}
        return next((p for p in self.PLAYERS if p not in taken), 0)

    def _drop(self, c, why):
        with self.lock:
            if c not in self.clients:
                return
            self.clients.remove(c)
        try:
            c["sock"].close()
        except OSError:
            pass
        self.log(f"{c['addr'][0]} left ({why})")
        if c["p"]:
            self.link.write(f"@{c['p']} leave\r\n")
            with self.lock:                    # a watcher, if any, takes the place
                nxt = next((k for k in self.clients if not k["p"]), None)
                if nxt:
                    nxt["p"] = c["p"]
            if nxt:
                self.link.write(f"@{nxt['p']} join {nxt['name']}".rstrip() + "\r\n")
                nxt["out"] += f"you are PLAYER {nxt['p'] + 1} now.\r\n".encode()

    def _lines(self, c, data):
        if not c["rx"] and data[:5] in (b"GET /", b"POST ", b"HEAD "):
            self._drop(c, "a web browser, not the station")
            return
        c["rx"] += data
        if len(c["rx"]) > 4096 and b"\n" not in c["rx"]:
            self._drop(c, "too much without a newline")
            return
        now = time.monotonic()
        c["tokens"] = min(self.BURST, c["tokens"] + (now - c["t"]) * self.LINES_PER_S)
        c["t"] = now
        while b"\n" in c["rx"]:
            raw, c["rx"] = c["rx"].split(b"\n", 1)
            line = raw.strip(b"\r\0 \t").decode("ascii", "replace")
            if not line or len(line) > self.MAX_LINE:
                continue
            if not c["p"]:
                if not line.startswith("$"):
                    c["out"] += b"watching: only the three players can type to the board\r\n"
                continue
            c["tokens"] -= 1.0
            if c["tokens"] < 0:
                continue                        # over the limit: dropped quietly
            if line.lower().startswith("name "):
                c["name"] = line[5:].strip()[:12]
            if line.startswith("$MIRROR"):      # the heartbeat: once a second is plenty
                if now - c.get("hb", 0.0) < 0.9:
                    continue
                c["hb"] = now
            self.link.write(f"@{c['p']} {line}\r\n")

    def _answer(self):
        for _ in range(16):
            try:
                data, addr = self.udp.recvfrom(512)
            except OSError:
                return
            if data.strip() != FIND_ASK:
                continue
            players = 1 + sum(1 for c in self.clients if c["p"])
            try:
                self.udp.sendto(b"%s,%d,%d,%d" % (FIND_ANSWER, self.port, players, self.phase), addr)
            except OSError:
                pass


def lan_addresses():
    return sorted(_local_ipv4())


class Oled:
    """The board's framebuffer as the $FB frames have drawn it: 8 pages x 128
    columns, a byte per column of 8 pixels, bit 0 on top (lesson 12 slide 3)."""

    def __init__(self):
        self.fb = [bytearray(128) for _ in range(8)]
        self.segments = 0
        self.dirty = True

    def apply(self, f):
        try:
            page, col, hexs = int(f[0]), int(f[1]), f[2]
            data = bytes.fromhex(hexs)
        except (ValueError, IndexError):
            return
        if 0 <= page < 8 and 0 <= col and col + len(data) <= 128:
            self.fb[page][col:col + len(data)] = data
            self.segments += 1
            self.dirty = True

    def rows(self):
        """The picture as Tk PhotoImage.put() data: 64 rows of 128 colours."""
        out = []
        for y in range(64):
            page, bit = self.fb[y >> 3], 1 << (y & 7)
            out.append("{" + " ".join(OLED_ON if page[x] & bit else OLED_OFF for x in range(128)) + "}")
        return " ".join(out)


def _fine_timer(on):
    """Windows wakes Tk's after() timers on a 15.6 ms tick unless a program asks
    for finer: then a frame due in 12 ms comes after 31, and 50 fps becomes 32.
    Games ask for 1 ms (winmm timeBeginPeriod) while they run; so does this."""
    if os.name != "nt":
        return
    try:
        import ctypes
        winmm = ctypes.WinDLL("winmm")
        (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)
    except (OSError, AttributeError):
        pass


class Station:
    def __init__(self, root, args):
        self.root, self.args = root, args
        _fine_timer(True)
        self.link = Link(args.port, args.baud)
        self.oled = Oled()
        self.view = None
        self.forced = args.view
        self.held = {}                 # key -> time it was pressed
        self.release_pending = {}      # key -> after() id (X11 auto-repeat sends up+down pairs)
        self.seen = {}                 # frame name -> deque of recent arrival times, for the console filter
        self.status_text = ""
        self.frames_in = 0
        self.view_fed = 0.0            # when the current view last got one of its own frames
        self.rate_t, self.rate_bytes, self.rate_frames, self.rate_segs = time.monotonic(), 0, 0, 0
        self.rate_text = ""
        self.history, self.hist_i = [], 0

        root.title("SOC3050 station")
        root.configure(bg=BG)
        if args.geometry:
            root.geometry(args.geometry)
        else:                                     # a classroom projector: use all of it
            root.geometry("1400x860")
            try:
                root.state("zoomed")              # maximised (Windows; not every platform)
            except tk.TclError:
                pass

        s = args.scale
        left = tk.Frame(root, bg=BG)
        left.grid(row=0, column=0, sticky="nsew")
        right = tk.Frame(root, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        root.columnconfigure(0, weight=3)
        root.columnconfigure(1, weight=2)
        root.rowconfigure(0, weight=1)

        # Two places for the OLED: large above the view (layout "oled", lesson 12,
        # where the game IS the OLED), or small above the console (layout
        # "view", where the lesson's own picture should have the space).
        self.oled_img = tk.PhotoImage(width=128, height=64)
        self.oled_big = self.oled_img
        self.oled_slots = {}
        for where, parent, scale in (("oled", left, s), ("view", right, max(1, min(s, SMALL_SCALE)))):
            cv = tk.Canvas(parent, width=128 * scale, height=64 * scale, bg=OLED_OFF, highlightthickness=3,
                           highlightbackground=BG, highlightcolor=ACCENT, takefocus=1)
            item = cv.create_image(3, 3, anchor="nw", image=self.oled_img)
            self.oled_slots[where] = (cv, item, scale)
        self.layout = "oled"
        self.oled_canvas, self.oled_item, self.oled_scale = self.oled_slots["oled"]
        self.oled_canvas.pack(side="top", padx=8, pady=(8, 4))

        self.view_title = tk.Label(left, text="", bg=BG, fg=FG, font=FONT, anchor="w")
        self.view_title.pack(side="top", fill="x", padx=10)
        self.view_canvas = tk.Canvas(left, bg=BG, highlightthickness=3, highlightbackground=BG,
                                     highlightcolor=ACCENT, takefocus=1)
        self.view_canvas.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 8))
        self.view_canvas.bind("<Configure>", lambda e: self.view and self.view.resize(e.width, e.height))

        self.status = tk.Label(right, text="", bg=BG, fg=DIM, font=FONT, anchor="w", justify="left")
        self.status.pack(side="top", fill="x", padx=6, pady=(8, 2))
        opts = tk.Frame(right, bg=BG)
        opts.pack(side="top", fill="x", padx=6)
        self.show_tel = tk.BooleanVar(value=False)
        self.mirror_on = tk.BooleanVar(value=True)
        for text, var in (("show telemetry lines", self.show_tel), ("mirror the OLED", self.mirror_on)):
            tk.Checkbutton(opts, text=text, variable=var, bg=BG, fg=FG, selectcolor=BG, activebackground=BG,
                           activeforeground=FG, font=FONT).pack(side="left")
        self.console = tk.Text(right, bg="#0b0e11", fg=FG, insertbackground=FG, font=FONT, wrap="none",
                               state="disabled", height=10)
        self.console.pack(side="top", fill="both", expand=True, padx=6)
        self.console.tag_configure("info", foreground=ACCENT)
        self.console.tag_configure("me", foreground="#9ad36a")
        self.console.tag_configure("frame", foreground=DIM)
        self.entry = tk.Entry(right, bg="#0b0e11", fg=FG, insertbackground=FG, font=FONT)
        self.entry.pack(side="top", fill="x", padx=6, pady=(4, 8))
        self.entry.bind("<Return>", self._send_entry)
        self.entry.bind("<Up>", lambda e: self._hist(-1))
        self.entry.bind("<Down>", lambda e: self._hist(1))

        for w in (self.oled_slots["oled"][0], self.oled_slots["view"][0], self.view_canvas):
            w.bind("<Button-1>", lambda e, w=w: w.focus_set(), add="+")
            w.bind("<KeyPress>", self._key_down)
            w.bind("<KeyRelease>", self._key_up)
            w.bind("<FocusOut>", self._release_all)

        if self.forced:
            self._set_view(views.all_views()[self.forced])
        else:
            self._set_view(views.all_views()["plot"])
        self.oled_canvas.focus_set()
        self._say("info", "click the OLED or the picture: the keyboard then drives the board. "
                          "Type shell commands in the box below.")
        self.relay = None
        if args.host is not None:
            self._start_relay(args.host)
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.after(15, self._poll)
        root.after(33, self._redraw)
        root.after(REPEAT_MS, self._repeat)
        root.after(200, self._heartbeat)
        if args.snapshot:
            root.after(int(args.after * 1000), self._snapshot)

    # ---- views ----------------------------------------------------------
    def _set_view(self, cls):
        self.view_canvas.unbind("<Button-1>")
        self.view_canvas.bind("<Button-1>", lambda e: self.view_canvas.focus_set())
        self._place_oled(getattr(cls, "layout", "oled"))
        if self.view is not None:
            self.view.close()
        self.view = cls(self.view_canvas, self)
        self.view.resize(max(self.view_canvas.winfo_width(), 200), max(self.view_canvas.winfo_height(), 200))
        self.view_title.config(text=f"{cls.title}   -   {cls.help}")

    def _place_oled(self, layout):
        """Move the OLED to the slot this view's layout asks for."""
        if layout not in self.oled_slots or layout == self.layout:
            return
        had_focus = self.root.focus_get() is self.oled_canvas
        self.oled_canvas.pack_forget()
        self.layout = layout
        self.oled_canvas, self.oled_item, self.oled_scale = self.oled_slots[layout]
        if layout == "oled":
            self.oled_canvas.pack(side="top", padx=8, pady=(8, 4), before=self.view_title)
        else:
            self.oled_canvas.pack(side="top", padx=6, pady=(8, 2), before=self.status)
        self.oled.dirty = True                     # redraw it at the new size
        # A view that comes first also gets three quarters of the width.
        self.root.columnconfigure(0, weight=3)
        self.root.columnconfigure(1, weight=1 if layout == "view" else 2)
        (self.oled_canvas if had_focus else self.view_canvas).focus_set()

    # ---- --host: share the board with two more laptops ----------------------
    def _start_relay(self, port):
        log = lambda text: self.link.lines.put(("info", f"[host] {text}"))  # noqa: E731 - any thread
        try:
            self.relay = Relay(self.link, port, log)
        except OSError as e:
            self._say("info", f"--host: cannot use TCP port {port}: {e}.  Is arena/server.py or another "
                              f"station --host running?  The board still plays here, for player 1 only.")
            return
        self._say("info", f"--host: players 2 and 3 each run, on another PC on this network:")
        self._say("info", r"    projects2026_arm\20_Drone_Shooting_Range\join_game.bat <their name>")
        self._say("info", f"    (or: uv run tools/station/station.py --join --name <their name>)")
        for a in lan_addresses() or ["<this PC's address>"]:
            self._say("info", f"    (or, if the network blocks finding it:  --join {a}:{port})")
        self._say("info", "Windows may ask to let Python through the firewall: allow it (private networks).")

    def _you(self, f):
        """$PLY,p,slot,online,name from the board: player 0's is this station's $YOU.
        (Through --join the host's relay has already made player 1's $YOU.)"""
        if len(f) >= 5 and f[1] == "0" and self.args.join is None and self.view is not None:
            self.view.frame("YOU", [f[2], "1", f[4]], time.monotonic())

    # ---- what the board sent ---------------------------------------------
    def _poll(self):
        for _ in range(400):
            try:
                kind, line = self.link.lines.get_nowait()
            except queue.Empty:
                break
            if kind == "info":
                self._say("info", line)
                if line.startswith("connected to") and self.args.name:
                    self.send_line(f"name {self.args.name}")   # a game server: who this is
                continue
            f = parse_frame(line)
            if f is None:
                self._say(None, line)
                try:
                    self.view.text(line)           # e.g. "failsafe: ..." as a banner
                except Exception as e:  # noqa: BLE001
                    self._say("info", f"view error on a text line: {e}")
                continue
            name = f[0]
            self.frames_in += 1
            if name == "FB":
                self.oled.apply(f[1:])
                continue
            if name == "PLY":                      # project 20 on the board: who is who
                try:
                    self._you(f)
                except Exception as e:  # noqa: BLE001
                    self._say("info", f"view error on $PLY: {e}")
                continue
            now = time.monotonic()
            if self.view is not None and name in self.view.frames:
                self.view_fed = now
            elif not self.forced and now - self.view_fed > 3.0:
                # Switch only when the current view has gone quiet: a stray frame
                # from another lesson must not flip the picture back and forth.
                cls = views.for_frame(name)
                if cls is not None and not isinstance(self.view, cls):
                    self.view_fed = now
                    self._set_view(cls)
                    self._say("info", f"${name} -> view '{cls.name}'")
            try:
                self.view.frame(name, f[1:], time.monotonic())
            except Exception as e:  # noqa: BLE001 - a bad frame must not kill the window
                self._say("info", f"view error on ${name}: {e}")
            if self._show_frame(name):
                self._say("frame", line)
        self.root.after(5, self._poll)      # (15 ms before 2026-12-02: each cycle shown up to 15 ms later)

    def _show_frame(self, name):
        """A frame name arriving more than ~1/s is telemetry: hidden unless asked."""
        now = time.monotonic()
        q = self.seen.get(name)
        if q is None:
            q = self.seen[name] = deque()
        q.append(now)
        while now - q[0] > 3.0:
            q.popleft()
        return len(q) <= 3 or self.show_tel.get()

    def _say(self, tag, text):
        c = self.console
        c.configure(state="normal")
        c.insert("end", text + "\n", tag or ())
        if int(c.index("end-1c").split(".")[0]) > 3000:
            c.delete("1.0", "500.0")
        c.configure(state="disabled")
        c.see("end")

    # ---- drawing ---------------------------------------------------------
    def _fps(self):
        """Frames a second to aim at: --fps, else the view's own (30 if it has none).
        0 means no cap: redraw as soon as the last frame is done (project 20)."""
        return self.args.fps or getattr(self.view, "fps", 30)

    def _redraw(self):
        t0 = time.perf_counter()
        if self.oled.dirty:
            self.oled.dirty = False
            self.oled_img.put(self.oled.rows(), to=(0, 0))
            self.oled_big = self.oled_img.zoom(self.oled_scale)
            self.oled_canvas.itemconfigure(self.oled_item, image=self.oled_big)
        try:
            self.view.draw()
        except Exception as e:  # noqa: BLE001
            self.view_canvas.delete("all")
            self.view_canvas.create_text(10, 10, anchor="nw", fill=ACCENT, font=FONT, text=f"view error: {e}")
        now = time.monotonic()
        if now - self.rate_t >= 1.0:
            dt = now - self.rate_t
            self.rate_text = (f"{(self.link.rx_bytes - self.rate_bytes) / dt:6.0f} B/s in   "
                              f"{(self.frames_in - self.rate_frames) / dt:4.0f} frames/s   "
                              f"{(self.oled.segments - self.rate_segs) / dt:4.0f} OLED segments/s")
            self.rate_t, self.rate_bytes = now, self.link.rx_bytes
            self.rate_frames, self.rate_segs = self.frames_in, self.oled.segments
        focus = self.root.focus_get()
        keys = "KEYS -> BOARD" if focus in (self.oled_canvas, self.view_canvas) else "keys -> console"
        held = " ".join(sorted(self.held)) or "-"
        text = f"{self.link.state}   view: {self.view.name}\n{self.rate_text}\n{keys}   held: {held}"
        if text != self.status_text:
            self.status_text = text
            self.status.config(text=text)
        # The next frame is due one period after this one STARTED: waiting a whole
        # period after the draw finished made a 20 ms draw run at 19 fps, not 30.
        # No cap (fps 0): 1 ms, so Tk still paints, reads keys and polls the link between frames.
        spent = (time.perf_counter() - t0) * 1000.0
        fps = self._fps()
        self.root.after(max(1, int(1000.0 / fps - spent)) if fps > 0 else 1, self._redraw)

    # ---- the keyboard ----------------------------------------------------
    def _key_name(self, e):
        """The key's name for $KEY, or None if the board has no use for it.  A
        view can add keys: key_chars (letters), key_names (Tk keysym -> name,
        e.g. {"Return": "ENTER"}) and key_hold (keys held down, renewed)."""
        v = self.view
        named = getattr(v, "key_names", None) or {}
        if e.keysym in named:
            return named[e.keysym]
        if e.keysym in ARROWS:
            return ARROWS[e.keysym]
        ch = (e.char or "").lower()
        if ch and not ch.isascii() and sys.platform == "win32" and (65 <= e.keycode <= 90 or 48 <= e.keycode <= 57):
            ch = chr(e.keycode).lower()     # another keyboard layout (ц for w): the key's place is what counts
        extra = getattr(v, "key_chars", "")
        return ch if ch and (ch in KEY_CHARS or ch in extra) else None

    def send_key(self, key, down):
        self.link.write(make_frame(f"KEY,{key},{1 if down else 0}") + "\r\n")

    def send_line(self, text):
        self.link.write(text + "\r\n")

    def _key_down(self, e):
        k = self._key_name(e)
        if k is None:
            return None
        pend = self.release_pending.pop(k, None)
        if pend:                                  # X11 auto-repeat: up+down that never happened
            self.root.after_cancel(pend)
            return "break"
        if k not in self.held:                    # Windows auto-repeat: down, down, down... once
            self.held[k] = time.monotonic()
            self.send_key(k, True)
            self.root.after(KEY_AGAIN_MS, lambda: k in self.held and self.send_key(k, True))
        return "break"

    def _key_up(self, e):
        k = self._key_name(e)
        if k is None or k not in self.held:
            return None
        self.release_pending[k] = self.root.after(30, lambda: self._release(k))
        return "break"

    def _release(self, k):
        self.release_pending.pop(k, None)
        if self.held.pop(k, None) is not None:
            self.send_key(k, False)
            self.root.after(KEY_AGAIN_MS, lambda: k not in self.held and self.send_key(k, False))

    def _release_all(self, _e=None):
        for k in list(self.held):
            self._release(k)

    def _repeat(self):
        hold = HOLDABLE | set(getattr(self.view, "key_hold", ()))
        for k in self.held:
            if k in hold:
                self.send_key(k, True)            # "still down": the board lets go without it
        self.root.after(REPEAT_MS, self._repeat)

    def _heartbeat(self):
        self.link.write(make_frame(f"MIRROR,{1 if self.mirror_on.get() else 0}") + "\r\n")
        self.root.after(1000, self._heartbeat)

    # ---- the console's command line ---------------------------------------
    def _send_entry(self, _e=None):
        text = self.entry.get()
        self.entry.delete(0, "end")
        if text:
            self.history.append(text)
        self.hist_i = len(self.history)
        self._say("me", f"> {text}")
        self.send_line(text)

    def _hist(self, d):
        if not self.history:
            return "break"
        self.hist_i = max(0, min(len(self.history), self.hist_i + d))
        self.entry.delete(0, "end")
        if self.hist_i < len(self.history):
            self.entry.insert(0, self.history[self.hist_i])
        return "break"

    def _close(self):
        self._release_all()                     # never leave the board with a key down
        if self.view is not None:
            self.view.close()                   # anything the view started
        self.link.write(make_frame("MIRROR,0") + "\r\n")
        _fine_timer(False)
        self.root.destroy()

    # ---- a picture of the window, for the docs ------------------------------
    def _snapshot(self):
        try:
            from PIL import ImageGrab
            self.root.update()
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(self.args.snapshot)
            print(f"snapshot: {self.args.snapshot}")
        except Exception as e:  # noqa: BLE001
            print(f"snapshot failed: {e} (needs Pillow)")
        self._close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="socket://localhost:4000",
                    help="socket://localhost:4000 (Wokwi's rfc2217ServerPort, default), COM5, "
                         "socket://localhost:4001")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--view", choices=sorted(views.all_views()), help="force a view instead of choosing by frame")
    ap.add_argument("--name", help="your player name, sent on connecting (project 20's multiplayer server)")
    ap.add_argument("--join", nargs="?", const="", metavar="HOST",
                    help="project 20's multiplayer game: find its host on the network (a station --host, "
                         "or arena/server.py), or connect to HOST")
    ap.add_argument("--host", nargs="?", const=GAME_PORT, type=int, metavar="PORT",
                    help="project 20 on the board: also let two more laptops join this board's game "
                         f"(it runs --join); TCP and UDP port {GAME_PORT}")
    ap.add_argument("--fps", type=int, default=0,
                    help="frames a second to aim at (default: the view's, often 30; project 20 has no cap)")
    ap.add_argument("--quality", default=None, choices=("lowest", "low", "medium", "high", "auto", "0", "1", "2", "3"),
                    help="graphics, for views that have levels (project 20's city): low, medium or high "
                         "(also on the picture's top bar); lowest for a very old PC; auto picks by the frame rate")
    ap.add_argument("--scale", type=int, default=5, help="OLED pixels per board pixel (default 5)")
    ap.add_argument("--geometry", help="window size, e.g. 1400x860 (default: maximised)")
    ap.add_argument("--snapshot", help=argparse.SUPPRESS)       # docs: save a PNG after --after s, then quit
    ap.add_argument("--after", type=float, default=4.0, help=argparse.SUPPRESS)
    args = ap.parse_args()
    # Wokwi's port 4000 is read as a plain socket, not through pyserial's rfc2217
    # driver: measured 2026-11-30 on a running project 20, rfc2217:// lost ~2/3 of
    # the bytes (0 good frames of 36), socket:// lost none (425 of 425).  The frames
    # are plain ASCII, so the RFC 2217 layer has nothing to add; an rfc2217:// given
    # by hand (older docs) is read the same way.
    if args.port.startswith("rfc2217://"):
        args.port = "socket://" + args.port[len("rfc2217://"):]
    if args.join is not None and args.host is not None:
        ap.error("--host shares this PC's board; --join plays on another PC's: pick one")
    if args.join is not None:
        if not args.join:
            args.port = "find"
        else:
            args.port = f"socket://{args.join}" + ("" if ":" in args.join else f":{GAME_PORT}")
    root = tk.Tk()
    Station(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
