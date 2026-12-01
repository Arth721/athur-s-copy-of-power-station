#!/usr/bin/env python3
"""
test_relay.py - the three-laptop route, end to end on one PC, no windows:

    the board        host/sitl.py's Board: app.c + arena.c, the firmware's C,
                     behind a TCP port as Wokwi's serial port would be
    laptop 1         tools/station/station.py's Link + Relay (--host)
    laptops 2, 3     plain sockets that first find laptop 1 the way
                     station.py --join does (UDP broadcast), then play

    python projects2026_arm/20_Drone_Shooting_Range/host/test_relay.py
"""

import os
import random
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "..", "tools", "station")))
import sitl  # noqa: E402
import station  # noqa: E402

PASS = FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    PASS += bool(ok)
    FAIL += not ok
    print(("ok    " if ok else "FAIL  ") + name + (f"   ({detail})" if detail else ""))


def free_port():
    """A port free for TCP and for UDP (the relay binds both).  Windows keeps
    blocks of UDP ports for Hyper-V and Docker (netsh interface ipv4 show
    excludedportrange protocol=udp), often right where the OS picks free
    ports (64 000 and up), so pick from lower down and try both."""
    for _ in range(200):
        p = random.randint(20000, 40000)
        s, u = socket.socket(), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind(("0.0.0.0", p))
            u.bind(("0.0.0.0", p))
            return p
        except OSError:
            continue
        finally:
            s.close()
            u.close()
    raise RuntimeError("no free TCP+UDP port between 20000 and 40000")


class Remote:
    """Laptop 2: what station.py --join sends and receives, without the window."""

    def __init__(self, url):
        host, port = url.replace("socket://", "").split(":")
        self.s = socket.create_connection((host, int(port)), timeout=2)
        self.s.setblocking(False)
        self.buf, self.lines = b"", []

    def send(self, text):
        self.s.sendall(text.encode() + b"\r\n")

    def key(self, k, down):
        self.send(station.make_frame(f"KEY,{k},{1 if down else 0}"))

    def pump(self, secs):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            try:
                data = self.s.recv(65536)
                if not data:
                    break
                self.buf += data
            except BlockingIOError:
                time.sleep(0.01)
            while b"\n" in self.buf:
                raw, self.buf = self.buf.split(b"\n", 1)
                self.lines.append(raw.decode("ascii", "replace").rstrip("\r"))

    def frames(self, name):
        out = []
        for ln in self.lines:
            f = station.parse_frame(ln)
            if f and f[0] == name:
                out.append(f[1:])
        return out

    def text(self):
        return [ln for ln in self.lines if not ln.startswith("$")]

    def close(self):
        self.s.close()


def main():
    board = sitl.Board(sitl.load())
    bport, gport = free_port(), free_port()
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", bport))
    srv.listen(4)
    threading.Thread(target=sitl.serve, args=(board, srv, 115200), daemon=True).start()

    link = station.Link(f"socket://127.0.0.1:{bport}", 115200)
    log = []
    relay = station.Relay(link, gport, log.append)
    for _ in range(100):
        if link.state == "connected":
            break
        time.sleep(0.05)
    check("laptop 1 reaches the board", link.state == "connected", link.state)

    url = station.find_server(timeout=2.0, hosts=["127.0.0.1"], port=gport)
    check("laptop 2 finds laptop 1 on the network (UDP, as --join does)", url == f"socket://127.0.0.1:{gport}", url)
    r = Remote(url)
    r.send("name Bob")                          # station.py --name sends this on connecting
    r.pump(1.5)
    check("laptop 2 is greeted as player 2", any("PLAYER 2" in t for t in r.text()), r.text()[:2])
    you = r.frames("YOU")
    check("laptop 2 gets its own $YOU: Beeline (slot 1), named Bob", you and you[-1] == ["1", "0", "Bob"],
          you[-1] if you else None)
    check("... and never the board's $PLY", not r.frames("PLY"))
    check("... and the match frames", r.frames("ARN") and r.frames("DRN") and r.frames("CITY"))

    url3 = station.find_server(timeout=2.0, hosts=["127.0.0.1"], port=gport)
    check("laptop 3 finds laptop 1 too", url3 == url, url3)
    q = Remote(url3)
    q.send("name Cem")
    q.pump(1.5)
    check("laptop 3 is greeted as player 3", any("PLAYER 3" in t for t in q.text()), q.text()[:2])
    you = q.frames("YOU")
    check("laptop 3 gets its own $YOU: Ucell (slot 2), named Cem", you and you[-1] == ["2", "0", "Cem"],
          you[-1] if you else None)
    you = r.frames("YOU")
    check("... while laptop 2 is still Beeline", you and you[-1][0] == "1", you[-1] if you else None)
    check("... and laptop 3 never gets the board's $PLY", not q.frames("PLY"))

    r.lines.clear()
    r.send("start")
    q.send("start")
    r.pump(0.6)
    q.pump(0.1)
    check("laptops 2 and 3 cannot start the match (the host does)",
          any("only the host" in t for t in r.text()) and any("only the host" in t for t in q.text()), r.text())
    link.write("start\r\n")                     # laptop 1's console
    r.lines.clear()
    q.lines.clear()
    r.pump(4.0)
    q.pump(0.1)
    arn = r.frames("ARN")
    check("laptop 1 starts it; laptop 2 sees GO", arn and arn[-1][1] == "2", arn[-1] if arn else None)
    arn = q.frames("ARN")
    check("... and so does laptop 3", arn and arn[-1][1] == "2", arn[-1] if arn else None)
    drn = {int(d[0]): d for d in r.frames("DRN")}
    check("3 players fly, no bots", sorted(drn) == [0, 1, 2], sorted(drn))

    def where(slot):
        r.lines.clear()
        r.pump(0.4)
        q.pump(0.01)
        d = [x for x in r.frames("DRN") if int(x[0]) == slot]
        return (int(d[-1][2]), int(d[-1][3])) if d else None      # DRN,slot,alive,x,y,...

    def fly(who, slot):
        a = where(slot)
        for _ in range(6):                      # hold W 1.2 s, renewed as the station does
            who()
            r.pump(0.2)
            q.pump(0.01)
        b = where(slot)
        return ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 if a and b else 0

    dist = fly(lambda: r.key("w", 1), 1)
    r.key("w", 0)
    check("laptop 2's W flies ITS drone (Beeline, slot 1) through the relay", dist > 200, f"{dist / 100:.1f} m")
    dist = fly(lambda: q.key("w", 1), 2)
    q.key("w", 0)
    check("laptop 3's W flies ITS drone (Ucell, slot 2) through the relay", dist > 200, f"{dist / 100:.1f} m")
    dist = fly(lambda: link.write(station.make_frame("KEY,w,1") + "\r\n"), 0)
    link.write(station.make_frame("KEY,w,0") + "\r\n")
    check("laptop 1's W flies its own drone (Yandex, slot 0)", dist > 200, f"{dist / 100:.1f} m")

    w = Remote(url)
    w.pump(1.0)
    q.pump(0.01)
    check("a 4th connection only watches ($YOU,255)", w.frames("YOU") and w.frames("YOU")[-1][0] == "255",
          w.frames("YOU")[-1] if w.frames("YOU") else None)
    city = w.frames("CITY")
    got, n = {f[0] for f in city}, int(city[0][1]) if city else -1
    check("joining mid-match, it has the whole city within 1 s (the relay keeps the map)",
          n > 0 and len(got) == n and len(w.frames("TWP")) >= 3, f"{len(got)} of {n} buildings")
    w.send("start")
    w.pump(0.3)
    check("... and cannot type to the board", any("watching" in t for t in w.text()))

    r.close()
    time.sleep(0.5)
    w.pump(1.5)
    q.pump(0.01)
    check("laptop 2 leaves: the relay tells the board (@1 leave)", any("left" in x for x in log), "; ".join(log))
    you = w.frames("YOU")
    check("... and the watcher takes over as player 2 (Beeline)", you and you[-1][0] == "1", you[-1] if you else None)
    you = q.frames("YOU")
    check("... laptop 3 stays player 3 (Ucell)", you and you[-1][0] == "2", you[-1] if you else None)
    w.close()
    q.close()
    print("relay log:", "; ".join(log))
    print(f"\n{PASS} of {PASS + FAIL} checks pass")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
