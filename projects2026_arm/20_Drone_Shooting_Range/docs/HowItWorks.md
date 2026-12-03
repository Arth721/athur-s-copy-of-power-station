# How Power Station Wars works

This explains how the system operates, part by part. It covers the devices and
how they find and talk to each other, what happens inside the sockets and on
the serial line, the frames, the board's tasks and drivers, the game step, and
the station's picture. File names are relative to
`projects2026_arm/20_Drone_Shooting_Range/` unless they start with `tools/`.

Contents:
1. [The big picture](#1-the-big-picture)
2. [Starting a game](#2-starting-a-game)
3. [The connections between the devices](#3-the-connections-between-the-devices)
4. [Inside the sockets](#4-inside-the-sockets)
5. [The serial line and the frames](#5-the-serial-line-and-the-frames)
6. [On the PC: the station's picture and keys](#6-on-the-pc-the-stations-picture-and-keys)
7. [Inside the board: tasks, locks and drivers](#7-inside-the-board-tasks-locks-and-drivers)
8. [The game step](#8-the-game-step)
9. [A key's journey, with times](#9-a-keys-journey-with-times)
10. [When things go wrong](#10-when-things-go-wrong)
11. [Where everything is](#11-where-everything-is)

---

## 1. The big picture

**The board computes, the PCs draw.** The whole match runs on the
microcontroller: every drone's flight, every bullet, every hit, the pickups, the
stations' HP, the lobby and the results. The PCs show it in 3D and send the
players' keys. They never decide anything about the game.

```
     LAPTOP 2                          HOST PC                                    THE BOARD
  ┌─────────────────┐            ┌───────────────────────────────┐       ┌───────────────────────────┐
  │ station.py      │  TCP 4100  │ station.py --host             │  TCP  │ Wokwi (VS Code extension) │
  │   --join        │◄──────────►│   Relay ──┐                   │ 4000  │  ┌─────────────────────┐  │
  │ 3D view, keys   │  UDP 4100  │           ├── Link ───────────┼──────►│  │ STM32C031C6         │  │
  └─────────────────┘  (finding) │ 3D view,  │                   │       │  │ USART2, 115 200 baud│  │
     LAPTOP 3                    │ keys ─────┘                   │       │  │ OLED, stick, A, knob│  │
  ┌─────────────────┐  TCP 4100  │                               │       │  └─────────────────────┘  │
  │ station.py      │◄──────────►│                               │       └───────────────────────────┘
  │   --join        │            └───────────────────────────────┘
  └─────────────────┘
```

| Device | Runs | Role |
|---|---|---|
| The board | `Main.elf` in Wokwi, on the host PC | the game, the lobby, the OLED, the board's own controls |
| Host PC | Wokwi + `station.py --host` (`host_game.bat`) | player 1's screen and keyboard; relays the other two laptops to the board |
| Laptops 2, 3 | `station.py --join` (`join_game.bat`) | players 2 and 3's screen and keyboard |
| More laptops | `station.py --join` | watch; one takes a player's place if a player leaves |

Inside the firmware the three players are numbered **0, 1, 2**. Player 0 is
whoever sits at the board (the host); players 1 and 2 reach it through the host.
They fly for the stations **Yandex, Beeline and Ucell** (slots 0, 1, 2).

---

## 2. Starting a game

**On the host PC:**
1. `host_game.bat` (optionally `host_game.bat <your name>`). It
   - runs `build.bat` (compile, link, check sizes; it always rebuilds),
   - starts `tools/station/station.py --host` in a minimised console,
   - prints what to do in VS Code.
2. In VS Code: **Wokwi: Select Config File** → this folder's `wokwi.toml`, then
   **Wokwi: Start Simulator**. Keep the Wokwi tab visible: Wokwi pauses a
   simulation whose tab is hidden.
3. The station connects to Wokwi by itself (it retries every second) and shows
   the city.

**On laptops 2 and 3:** `join_game.bat <name>`, or `join_game.bat <name>
<host's address>` if the network does not let the host be found. This runs
`station.py --join --name <name>`.

**In the lobby:** the host types `start` (2–3 players) or `test` (alone,
every tower a target). A 3-second countdown, then GO.

---

## 3. The connections between the devices

There are three kinds of connection: the serial line inside Wokwi, a TCP
connection from the host's station to Wokwi, and TCP + UDP between the host and
the laptops.

### 3.1 Board ↔ host PC: Wokwi's serial port over TCP

The firmware talks only to its UART, **USART2** (PA2 TX, PA3 RX, the Nucleo's
virtual COM port), at **115 200 baud, 8 data bits, no parity, 1 stop bit**. That
is 10 bits a byte, so at most **11 520 bytes a second** each way.

Wokwi exposes that UART on the host PC as a **TCP server on port 4000**
(`rfc2217ServerPort = 4000` in `wokwi.toml`). Every byte the firmware writes to
USART2 comes out of that TCP connection, and every byte written into the
connection arrives at USART2's receiver, at the simulated baud rate.

The station opens it with pyserial as `socket://localhost:4000`: a plain TCP
connection, without the RFC 2217 option negotiation (baud rate and line
settings are fixed in the firmware anyway). It sets:
- `TCP_NODELAY`: send each key frame at once, without waiting to merge small
  packets (see §4);
- `SO_KEEPALIVE`: notice a dead peer.

**Wokwi's link stops.** Measured on 2026-12-02 with nothing else running, Wokwi
stops this connection in **both directions for 390–480 ms every 2.55–2.62 s**.
The board's clock keeps running in real time, the bytes it sent meanwhile
arrive together when the link comes back, and bytes sent to it meanwhile reach
it only then. This is inside the simulator; §6 explains how the station hides it.

### 3.2 Finding the host: a UDP broadcast

A joining laptop does not need the host's address. `station.py --join` calls
`find_server()`:

1. It opens a UDP socket with `SO_BROADCAST`, and sends the 17-byte datagram
   `POWERSTATIONWARS?` to port **4100** at:
   - `255.255.255.255` (every host on the local network segment),
   - each of its own subnets' broadcast addresses (`a.b.c.255`),
   - `127.0.0.1` (a host on the same PC).
2. It waits up to 1.5 s for an answer.
3. The host's relay has a UDP socket bound to `0.0.0.0:4100`. It answers
   `POWERSTATIONWARS!,<tcp port>,<players>,<phase>`, for example
   `POWERSTATIONWARS!,4100,2,0`.
4. The laptop takes the answer's **source address** as the host's IP, and
   connects to `socket://<that IP>:<tcp port>`.

Some school and guest Wi-Fi networks drop broadcasts between clients. Then
`join_game.bat <name> <host IP>` (`--join <ip>`) skips the search; the host's
station prints its addresses when it starts. Windows asks once whether Python
may accept connections: allow it on private networks.

If the connection is refused three times in a row, a joining station searches
again (the host may have restarted).

### 3.3 The host's relay

`--host` starts `Relay` (in `tools/station/station.py`). It shares the one
serial line to the board with two more players:

```
           board ──► Link (host) ──► host's own view
                          │
                          └──► Relay.board_line() ──► every client's send buffer
  client p ──► Relay._lines() ──► "@p " + line ──► Link.write() ──► board
```

**Board → players.** The Link's reader thread hands every line from the board
to `Relay.board_line()`, which appends it to each client's send buffer, with
three exceptions:
- `$PLY,p,slot,online,name` (who player p is) is **not** forwarded. It becomes
  that client's own `$YOU,slot,0,name`, so each laptop knows which drone is its
  own. Watchers get `$YOU,255,0,watching`.
- The map frames (`$CITY $TWP $PKP`) are also **kept**. A client that connects
  receives the whole city at once. In a match the board sends only one map frame
  every third cycle, so the city would otherwise take ~30 s to arrive.
- `$ARN`'s phase is noted, to answer UDP searches with it.

**Player → board.** Each line from client p is sent to the board as
`@p <line>`, where p is 1 or 2. For example, `$KEY,w,1*2A` from laptop 2 goes to
the board as `@1 $KEY,w,1*2A`. The firmware strips the prefix and treats the
line as player p's (`app_line()` in `app.c`).

**Places.** The first two clients get places 1 and 2 (players 2 and 3). On
connecting, the relay sends `@p join` to the board, and the board puts that
player on the first free station. Clients 3 and up watch: they get the frames,
but only lines starting with `$` are accepted from them, and those are dropped.
When a player's connection closes, the relay sends `@p leave`. A watcher then
takes place p (`@p join <name>`), and with it that drone.

**Limits** (so one laptop cannot flood the board's 11.5 KB/s line):

| Limit | Value | What happens |
|---|---|---|
| clients | 6 | the 7th is told "this game is full" and closed |
| lines from a client | 40 a second, bursts of 80 (token bucket) | lines over the limit are dropped |
| line length | 200 characters | longer lines are dropped |
| a line without a newline | 4 096 bytes | the client is dropped |
| a client that does not read | 1 MB queued for it | dropped |
| a client that sends nothing | 20 s (stations send a heartbeat every second) | dropped |
| a web browser (`GET /`) | — | dropped |
| heartbeats `$MIRROR` | at most one a second passed on | the rest are dropped |

---

## 4. Inside the sockets

**TCP is a byte stream, not messages.** One `send()` of a 300-byte cycle may
arrive as several `recv()`s of any size, and two lines may arrive in one. So
every reader keeps a buffer, appends what `recv()` returns, and cuts complete
lines at `\n`; the rest waits for the next `recv()`. Every frame ends with
`\n`, so a line is the unit everywhere.

**The Link (every station).** One background thread:
1. `select([sock], [], [], 0.1)`: sleep until bytes are waiting (or 0.1 s pass).
2. `recv(65536)`: take everything that is there.
3. If it got fewer than 64 bytes, sleep 3 ms. Wokwi sends about one byte a TCP
   packet (measured: 43 686 reads for 52 KB in 20 s), and without this pause the
   thread would wake 2 000+ times a second and take Python's interpreter lock
   from the drawing. 3 ms lets ~35 bytes gather.
4. Cut lines and put them on a thread-safe queue.

Tk's main thread takes lines off that queue every 5 ms (`_poll`). Writing
(`Link.write`) happens on the main thread, under a lock, with a 0.2 s write
timeout so that a stalled peer can never freeze the window.

**Nagle's algorithm and `TCP_NODELAY`.** By default TCP holds back a small packet
while an earlier one is unacknowledged, hoping to merge them. Together with
delayed ACKs on the other side, that can hold a key frame back for up to
~200 ms. Every socket here sets `TCP_NODELAY`, so each `send()` leaves at once.

**The relay's sockets (host).** One thread runs a loop around `select()` over:
- the listening TCP socket (a new client is waiting to be `accept()`ed),
- the UDP socket (a search datagram arrived),
- every client socket for reading,
- the client sockets that have something queued, for writing.

`select()` returns after at most **5 ms**. That bounds how long a cycle from the
board waits before going out (it was 20 ms before 2026-12-02). Every socket is
**non-blocking**:
- `recv()` returns what is there, or raises `BlockingIOError`;
- `send()` writes what fits in the kernel's send buffer and returns how much
  went out; the rest stays in the client's buffer for the next round.

So a slow laptop never blocks the others or the board. Its buffer just grows
until the 1 MB limit drops it. The listening socket uses
`SO_EXCLUSIVEADDRUSE` on Windows, so a second host on the same PC fails loudly
instead of sharing the port. The UDP socket has `SIO_UDP_CONNRESET` switched off.
Otherwise Windows reports an ICMP "port unreachable" from an earlier datagram as
an error on the next `recvfrom()`.

**Where the bytes queue.** From the board to a laptop's screen, bytes can wait
in:
1. the board's 256-byte TX ring;
2. Wokwi;
3. the host's kernel receive buffer;
4. the Link's line buffer, then its queue (≤ 5 ms);
5. the relay's per-client buffer (≤ 5 ms);
6. the host's kernel send buffer, then the network;
7. the laptop's kernel receive buffer;
8. the laptop's Link and queue.

In practice each is near-empty: the board sends ~3.3 KB/s and every hop is
faster than that.

---

## 5. The serial line and the frames

### 5.1 Lines and checksums

Everything is ASCII text, one line per message, ending in `\n`. Lines starting
with `$` are **frames**:

```
$KEY,w,1*2A
 └─body─┘ └ checksum: XOR of every byte between $ and *, as two hex digits
```

A frame whose checksum does not match is dropped, both on the board (counted as
`bad $ lines` in `stats`) and on the PC. Any other line is text: replies, the
banner, health reports. The station prints text lines in its console.

### 5.2 From the PCs to the board

| Line | Meaning |
|---|---|
| `$KEY,<key>,1*CS` / `$KEY,<key>,0*CS` | a key pressed / released. Keys: `w a s d` (fly), `UP DOWN` (tilt the gun), `LEFT RIGHT` (turn), `SPACE` (fire), `1`–`5` (altitude), `q e` (a band down / up), `t` (dance) |
| `$MIRROR,1*CS` | the station's heartbeat, once a second (keeps a relayed player marked online) |
| `name <you>`, `team <station>`, `who`, `join`, `leave`, `help` | the lobby |
| `start`, `test`, `reset` | the host (player 0) only |
| `stats`, `health`, `scan`, `hang <task>`, `spin <task>`, `reboot`, `quiet`, `loud` | the system shell |
| `@1 <line>`, `@2 <line>` | any of the above, from player 2 or 3 (added by the relay) |

Keys are sent the way a game wants them, not the way a terminal does. Each press
and each release is sent **twice, 60 ms apart**, because Wokwi's UART can lose a
received byte. While a movement key is held, its press is **repeated every
200 ms**. The board lets go of a held key that has not been repeated for
**600 ms** (`KEY_LIVE_MS`), so a lost release can never fly a drone forever.

### 5.3 From the board to the PCs: one cycle

The telemetry task sends a **cycle** about every 100 ms. It is taken from one
snapshot (under `app_lock`), so every drone and bullet in it is from the same
instant:

| Frame | Fields | When |
|---|---|---|
| `$ARN` | ms, phase (0 lobby, 1 countdown, 2 match, 3 over), countdown, play time, stations standing, winner, test | every cycle, first |
| `$TWR` | station, active, HP, place | a station that changed; all three every 10th cycle |
| `$PIK` | the three pickups live?, heal and upgrade timers | every cycle |
| `$DRN` | slot, alive, x, y, z, heading, forward and side acceleration, HP, flags, band, respawn, ammo, gun pitch, dance, cooldown | every drone, every cycle |
| `$DST` | slot, team, bot, kills, deaths, damage to stations, gun level | a drone whose numbers changed; all every 10th cycle |
| `$AEV` | type, a, b, value, x, y, z — `HIT KILL TOWER FALL SPAWN START GO OVER HEAL UPGRADE PICKUP` | each event since the last cycle |
| `$ABL` | id, team, x, y, z, level, … for up to 3 bullets a frame | the bullets in flight |
| `$AEN` | ms | last: the cycle is complete |

Then, less often:

| Frame | When |
|---|---|
| `$PLY` (who player p is), `$PLR` (the roster), `$LOB` (the lobby), `$RES` (the results table) | when they change, else every 2 s |
| `$CITY` (a building), `$TWP` (a tower), `$PKP` (a pickup point) | the map, round and round: 3 frames a cycle in the lobby, 1 every 3rd cycle in a match |
| `$ASY` | ms, idle ‰, task switches, I²C errors, OLED bytes, watchdog feeds, bytes received, receive errors (FE/NE/PE/ORE), bytes dropped, lines the shell handled | once a second |

Units: cm, tenths of a degree, cm/s². A match cycle is ~309 B on average
(432 B at the 95th percentile). Measured in a 3-player match, the board sent
3 271 B/s, **28 % of the line**.

---

## 6. On the PC: the station's picture and keys

`tools/station/station.py` is one Tk window: the 3D picture, the board's OLED as
a small panel, and a console. The game's picture is
`tools/station/views/l20_arena.py`.

### 6.1 The board's clock on the PC

Each cycle carries the board's time in ms (`$ARN`, `$AEN`). For every cycle the
view notes `arrival time on the PC − board ms`. The **smallest** value over the
last 10 s belongs to the least-delayed cycle, so it maps the board's clock onto
the PC's: `board now ≈ PC now − offset`.

### 6.2 Drawing the others: interpolate, or carry on

The picture shows the board's clock **50 ms behind "now"** (`LAG_MS`), on its own
steady clock, at the screen's frame rate:
- If two cycles enclose that moment, every drone and bullet is **interpolated**
  between them.
- If no cycle that new has arrived (the link stopped), everything is **carried
  on** past the newest cycle (`_carry`): each drone along its velocity and its
  tilt's acceleration, slowed by the board's own drag (0.6 /s), and toward its
  altitude band; bullets straight on at their speed. It stops carrying on after
  0.9 s.

The board does not send velocities. The view works them out from the last two
cycles' positions, plus half a cycle of the drone's acceleration.

### 6.3 Your own drone: predicted from your keys

Your drone does not wait for the board (`_predict`). Every frame, the view takes
the **newest state** the board sent for it, and flies it forward to "now" with
the board's own flight model, copied from `arena.c` in floating point:
- `fly()`: tilt toward the command with a 0.12 s time constant; acceleration up
  to 9 m/s²; drag; turning at 120 °/s, ramped from 30 % over 0.5 s; the gun at
  60 °/s within −22.5…+35°; climbing to the altitude band at up to 4 m/s;
- `collide()`: walls with 1.2 m of clearance, roofs, the towers' legs, the city's
  edge.

It replays **your keys** as they were at each moment, in 10 ms steps, at most
1 s ahead. Each key counts from when it would reach the board (30 ms after you
pressed it). A key sent while the link was stopped counts from when the link
came back, because that is when the board got it.

### 6.4 Smoothing the corrections

When new cycles arrive, a drone's true position may differ from what was drawn
(the board is the truth). The view does not jump. It keeps the difference and
lets it fade over ~0.12 s (`_smooth`). A drone that moved more than 8 m at once
(a respawn) is moved at once.

Measured through the PC stand-in with Wokwi-like link stops (0.43 s every 2.6 s):

| | before (2026-12-01) | now |
|---|---|---|
| your drone frozen on the screen | 15 times in 45 s | 0 |
| drawn vs the board's true position, median | 0.80 m | 0.03 m |
| a turn key → visible, worst | 610 ms | 78 ms |

### 6.5 Drawing

Tk's canvas has no GPU: every polygon and line is an item that Tk creates and
paints (25–70 µs each). So:
- only the 3D layer is redrawn every frame;
- the panels and the map's moving parts are redrawn 5 times a second;
- the station cards and the event feed only when they change;
- the masks, the key list and the map's buildings only when the window changes size.

Items are created with direct Tcl calls. There is **no frame cap**: the next
frame is scheduled 1 ms after the last one ends, so Tk still reads keys and the
link between frames. GRAPHICS sets the detail; AUTO picks it from the measured
frame rate (down under 24 fps, up over 48).

### 6.6 Keys

Click the picture, and keys go to the board as `$KEY` frames. Letters are
matched by the key's position, so a Russian or Uzbek keyboard layout works.
Losing focus releases every held key. **Space fires** (`$KEY,SPACE,…`; it was
Enter until 2026-12-04). Space only fires while the picture has the focus;
in the console box it types a space, as it should.

---

## 7. Inside the board: tasks, locks and drivers

### 7.1 The RTOS

`projects2026_arm/_lib/os.c`, the course's kernel:
- **preemptive, fixed priorities**: the highest-priority ready task always runs;
- **SysTick** every 1 ms wakes sleeping tasks;
- **PendSV** switches tasks: it saves r4–r11 on the old task's stack and loads the new one's;
- tasks run on PSP, interrupts on MSP;
- mutexes with **priority inheritance**, fixed-size queues, `os_delay_until()` for drift-free periods.

| Task | Period | Priority | Stack | Does |
|---|---|---|---|---|
| input | 10 ms | 6 | 160 words | buttons, stick and knob (ADC); the buzzer (TIM3) |
| app | 20 ms | 5 | 192 | the lobby and the match (`app_step` → `arena_step`) |
| shell | when a line ends | 4 | 368 | keys, the lobby's commands, the system commands |
| telem | 100 ms | 3 | 288 | one cycle of frames; `$ASY` once a second |
| display | 150 ms | 2 | 256 | the OLED: redrawn at most once a second, only on a change, 2 pages a pass |
| health | 250 ms | 1 | 272 | feeds the watchdog if input, app, display and telem all beat |
| idle | — | 0 | 64 | the kernel's; its time is the idle % |

Why this order is argued in [DesignReview.md](DesignReview.md) §2. Measured in a
3-player match: **73 % idle**, every stack ≤ 69 % used.

### 7.2 Shared data and locks

- **`app_lock`** guards the game: app (each step), the shell (each line that
  reaches the game), display (copying what the OLED shows) and telem (taking
  the snapshot). Each holds it briefly. The slow work happens outside it:
  drawing the OLED, and writing the frames.
- **`print_lock`** keeps whole lines and frames together in the UART.
- **`bus_lock`** guards I2C1 (the display, and the shell's `scan`).
- The board's controls pass from input to app with interrupts off for two lines.
  Button presses accumulate until app takes them, so none is lost.

### 7.3 The UART driver (`uart.c`)

**Receiving.** USART2's interrupt (priority 1, above the kernel) runs for every
byte:
1. If the overrun flag (ORE) is set, clear it and count it. On an STM32, a set
   ORE stops reception until it is cleared. The framing, noise and parity flags
   (FE, NE, PE) are cleared and counted too (`rx errors` in `stats`): the Wokwi
   board twice stopped receiving while it still sent, and a flag left set is
   one way a UART model can do that (2026-12-02).
2. Read the byte from RDR and put it in a **128-byte ring**. The ring is
   lock-free: only the ISR writes the head, only the shell writes the tail.
3. At the end of a line (`\n` or `\r`), or when the ring is full, put one
   **wake-up token** on a 1-slot queue, so the shell is woken once a line, not
   once a byte. A queue operation per byte cost ~200 instructions; in Wokwi
   that is longer than a byte's 87 µs, so bytes were lost.

The shell reads bytes from the ring. When the ring is empty, it blocks on the
token queue and uses no CPU.

**Sending.** A task writes a line into a **256-byte TX ring** and enables the
"transmit register empty" interrupt. That interrupt sends one byte each time,
and switches itself off when the ring is empty. A writer that finds the ring
full sleeps 1 ms at a time while it drains (`uart tx waits` in `stats`).

A compiler barrier sits between storing a byte and moving the index. Without
it, GCC -O2 stored the index first, and an interrupt in between sent a stale
byte (`$,RN` once in ~8 000 frames).

### 7.4 A line in the shell (`shell.c`, `app.c`)

The shell collects a line of up to 47 characters, then:
1. it tries the system commands (`stats`, `health`, `scan`, `hang`, `spin`,
   `reboot`, `quiet`, `loud`);
2. otherwise it hands the line to `app_line()` under `app_lock`:
   - a leading `@1 ` or `@2 ` makes it that player's (and marks them online);
   - a `$` frame goes to `arena_key()`, which checks the checksum and updates
     that player's held keys;
   - anything else is a lobby command.
3. A reply is printed after the lock is let go, so a busy UART never holds up the match.

### 7.5 The OLED

The display task copies a small struct of what the OLED shows (phase, clock,
the three stations' HP, your HP, ammo, gun level, altitude, players online)
under `app_lock`. It redraws only if that changed, and at most once a second.
It draws into the 1 KB framebuffer, then sends it over I2C1 (SSD1306 at 0x3C),
2 of the 8 pages per pass, skipping pages that came out the same. Wokwi's I²C
runs at ~100 kHz (~12.5 ms a page). Measured: 282 B per redraw, 0.97 redraws a
second.

### 7.6 The watchdog and the reset path

Each watched task (input, app, display, telem) increments its own heartbeat
counter once a pass. Every 250 ms health checks that all four moved:
- **All moved:** feed the IWDG (1 s timeout) and toggle LD4.
- **One is missing:** print `missing: <task>` and do not feed. On a real board
  the IWDG resets the chip within 1 s.
- **Still alive 1.1 s after the last feed:** Wokwi has no IWDG, so health resets
  the board itself (`board_reset()`). That switches back to the main stack first,
  because Wokwi's reset did not.

At boot, `clean_start()` stops SysTick, clears the interrupt controller, resets
the peripherals and switches the ADC off by the book. Wokwi's software reset had
left them running.

Measured (R8): `hang app` → `missing: app` at 281 ms, reset at 1 265 ms, banner
at 1 312 ms, game frames again at 1 765 ms.

---

## 8. The game step

`arena_step()` in `arena/arena.c` runs every 20 ms under `app_lock`. It is
integer-only: millimetres, 1024ths of a turn, a sine table. Wokwi's slow CPU
and the M0+'s lack of an FPU make floats expensive.

1. **Keys → controls** for each player: forward/back, sideways, turn, gun
   tilt, fire, altitude band (`key_ctl`), plus the board's stick for player 0.
2. **Flight** (`fly`), for each drone that is alive:
   - the tilt eases toward the command (τ 120 ms), giving up to 9 m/s² of
     acceleration in the direction the drone faces;
   - drag of 0.6 /s limits the speed to ~15 m/s;
   - turning at up to 120 °/s, ramped in over 0.5 s;
   - the gun tilts at 60 °/s;
   - the altitude moves toward the band (6, 12, 18, 24, 30 m) at up to 4 m/s.
3. **Walls** (`collide`): the city is 49 blocks of up to 4 buildings. A drone is
   tested only against the buildings of its own block (the streets are wider
   than the 1.2 m clearance), so a test costs at most 4 boxes. Into a wall: stop
   that axis. Onto a roof: stay on it. Also the towers' legs and the city's edge.
4. **Firing**: Space held, with a round in the magazine (8) and the 0.45 s
   cooldown over. A bullet starts 0.4 m ahead at 40 m/s plus the drone's speed,
   tilted with the gun, and lives 1.1 s (44 m).
5. **Bullets** (`bullets`): each moves; then the segment it travelled this
   step is tested against every drone (`seg_near3`, closest approach within
   **2 m**) and every tower's core. Swept tests, so a fast bullet cannot pass
   through a target between two steps. The tests work in 8 mm units, so every
   product fits in 32 bits (no 64-bit maths on an M0+).
   - A drone hit loses 15 HP; at 0 it is shot down, and comes back 2 s later
     at its station if the station stands.
   - A station's core hit loses 10/15/20 HP, by the shooter's gun level.
6. **Pickups and stations**: an upgrade every 5 s (gun level 2, then 3, lost
   when shot down) and heals every 3 s (+40 HP, at most 2 at once), over the
   centre. Stations mend +5 HP every 1.5 s. A station at 0 HP falls, and its
   drones fall with it.
7. **The end**: the last station standing wins; after 10 minutes the stations
   still standing are ranked by HP. Events (hits, kills, falls) go into a queue
   for the next telemetry cycle.

---

## 9. A key's journey, with times

Player 2 presses W on laptop 2:

| Step | Where | Time |
|---|---|---|
| 1 | Tk's key event → `$KEY,w,1*CS` written to the socket (and again 60 ms later) | < 1 ms |
| 2 | the LAN to the host (Wi-Fi) | ~1–10 ms |
| 3 | the relay reads it (`select`, ≤ 5 ms), adds `@1 `, writes it to Wokwi | ≤ 5 ms |
| 4 | Wokwi delivers 22 bytes at 115 200 baud to USART2; the ISR fills the ring; the shell wakes at `\n` | ~2 ms (+ up to ~450 ms if Wokwi's link is stopped) |
| 5 | the shell → `app_line` → `arena_key`: W is held for player 1 | < 1 ms |
| 6 | app's next step flies the drone with it | ≤ 20 ms |
| 7 | telemetry's next cycle sends it in `$DRN` | ≤ 100 ms |
| 8 | Wokwi → host Link → relay → LAN → laptop 2's Link | ~5–15 ms |
| 9 | laptop 2's view, next frame | ~10–40 ms |

The board's own measurement (`stats`, steps 4–7) was 55 ms on average and
153 ms at worst, over 358 keys. Laptop 2's **own** drone does not wait for steps
2–9: it is predicted from the key at once (§6.3), and corrected when step 9
brings the board's answer.

---

## 10. When things go wrong

| What | What happens |
|---|---|
| A task hangs | health stops feeding the watchdog; the board resets in ~1.3 s (Wokwi) or ≤ 1 s (IWDG on silicon) and comes back to the lobby |
| A damaged line | the checksum fails; it is dropped and counted (`bad $ lines`) |
| A lost key release | the key lets go by itself after 600 ms; every release is also sent twice |
| A laptop drops out | the relay sends `@p leave`; the drone hovers; the next laptop takes the place |
| The host's station restarts | laptops reconnect (they search again after 3 failed tries); the relay re-sends `@p join <name>` if the board forgot them |
| Wokwi's link stops | the board plays on; the stations carry everything on and predict your drone, then ease into the board's state |
| The OLED is missing | the banner says so; the game and the stations run on |
| Too many laptops | the relay takes 6 connections: the first 2 play, the next 4 watch; a 7th is told the game is full |

---

## 11. Where everything is

| File | What |
|---|---|
| `host_game.bat` | host: build, start the station `--host`, instructions for Wokwi (`browser` for the OLED-only browser route) |
| `join_game.bat` | players 2 and 3: `station.py --join --name <name> [host IP]` |
| `build.bat` | compile and link the firmware (zero warnings expected) |
| `Main.c` | the tasks, priorities, stacks, printing, health, reset |
| `app.c`, `app.h` | the lobby, players, telemetry cycles, the OLED summary |
| `arena/arena.c`, `arena.h` | the game's rules (also a PC DLL for `arena/server.py` and the tests) |
| `uart.c`, `oled.c` | this project's fixed copies of the course's UART and OLED drivers |
| `shell.c`, `health.c`, `wdog.c`, `prof.c` | commands, watchdog bookkeeping, IWDG, the `stats` clock |
| `wokwi.toml`, `diagram.json` | the Wokwi board, and serial port 4000 |
| `host/` | host tests: `test_health.c`, `test_app.py`, `test_relay.py`, `test_fuzz.py`; `sitl.py` (the firmware's C on the PC, TCP 4001) |
| `tools/station/station.py` | the station: `Link` (serial / TCP), `Relay` (`--host`), `find_server` (`--join`) |
| `tools/station/views/l20_arena.py` | the 3D city, the clock, carrying on, prediction, smoothing |
| `docs/` | Proposal, DesignReview, Measurements, this file, the Report |
