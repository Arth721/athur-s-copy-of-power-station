# 20 - Power Station Wars, on the board

A copy of [19_Final_Project](../19_Final_Project/) whose `app.c` is a game for
three players on three laptops, no bots. Three power stations, **YANDEX**,
**BEELINE** and **UCELL**, stand on 40 m towers above a city. Each player defends one with
a drone (lesson 14's tilt-to-travel model) and attacks the others. The last
station standing wins.

**The STM32C031 runs the whole match in Wokwi**: the city, every drone, the
bullets, the pickups, and the lobby. The station on the PC only draws
it in 3D. That is the course's rule: **the board computes, the PC draws.**

The course's week-1 and week-2 hand-ins are in [docs/Proposal.md](docs/Proposal.md)
and [docs/DesignReview.md](docs/DesignReview.md). The single-player shooting
range this folder used to hold is kept in [range_v1/](range_v1/).

## Run it

```
cd projects2026_arm\20_Drone_Shooting_Range
build.bat                 FLASH 29 424 B / 32 KB, RAM 11 800 B / 12 KB, zero warnings
host_game.bat             (or: host_game.bat Aziz - your player name)
```

`host_game.bat` (called `simulate.bat` until 2026-12-02) rebuilds and starts
the station (`tools/station/station.py --host`). Its Python console starts minimised; leave it open. The station
says `waiting for socket://localhost:4000` and stays dark until Wokwi runs. Then:

1. In VS Code: F1 → **Wokwi: Select Config File** → this folder's `wokwi.toml`,
   then F1 → **Wokwi: Start Simulator**. Keep the Wokwi tab visible, because
   Wokwi pauses a hidden one.
2. The station connects to Wokwi on port 4000 (`rfc2217ServerPort`) by itself.
   Click the picture so the keys fly your drone, and type in the console box:
   `start` once a second player is in. Or type `test` for a match on your own.

By hand, from the repository root: `uv run tools/station/station.py --host`, or
`python tools\station\station.py --host` if uv is not installed.
`host_game.bat browser` is the old browser route: it shows the OLED only, because
the browser cannot reach the station.

### Players 2 and 3, on two more laptops

All three PCs must be on the same network (or the same VPN, such as Radmin). The host is the PC running Wokwi and
`station.py --host`. On the other PC, from the repository root (it needs
Python 3 with pyserial and the `tools/station` folder only):

```
projects2026_arm\20_Drone_Shooting_Range\join_game.bat Bob                 (Bob: your name)
projects2026_arm\20_Drone_Shooting_Range\join_game.bat Bob 192.168.1.20    if the network blocks finding it
```

`join_game.bat` (called `join.bat` until 2026-12-02) runs `station.py --join
--name Bob`. `--join` asks the network for the host (UDP 4100) and connects (TCP 4100). The
host's station prints its addresses when it starts. Windows may ask whether to
let Python through the firewall: allow it on private networks.

**Over a VPN such as Radmin VPN** (the laptops are not on one LAN): no code
changes, but always give the host's VPN address (`26.x.x.x` in the Radmin
window), because the UDP broadcast that finds the host does not cross the VPN:

```
projects2026_arm\20_Drone_Shooting_Range\join_game.bat Bob 26.12.34.56
```

Windows often files the VPN's network as *Public*, where the usual "allow"
does not apply. On the **host**, either tick *Public* too when Windows asks
about Python, set the Radmin network to Private, or allow inbound TCP and UDP
4100 for Python. A laptop that stays at `waiting for socket://26.x.x.x:4100`
is almost always the host's firewall. Every laptop needs the same version of
the repository (`git pull`).

How it works: the host's station passes each laptop's lines on to the board
with `@1 ` or `@2 ` in front, so `@1 $KEY,w,1*CS` is player 2's W key and
`@2 ...` player 3's. The first two laptops to connect play (Beeline, then
Ucell); a fourth connection only watches, and takes a player's place if one
leaves. The board's `$PLY` frames become each player's own `$YOU`. Details are under `Relay` in `tools/station/station.py`.

### Without Wokwi: the PC stand-in

```
python projects2026_arm\20_Drone_Shooting_Range\host\sitl.py                        terminal 1
python tools\station\station.py --port socket://localhost:4001 --host                terminal 2
```

`host/sitl.py` compiles the **same** `app.c` and `arena/arena.c` with the PC's
gcc into `sitl.dll` and runs them on `Main.c`'s schedule. It sends only what
115 200 baud carries, as the board would.

## Playing

| Who | Keys / controls |
|---|---|
| station | **W A S D** fly, **← →** turn, **↑ ↓** tilt the gun, **Space** fire (hold), **1-5** altitude 6-30 m, **Q E** one band down / up, **T** dance |
| the board (player 1) | joystick: fly forward / back and turn; **button A** fire; **knob** altitude |

| Command (console box) | Who | Does |
|---|---|---|
| `name <you>` | anyone | your name: Latin letters, digits, `_ -`, at most 12 |
| `team yandex` / `beeline` / `ucell` | anyone, in the lobby | move to a station no player has |
| `watch` | anyone, in the lobby | leave your station and watch |
| `who`, `help` | anyone | who flies for what; the commands |
| `start` | host | the match: 3, 2, 1, GO. Two stations need a player |
| `test` | host | a test match: one player is enough, every tower is a target |
| `reset` | host | back to the lobby |
| `stats`, `health`, `scan`, `hang`/`spin <task>`, `reboot`, `quiet`, `loud` | host | lesson 19's system shell (`reboot` was `reset`) |

The rules (they are in `arena/arena.h`):

- A **drone** has 100 HP, and a hit costs 15. A drone shot down comes back at
  its station 2 s later while the station stands, with its gun back at level 1.
- A **station** has 100 HP and mends +5 HP every 1.5 s. A hit on its core
  (26-34 m up) costs 10, 15 or 20 HP for gun level 1, 2 or 3. At 0 HP it falls,
  and its drones fall with it.
- **Over the centre**: a heal (+40 HP) at 12 m and at 24 m, every 3 s, at most
  2 at once; a gun upgrade at 18 m every 5 s.
- **No bots on the board** (2026-12-01): `AR_BOTS_PER_TEAM` is 0 in `app.c`,
  which leaves the bots' code out of the build (3.3 KB of flash, ~0.4 KB of
  RAM). `arena.c` keeps it for the PC: `arena/server.py` and
  `arena/test_arena.py` build with 0-2 bots a station, as before.
- After **10 minutes** the standing stations are ranked by HP.

## How it is built

| File | What |
|---|---|
| `arena/arena.c`, `arena.h` | **the match**: the city, flight, the tilting gun, damage, pickups, bots, telemetry. Integer C, sized for the board. `app.c` `#include`s it, so the board and `arena/test_arena.py` use the same rules |
| `app.c`, `app.h` | **the lobby**: three players (player 1 at the board, players 2 and 3 through `@1 ` and `@2 `), the host's commands, the results, the roster frames, the OLED, the board's controls and sounds |
| `Main.c` | lesson 19's template. Changes: `send_body()` writes `$`, body, `*CS` without printf; app runs at priority 5, the shell at 4; app has lesson 13's overrun guard; the OLED redraws at most once a second, outside `app_lock`, 2 pages a pass; `clean_start()` and `board_reset()` (below); `say()` uses `vsnprintf`, not stdout's `printf`; `$SYS` is `$ASY` |
| `shell.c` | lesson 19's system commands; everything else goes to `app_line()`. `stats` also prints R4's on-board latency and the OLED's redraws |
| `oled.c`, `oled.h`, `uart.c`, `uart.h`, `link.ld` | **this project's copies** of `_lib`'s files and the target's linker script (`build.bat` leaves `oled` and `uart` out of `LIBS`). See "Changed from the shared library" below |
| `health.c`, `wdog.c`, `prof.c`, `sys.h` | lesson 19's template |
| `host/sitl.py`, `host/sitl_shim.c` | the PC stand-in (above) |
| `host/test_app.py`, `test_relay.py`, `test_fuzz.py`, `test_health.c`, `run.bat` | host checks: 43 for the lobby and the match, 24 for the three-laptop route, R9's fuzz test (90 000 steps of random input), 2 for the watchdog |
| `arena/test_arena.py`, `arena/server.py` | 129 checks of the rules; the old PC server, which still builds the same `arena.c` into a DLL |
| `../../tools/station/views/l20_arena.py` | the 3D city view |

### Fitting it on a 32 KB / 12 KB chip

The PC version of `arena.c` needed ~10 KB of RAM. The board's version needs ~2 KB:

- **The city is 49 blocks of 5 bytes**: the layout, the inset and which buildings
  stand, plus four heights. That replaces 95 boxes of 20 bytes. A point is
  tested only against the buildings of its own block, because the streets are
  wider than any margin. So a test costs at most 4 boxes, not 95, which matters
  on Wokwi's slow CPU.
- **Bullets: 24 in flight, not 128**, with velocities in cm/s as `int16`.
  **Events: 12 a cycle.** **The drone packs into 64 bytes** (`int16` where the
  range allows).
- **No 64-bit arithmetic**: the hit tests work in 8 mm units, so every product
  fits 32 bits. The library's 64-bit divide would cost ~0.6 KB of flash.
- **Keys only for the 3 human slots.**
- **No heap** (`link.ld`): `malloc` is never called, so its 512 B went to the
  task stacks (R6).

RAM is 11 800 of 12 288 B (488 B free), including the linker's 1 KB
reservation for main()'s stack (the interrupts' stack too). Flash is 29 424 of 32 768 B
since the bots left the board build (it was 32 660, 108 B free).

### The frames

One cycle is ~0.6 KB on average (1.0 KB at the 95th percentile, measured over
a whole bots' match by `test_app.py`), ~10 a second. The match comes first in
a cycle, then the roster and the map:

```
$ARN,ms,phase,count_ds,play_ds,standing,winner,test
$TWR,team,active,hp,place       the towers that changed (all 3 every 10th cycle)
$PIK,heal12,upgrade,heal24,heal_ds,upgrade_ds
$DRN,slot,alive,x,y,z,hdg,af,ar,hp,flags,band,respawn_ds,ammo,pitch,dance_ds,cool_cs     every drone
$DST,slot,team,bot,kills,deaths,tdmg,lvl     a drone whose slow numbers changed (all every 10th cycle)
$AEV,type,a,b,v,x,y,z       $ABL,id,team,x,y,z,lvl[,...]       $AEN,ms
$PLY,p,slot,online,name            who player p is (the station makes it $YOU)   } when they
$PLR,slot,team,bot,online,name     the roster     $LOB,host,can_start,watching   } change, and
$RES,place,team,active,hp,bots,kills,tdmg,defender     after the match           } every 2 s
$CITY,i,n,x0,y0,x1,y1,h  $TWP,...  $PKP,...   the map: 3 frames a cycle in the lobby and the
                                    countdown, 1 every 3rd cycle in a match (the host's station
                                    keeps it and sends it whole to a player who joins)
$ASY,ms,idle,switches,i2c,oled,feeds,rx bytes,rx errors,rx dropped,shell lines   once a second
```

Units are cm, 0.1°, and cm/s². Slots 0-2 are the players' stations; slots 3-8
are the bots. The station keeps a tower's last `TWR` and a drone's last `DST`.

### Speed in Wokwi

Wokwi runs this Cortex-M0+ several times slower than silicon, so the board's
CPU, not the 115 200 baud line, set the pace. Measured over port 4000 in a
match with 2 players and 6 bots (`stats`, and `$ASY`'s idle):

| | cycles / s | idle | link | watchdog |
|---|---|---|---|---|
| before (snprintf frames, OLED every 150 ms under the lock) | ~6 | 0-5 % | 63-71 % | "missing: display" every few checks |
| after (2026-12-01) | ~10, at real speed | ~40 % | ~53 % | fed at every check |

What changed: `arena.c` writes its frames with a small integer writer (`wr_*`)
instead of `snprintf`; `send_body()` no longer formats each line a second time;
towers, the roster and the map go out when they change (or less often), and
`DRN` lost the slow fields to `DST`; the OLED is copied under `app_lock` and
drawn outside it, at most once a second and only when its numbers change, then
sent 2 pages a pass, skipping pages that came out the same. On the PC, the 3D
view draws on its own clock about 1.3 cycles behind the board, so cycles that
come unevenly still move smoothly.

230 400 baud was tried and dropped: Wokwi then lost received bytes (`who`
arrived as `wo`).

### Changed from the shared library

Found while measuring R1-R9 in Wokwi (2026-12-01). `_lib/` itself is left as
it was, since other lessons use it. The fixes live in this folder's copies:

- **`uart.c`, a compiler reordering.** `tx_put()` stored the ring's byte, then
  its index, but `tx_ring` is not `volatile`, so GCC -O2 stored the index first
  (`strh`, then `strb`, in `Main.elf`). An interrupt between the two sent a
  stale byte: 1 frame in ~8 000 came out as `$,RN` or `$4KP`. A compiler
  barrier fixes it. `_lib/uart.c` and lesson 08's `uart.c` have the same bug.
- **`uart.c`, a deadlock.** `_write()` enabled the transmit interrupt only after
  its last byte. A text longer than the 256-byte ring (`help`), written while
  the ring was empty, filled it and waited forever, holding `print_lock`, so
  everything that prints froze, the watchdog's software reset included.
  `tx_put()` now enables it before it waits. `_lib/uart.c` has this bug too.
- **`uart.c`, received bytes.** The interrupt put every byte in the RTOS queue
  (~200 instructions with interrupts masked). In Wokwi that is longer than a
  byte at 115 200 baud, and the next byte overwrote it: about 1 key line in 10
  arrived damaged. Bytes now go into a lock-free ring, and the shell is woken
  once a line.
- **`oled.c`**: `oled_flush_some()`, and pages drawn again with the same pixels
  are not sent again (lesson 19's Lab Part 5, the frame-cost contest, cuts
  those bytes by hand, so `_lib` keeps the old behaviour).
- **`Main.c`, after a reset.** In Wokwi, `NVIC_SystemReset()` from a task
  restarted the core without resetting the peripherals or the stack pointer
  choice, and the board stopped two lines into the next boot.
  `board_reset()` switches back to MSP first, and `clean_start()` stops
  SysTick, clears the NVIC, resets the peripherals and switches the ADC off by
  the book. On silicon all of this changes nothing.

## Requirements R1-R9 (docs/Proposal.md), measured 2026-12-02

On the build that is demonstrated (three players, no bots), in Wokwi: a
3-player match (players 2 and 3 joined as `@1`/`@2`), 61 s after GO, measured
over port 4000 with no station running. Method and raw log:
[docs/Measurements-2026-12-02.md](docs/Measurements-2026-12-02.md).

| # | Requirement | Limit | Measured | Pass |
|---|---|---|---|---|
| R1 | app and input on time | `over` 0, `late` ≤ 2 ms | over 0; app late 1 ms, input 0 ms | yes |
| R2 | OLED kept current (reworded) | ≥ 0.9 redraws/s; a change within 2 s | 59 redraws in 61.0 s (0.97/s) | yes |
| R3 | I²C bytes per OLED frame | ≤ 1 088 B | 282 B a redraw (16 641 B / 59) | yes |
| R4 | key → first frame showing it, worst of 20 | ≤ 200 ms | on the board: max 153 ms, avg 55 ms (358 keys); at the PC: median 70 ms, max 359 ms, 2 of 20 over 200 ms | on the board yes; see below |
| R5 | CPU idle during play | ≥ 30 % | 73.3 % (lowest second 70.2 %) | yes |
| R6 | every stack after the full demo | ≤ 75 % | max 68.8 % (display 176/256 words) | yes |
| R7 | serial load, telemetry; frames lost | ≤ 60 %; 0 | 28.4 %; 0 bad of 5 053 | yes |
| R8 | hung task → reset | ≤ 1 600 ms in Wokwi | `hang app`: reset at 1 265 ms, banner at 1 312 ms, the game back at 1 765 ms | yes |
| R9 | random input never breaks the game | 0 out-of-range states | 0 in 90 000 steps (`host/test_fuzz.py`) | yes |

The 2026-12-01 figures, from the 8-drone build (2 players + 6 bots): R5 40.3 %
idle, R7 53.4 %, R4 on the board 101 ms max, R8 1 468 ms; all passed the same way.

**R4 at the PC.** The slow presses all fell where Wokwi held the serial output
back for ~400 ms and then delivered several cycles at once, 16 ms apart, while
the board was 28-49 % idle. The simulator paused, not the board, so the board's
own measurement (`stats`) is the fair number. Not verified on silicon.

**Measured again 2026-12-02** (port 4000, no station, lobby): Wokwi stops the
serial link **both ways** for 390-480 ms every 2.55-2.62 s, like clockwork.
The board's clock keeps real time (game ms per wall ms 1.00), and the cycles
held back arrive together afterwards. A key sent at a calm moment changed the
board's state within ~50 ms of the board's own clock; a key sent inside a
stall changed it only 265-434 ms later - the board did not have it until the
link came back. So no firmware change can bring R4 at the PC under 200 ms in
Wokwi. The station now hides the stalls on the screen instead (your drone is
predicted from your keys, the rest carried on; `tools/station/views/l20_arena.py`,
LAG_MS): through `host/sitl.py` behind a proxy that stops the link the same
way, your drone froze on the screen 15 times in 45 s before and 0 after,
drawn 0.80 m (median) from where the board had it before and 0.03 m after,
and a turn key showed in 172 ms (worst 610) before and 78 ms (worst 78)
after. R4 as written measures the telemetry's arrival, which this does not
change.

## Status (2026-12-04)

- `build.bat`: zero warnings, FLASH 29 424 B (89.8 %), RAM 11 800 B (96.0 %),
  three players and no bots. **Space fires** (it was Enter until 2026-12-04).
- The hand-ins are in `docs/`, listed against Lab 19's checklist in
  [docs/README.md](docs/README.md): Proposal (with the updated plan),
  DesignReview (the system as built; the week-2 one is kept), Measurements,
  HowItWorks (how every part operates), Report (.md and .pdf), Demo (the B5
  script and what goes on the presentation's slides).
- `host\run.bat`: 2 + 43 + 24 checks and R9's fuzz test pass.
  `arena\test_arena.py`: 129 of 129 (docs/host-tests-2026-12-04.txt).
- 2026-12-04: the UART also clears and counts framing/noise/parity errors, and
  `$ASY` reports the receive counters; `stats`' `late` no longer shows 65535
  (an early wake-up wrapped as unsigned; now counted as 0 late). Built and
  host-tested; not yet run in Wokwi.
- **Watched running in Wokwi** (2026-12-01): lobby, a match with bots, the
  system commands, `hang app` and the reset after it. 2026-12-02: a 3-player
  match, R1-R9 above. Open: the board twice stopped taking input that day
  (see docs/Measurements-2026-12-02.md, "Not verified").
- The three-laptop route checked on one PC (`host/test_relay.py`: the board's
  C behind TCP, the real `Relay`, two clients found by UDP). Not yet played
  across real PCs, and not run on a real Nucleo board.
