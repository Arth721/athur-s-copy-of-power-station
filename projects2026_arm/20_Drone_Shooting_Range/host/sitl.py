#!/usr/bin/env python3
"""
sitl.py - project 20 on the PC, without a simulator: the board's own C code
(app.c + arena/arena.c) playing the board to the station.

    python projects2026_arm/20_Drone_Shooting_Range/host/sitl.py                  listens on localhost:4001
    python tools/station/station.py --port socket://localhost:4001 --host         (another terminal)

(or `uv run` in place of `python`.)  It compiles sitl.dll with the PC's gcc -
app.c, sitl_shim.c and the project's oled.c, the same files the firmware links - and
calls it on Main.c's schedule: app every 20 ms, display every 150 ms,
telemetry every 100 ms.  Like the board, it can send only what 115 200 baud
carries (~11.5 KB/s; --baud 0 lifts the limit), so the station sees the
cycle rate the board would give.  Only the RTOS, the UART and the pins are
Python's, and no $ASY is sent (there is no CPU to report on).

The real thing is the firmware in Wokwi (build.bat, host_game.bat); this is
for trying the station, the relay (--host / --join) and the game away from
it.  Its shell knows quiet, loud and everything the game does (help).
"""

import argparse
import ctypes
import glob
import os
import re
import select
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
LIB = os.path.normpath(os.path.join(PROJ, "..", "_lib"))
SRC = [os.path.join(HERE, "sitl_shim.c"), os.path.join(PROJ, "app.c"), os.path.join(PROJ, "oled.c")]   # the project's copy
DLL = os.path.join(HERE, "sitl.dll" if os.name == "nt" else "sitl.so")
APP_MS, DISP_MS, TEL_MS = 20, 150, 100
LINE_NO, LINE_OK, LINE_HELP = 0, 1, 2          # app.h APP_LINE_*
SYSTEM = ("stats", "health", "scan", "reboot")


def build():
    deps = SRC + glob.glob(os.path.join(PROJ, "*.h")) + glob.glob(os.path.join(PROJ, "arena", "arena.[ch]")) + \
        glob.glob(os.path.join(LIB, "*.h"))
    if os.path.exists(DLL) and os.path.getmtime(DLL) >= max(os.path.getmtime(p) for p in deps):
        return
    # Paths go to gcc relative to the projects folder: MinGW's linker cannot
    # open a path with non-ASCII letters (C:\Users\<Cyrillic name>\...), but
    # the relative part of every path here is plain ASCII.
    base = os.path.dirname(PROJ)
    rel = lambda p: os.path.relpath(p, base)  # noqa: E731
    cmd = ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-shared", "-I", rel(PROJ), "-I", rel(LIB),
           "-o", rel(DLL)] + [rel(p) for p in SRC]
    if os.name != "nt":
        cmd.insert(1, "-fPIC")
    print("building", os.path.basename(DLL), "...")
    # Without the terminal's locale: a UTF-8 LANG / LC_* makes MinGW's linker
    # misread gcc's own folder under C:\Users\<Cyrillic name>\ (winget) and
    # fail with "Illegal byte sequence".  The C locale uses Windows' code page.
    env = {k: v for k, v in os.environ.items() if not (k == "LANG" or k.startswith("LC_"))}
    env["LC_ALL"] = "C"
    try:
        subprocess.run(cmd, check=True, cwd=base, env=env)
    except (OSError, subprocess.CalledProcessError) as e:
        sys.exit(f"could not build {DLL}: {e}\n(needs gcc on PATH - MinGW-w64 on Windows)")


def load():
    build()
    lib = ctypes.CDLL(DLL)
    u32, sz, buf, ci, cu = ctypes.c_uint32, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint
    lib.sitl_init.argtypes = [u32]
    lib.sitl_pins.argtypes = [ci, ci, ci, ci]
    lib.sitl_line.argtypes, lib.sitl_line.restype = [buf, buf, sz], ci
    lib.sitl_help.restype = ctypes.c_char_p
    lib.sitl_telemetry.argtypes, lib.sitl_telemetry.restype = [cu, buf, sz], ci
    lib.sitl_player.argtypes, lib.sitl_player.restype = [cu, buf, sz], ci
    lib.sitl_page.argtypes, lib.sitl_page.restype = [ci], ctypes.POINTER(ctypes.c_uint8)
    lib.sitl_sound.argtypes, lib.sitl_sound.restype = [ctypes.POINTER(u32)], u32
    return lib


def frame(body):
    cs = 0
    for b in body:
        cs ^= b
    return b"$" + body + b"*%02X\r\n" % cs


class Board:
    """The DLL with the shell's routing: what Main.c and shell.c do around app.c."""

    def __init__(self, lib, seed=0x2026):
        self.lib = lib
        lib.sitl_init(seed)
        self.tel = ctypes.create_string_buffer(128)
        self.reply = ctypes.create_string_buffer(200)
        self.quiet = False

    def line(self, text):
        """One line in; the shell's answer out (str, maybe empty)."""
        text = text.strip()
        if not text:
            return ""
        if text == "quiet":
            self.quiet = True
            return "quiet: no telemetry - type loud to resume"
        if text == "loud":
            self.quiet = False
            return "loud: telemetry on"
        if text in SYSTEM or text.startswith(("hang ", "spin ")):
            return f"{text}: the board's system command - not on the PC stand-in"
        rc = self.lib.sitl_line(text.encode("ascii", "replace"), self.reply, len(self.reply))
        if rc == LINE_HELP:
            return self.lib.sitl_help().decode().rstrip("\n")
        if rc == LINE_OK:
            return self.reply.value.decode("ascii", "replace")
        return f"unknown: {(text[3:] if text.startswith('@') else text)[:24]} - type help"

    def step(self):
        self.lib.sitl_step()

    def cycle(self):
        """One telemetry cycle: frame bodies (bytes)."""
        self.lib.sitl_snapshot()
        out, k = [], 0
        while True:
            n = self.lib.sitl_telemetry(k, self.tel, len(self.tel))
            if n <= 0:
                return out
            out.append(self.tel.raw[:min(n, len(self.tel) - 1)])
            k += 1


class Client:
    """One TCP client: its socket, the bytes waiting to go out, a half line in."""

    def __init__(self, conn, addr):
        self.conn, self.addr, self.rx, self.out = conn, addr, b"", bytearray()


def serve(board, srv, baud):
    """Every client gets every byte and may send lines - like the one UART."""
    clients = []
    t0 = time.monotonic()
    now = 0
    next_app, next_disp, next_tel = now, now, now
    credit, rate = 0.0, baud / 10.0 / 1000.0    # bytes the "UART" may send, per ms
    last = now

    def drop(c, why):
        clients.remove(c)
        c.conn.close()
        print(f"station left ({why})")

    def say(out, text):
        for ln in text.split("\n"):
            out.extend(ln.encode("ascii", "replace") + b"\r\n")

    while True:
        now = int((time.monotonic() - t0) * 1000)
        readable = select.select([srv] + [c.conn for c in clients], [], [], 0)[0]
        out = bytearray()
        if srv in readable:
            conn, addr = srv.accept()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            c = Client(conn, addr)
            clients.append(c)
            print(f"station connected ({len(clients)} client(s))")
            say(c.out, "\n=== SOC3050 project 20 - Power Station Wars (PC stand-in: host/sitl.py) ===")
            say(c.out, "  you      : player 0 (the host), flying for YANDEX.  bots 2 + start: a match")
        for c in list(clients):
            if c.conn not in readable:
                continue
            try:
                data = c.conn.recv(4096)
            except OSError as e:
                drop(c, e.__class__.__name__)
                continue
            if not data:
                drop(c, "closed")
                continue
            if not c.rx and re.match(rb"(GET|POST|HEAD|OPTIONS|PUT) ", data):
                drop(c, "a web browser, not the station")
                continue
            c.rx += data
            while b"\n" in c.rx:
                line, c.rx = c.rx.split(b"\n", 1)
                answer = board.line(line.decode("ascii", "replace"))
                if answer:
                    say(out, answer)
        for _ in range(10):                         # catch up, but never spiral
            if now < next_app:
                break
            board.step()
            next_app += APP_MS
        if now >= next_app:
            next_app = now + APP_MS
        if now >= next_disp:
            board.lib.sitl_display()
            next_disp = max(next_disp + DISP_MS, now)
        credit = min(credit + (now - last) * rate, 2048.0) if baud else 1e9
        last = now
        if now >= next_tel and credit > 0:          # the UART paces the cycles, as on the board
            cyc = b"".join(frame(b) for b in board.cycle())
            if not board.quiet:
                out.extend(cyc)
                credit -= len(cyc)
            next_tel = max(next_tel + TEL_MS, now)
        for c in list(clients):
            c.out.extend(out)
            if c.out:
                try:
                    c.conn.sendall(bytes(c.out))
                    c.out.clear()
                except OSError as e:
                    drop(c, e.__class__.__name__)
        wait = (min(next_app, next_disp, next_tel) - (time.monotonic() - t0) * 1000) / 1000.0
        if wait > 0:
            time.sleep(min(wait, 0.005))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=4001, help="TCP port to listen on (default 4001)")
    ap.add_argument("--seed", type=int, default=0x2026, help="the game's random seed")
    ap.add_argument("--baud", type=int, default=115200, help="the UART to imitate (default 115200; 0 = no limit)")
    args = ap.parse_args()
    board = Board(load(), args.seed)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", args.port))
    srv.listen(4)
    print(f"Power Station Wars (the board's C) is up on localhost:{args.port} - now run:")
    print(f"    python tools/station/station.py --port socket://localhost:{args.port} --host")
    print("Ctrl+C stops it.")
    try:
        serve(board, srv, args.baud)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
