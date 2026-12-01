# 20 - Drone Shooting Range

A copy of [19_Final_Project](../19_Final_Project/) with a game in its `app.c`.
You fly lesson 14's drone over an 80 m × 52 m shooting range and shoot down
enemy drones that appear downrange at five altitude bands. The ground station
draws it all in 3D: a chase camera behind your drone, the enemy, your tracers
and the explosions.

The course's week-1 and week-2 hand-ins are in [docs/Proposal.md](docs/Proposal.md)
and [docs/DesignReview.md](docs/DesignReview.md).

The firmware does all the work: flight, enemy, bullets, hits and score. The
station only draws what the board reports, which is the course's rule: **the
board computes, the PC draws.**

## Run it

```
cd projects2026_arm\20_Drone_Shooting_Range
build.bat                                   # FLASH 24432 B / 32 KB, RAM 11376 B / 12 KB, zero warnings
```

Then, in VS Code, start the simulation from the **Wokwi extension**. The
browser route (`simulate.bat`) shows only the OLED, because it cannot reach the
station.

1. F1 → **Wokwi: Select Config File** → this folder's `wokwi.toml`
2. F1 → **Wokwi: Start Simulator**, and keep the Wokwi tab visible
3. From the repository root: `uv run tools/station/station.py`, or
   `python tools\station\station.py` if uv is not installed

The station connects to Wokwi on port 4000 (`rfc2217ServerPort` in
`wokwi.toml`). The first `$RNG` frame switches it to the range view
(`tools/station/views/l20_range.py`). Click the picture so the keyboard goes to
the board, then press `a`.

### Without Wokwi: the PC stand-in

```
python projects2026_arm\20_Drone_Shooting_Range\host\sitl.py           # terminal 1
python tools\station\station.py --port socket://localhost:4001          # terminal 2
```

`host/sitl.py` compiles the **same** `app.c` with the PC's gcc, together with
`_lib`'s key decoder and OLED mirror, into `sitl.dll`. It then runs that code on
`Main.c`'s schedule and serves the station on TCP. The game and the keys are the
firmware's; only the RTOS, the UART and the pins are Python's.

## Multiplayer: Power Station Wars

Up to three players on separate PCs, each defending a power station (Yandex,
Beeline, Ucell) on a tower above a city, plus 0 to 2 bots a station set by
the administrator; the bots hunt drones, players first, and hit a station once
for every 3 hits on drones. Gun upgrades and heals appear over the centre, the
stations mend themselves, and the station's top bar picks the graphics (auto,
low, medium, high), the frame cap (15, 30, 45) and the music (off, low,
high: a lobby tune, a match tune, a fanfare for the winner). Keys: W A S D fly, arrows aim, Enter
fires, T dances. One PC runs the server, and every player runs the station,
which finds the server on the network:

```
python projects2026_arm\20_Drone_Shooting_Range\arena\server.py                    # the server PC
python tools\station\station.py --join --name <you>                                  # every player
```

The rules, the admin's commands and the keys are in [arena/README.md](arena/README.md).
The firmware does not change: `arena/` is not compiled into it.

## Controls

| Key (station) | Board | Does |
|---|---|---|
| ↑ ↓ | joystick | tilt forward / back: the drone travels (`a = g·tan(tilt)`) |
| ← → | joystick | turn: 30 % rate at first, full 120 °/s after 0.5 s held, so a tap aims finely. In STRAFE mode, slide sideways |
| `a` | button A | start a round; **hold to fire** |
| `s` | joystick SEL | TURN ↔ STRAFE |
| `1`-`5` | knob | altitude band: 2, 4, 6, 8, 10 m |
| `b` | button B | restart the round |

## The rules

- A round lasts **2 minutes**, and you have **3 lives**.
- **Bullets fly level** at your altitude, at 30 m/s, and reach 27 m. To hit a
  drone you must be at its band. The station marks drones at your height with
  green corner brackets, and the crosshair turns red with **LOCK** when one is
  in the line of fire.
- **12 rounds** a magazine, 6 a second, then a 1.2 s reload.
- Every **8 kills is a new wave**: more drones at once (4, then up to 8), each
  15 % faster.

| Enemy | Moves | Points | From wave |
|---|---|---|---|
| HOVER (yellow) | holds a point, bobs 0.3 m | 10 | 1 |
| PATROL (orange) | sweeps east-west across the range | 20 | 1 |
| ORBIT (purple) | circles a point, 3.5-6 m radius | 30 | 2 |
| HUNTER (red, pulsing ring) | flies straight at you; if it reaches you, you lose a life | 50 | 3 |

Each kill also scores +5 for every wave after the first.

## How it is built

| File | What |
|---|---|
| `app.c`, `app.h` | **the game.** Integer-only: millimetres in `int32`, angles 1024 to a turn through a 65-entry sine table, a swept-segment hit test (a bullet moves 0.8 m a step and would jump over targets otherwise) |
| `Main.c` | lesson 19's template, with two changes: telemetry sends a whole **cycle** of frames from one snapshot, and `$SYS` is renamed `$RSY` (lesson 19's view claims `SYS`, and the station would pick that view) |
| `shell.c`, `sys.h`, `health.c`, `wdog.c`, `prof.c` | lesson 19's template, unchanged except for the help text |
| `host/test_app.c`, `host/run.bat` | 35 host checks: flight, the gun, a bot that plays whole rounds, hunters, determinism, 30 minutes of fuzzing, the OLED, telemetry |
| `host/sitl.py`, `host/sitl_shim.c` | the PC stand-in (above) |
| `../../tools/station/views/l20_range.py` | the 3D view |

Why integers? Lesson 13 froze in Wokwi because Wokwi's CPU runs several times
slower than silicon. Soft float costs about 50-100 cycles an operation on this
M0+, so the game step is kept cheap.

### The frames, every 100 ms

```
$RNG,ms,state,x,y,z,hdg,af,ar,score,ammo,hp,left,wave,kills,shots,best,flags,band
$TGT,slot,kind,x,y,z                      one per live enemy drone
$REV,type,slot,kind,pts,x,y,z             HIT RAM WAVE START OVER
$BUL,id,x,y,z[,id,x,y,z[,id,x,y,z]]       live bullets
$END,ms                                   the cycle is complete
$RSY,ms,idle,switches,i2c,oled,feeds      once a second
```

Units are cm, 0.1°, cm/s², and `left` in 0.1 s. `flags`: 1 strafe, 2 reloading,
4 just hit. A cycle is about 500 B, roughly 45 % of 115 200 baud. The view draws
100 ms in the past, interpolating between the last two cycles, so motion is
smooth at 30 frames a second.

## Status (2026-11-15)

- `build.bat`: zero warnings, FLASH 24 432 B (74.6 %), RAM 11 376 B (92.6 %).
- `host\run.bat`: 35 of 35 checks pass.
- The station view was driven end to end on the PC through `sitl.dll`. A bot
  pressing only station keys flew whole rounds (30 kills, waves 1-4, hunters,
  game over). There were no view errors, and a draw took ~11 ms (the budget is
  33 ms). `sitl.py` was checked over TCP: `$FB` mirror, telemetry, and `$KEY`.
- **Not yet watched running in Wokwi.** Untested there: the telemetry load
  (~500 B every 100 ms through a 256 B TX ring) and how much Wokwi's slower CPU
  slows the game.
- This folder has no `Slide.md`, so the course website does not publish it.
