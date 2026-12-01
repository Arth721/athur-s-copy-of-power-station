#!/usr/bin/env python3
"""
sitl.py - project 20 on the PC, without a simulator: the game's own C code
playing the board to the station.

    python projects2026_arm/20_Drone_Shooting_Range/host/sitl.py      listens on localhost:4001
    python tools/station/station.py --port socket://localhost:4001     (another terminal)

(or `uv run` in place of `python`.)  It compiles sitl.dll with the PC's gcc -
app.c, sitl_shim.c and _lib's oled, kbd, keys, mirror and proto, the same
files the firmware links - and calls it on Main.c's schedule: input + app
every 20 ms, display (and the OLED mirror) every 50 ms, telemetry every
100 ms.  So the station shows the very game the board plays; only the RTOS,
the UART and the pins are Python's, and no $RSY is sent (there is no CPU to
report on).  Useful for trying the station and the game away from Wokwi;
the real thing is still the firmware in Wokwi.

The shell answers only: quiet, loud, help.
"""

import argparse
import ctypes
import glob
import os
import select
import socket
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
LIB = os.path.normpath(os.path.join(PROJ, "..", "_lib"))
SRC = [os.path.join(HERE, "sitl_shim.c"), os.path.join(PROJ, "app.c")] + \
      [os.path.join(LIB, n + ".c") for n in ("oled", "kbd", "keys", "mirror", "proto")]
DLL = os.path.join(HERE, "sitl.dll" if os.name == "nt" else "sitl.so")
APP_MS, DISP_MS, TEL_MS = 20, 50, 100
KBD_HELP = 3                                # kbd.h: KBD_NONE, QUIET, LOUD, HELP, ...
KEYS = ("  keys     : arrows = fly (up/down) and turn, a = start / hold to fire,"
        " b/p = restart, s = turn<->strafe, 1-5 = altitude band, ? = this list")


def build():
    deps = SRC + glob.glob(os.path.join(PROJ, "*.h")) + glob.glob(os.path.join(LIB, "*.h"))
    if os.path.exists(DLL) and os.path.getmtime(DLL) >= max(os.path.getmtime(p) for p in deps):
        return
    # Paths go to gcc relative to the projects folder: MinGW's linker cannot
    # open a path with non-ASCII letters (C:\Users\<Cyrillic name>\...), but
    # the relative part of every path here is plain ASCII.
    base = os.path.dirname(PROJ)
    rel = lambda p: os.path.relpath(p, base)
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
    lib = ctypes.CDLL(DLL)
    u32, sz, buf = ctypes.c_uint32, ctypes.c_size_t, ctypes.c_char_p
    lib.sitl_init.argtypes = [u32]
    lib.sitl_line.argtypes, lib.sitl_line.restype = [buf, u32], ctypes.c_int
    lib.sitl_step.argtypes = [u32]
    lib.sitl_display.argtypes, lib.sitl_display.restype = [buf, sz, u32, ctypes.c_int], sz
    lib.sitl_telemetry.argtypes, lib.sitl_telemetry.restype = [ctypes.c_uint, buf, sz], ctypes.c_int
    return lib


def frame(body):
    cs = 0
    for b in body:
        cs ^= b
    return b"$" + body + b"*%02X\r\n" % cs


class Client:
    """One TCP client: its socket, the bytes waiting to go out, a half line in."""

    def __init__(self, conn, addr):
        self.conn, self.addr, self.rx, self.out = conn, addr, b"", bytearray()

    def say(self, text):
        self.out.extend(text.encode() + b"\r\n")


def serve(lib, srv, t0):
    """Every client gets every byte and may send keys. A client that talks HTTP
    (a browser tab pointed at this port) is dropped, so it cannot hold the game."""
    clients = []
    tel = ctypes.create_string_buffer(128)
    fb = ctypes.create_string_buffer(512)
    quiet = False
    now = int((time.monotonic() - t0) * 1000)
    next_app, next_disp, next_tel = now, now, now

    def drop(c, why):
        clients.remove(c)
        c.conn.close()
        print(f"station left ({why})")

    while True:
        now = int((time.monotonic() - t0) * 1000)
        readable = select.select([srv] + [c.conn for c in clients], [], [], 0)[0]
        if srv in readable:
            conn, addr = srv.accept()
            c = Client(conn, addr)
            clients.append(c)
            print(f"station connected ({len(clients)} client(s))")
            c.say("")
            c.say("=== SOC3050 project 20 - Drone Shooting Range, app \"range\" (PC stand-in: host/sitl.py) ===")
            c.say(KEYS)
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
                line = line.strip(b"\r")
                if line.startswith(b"$"):
                    if lib.sitl_line(line, now) == KBD_HELP:
                        c.say(KEYS)
                elif line.strip() == b"quiet":
                    quiet = True
                    c.say("quiet: no telemetry - type loud to resume")
                elif line.strip() == b"loud":
                    quiet = False
                    c.say("loud: telemetry on")
                elif line.strip():
                    c.say("sitl: this stand-in's shell knows quiet, loud and the keys; the board knows more")
        out = bytearray()
        for _ in range(10):                         # catch up, but never spiral
            if now < next_app:
                break
            lib.sitl_step(next_app)
            next_app += APP_MS
        if now >= next_app:
            next_app = now + APP_MS
        if now >= next_disp:
            n = lib.sitl_display(fb, len(fb), now, 2)
            out.extend(fb.raw[:n])
            next_disp = max(next_disp + DISP_MS, now)
        if now >= next_tel:
            lib.sitl_snapshot()
            k = 0
            while True:
                n = lib.sitl_telemetry(k, tel, len(tel))
                if n <= 0:
                    break
                if not quiet:
                    out.extend(frame(tel.raw[:min(n, len(tel) - 1)]))
                k += 1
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
            time.sleep(min(wait, 0.02))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=4001, help="TCP port to listen on (default 4001)")
    ap.add_argument("--seed", type=int, default=0x2026, help="the game's random seed")
    args = ap.parse_args()
    build()
    lib = load()
    lib.sitl_init(args.seed)
    t0 = time.monotonic()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", args.port))
    srv.listen(4)
    print(f"the range is up on localhost:{args.port} - now run:")
    print(f"    python tools/station/station.py --port socket://localhost:{args.port}")
    print("Ctrl+C stops it.")
    try:
        serve(lib, srv, t0)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
