# Proposal — Drone Shooting Range → Power Station Wars

```
TITLE:   Power Station Wars (was: Drone Shooting Range)   TRACK: A (game)
TEAM:    Artur An (U2310033)   Adilov Rustam (U2310020)   Abdurahimov Jahongir (U2310012)
DATE:    2026-11-25, plan updated 2026-12-02 (below)
```

Team size: Lab 19 B1 says teams of 1–2. This team has three members, which
must be agreed with the instructor.

## Updated plan (2026-12-02): what is in and out for the final

Lab 19 asks for this in week 4 ("Updated plan: what is in / out for the
final"). The original plan stays below, unchanged, so the change can be seen.

**What happened.** The MVP and target below were built and tested first: the
single-player shooting range, 35/35 host checks (2026-11-15; kept in
[`range_v1/`](../range_v1/)). The stretch, Power Station Wars, was then built on
the PC (2026-11-22) and moved onto the board (2026-11-29), replacing the range
in the firmware: the 12 KB of RAM holds one game, not both. The bots were then
taken off the board (2026-12-01) so that three people on three laptops play
each other. **What is graded is therefore Power Station Wars**, with the
original requirements R1–R9 measured on it ([Measurements-2026-12-02.md](Measurements-2026-12-02.md)).

**One sentence (final).** It lets three players on three laptops each defend
a power station by flying a drone over a city and shooting the other stations'
cores. A small microcontroller runs the whole match in real time: flight,
bullets, hits, pickups and the lobby are on the board, and the PCs only draw it
in 3D and send keys.

**MVP (final)**
1. Three players each fly a drone from their keys: the host at the board
   (keys, or the board's stick, button A and knob) and two more laptops through
   the host (`join_game.bat`). The OLED shows the match clock, the stations' HP,
   and the host's HP, ammo, gun level and altitude.
2. A bullet that passes within 2 m of an enemy drone hits it (−15 HP; at 0 it
   is shot down and returns 2 s later). One that passes through a station's core
   hits the station (−10/15/20 HP by gun level). The 3D view, its event feed and
   the results table show it.
3. The match ends when one station is left (or after 10 min, ranked by HP); a
   results table follows, and the host types `start` for the next.

**Target (final demo)**
- Pickups over the centre: a gun upgrade (levels 2, 3) every 5 s and heals
  (+40 HP) every 3 s, at most 2 at once. Stations mend +5 HP every 1.5 s. The
  gun tilts −22°…+35°. A magazine is 8 rounds, a reload 2 s, 0.45 s between
  shots. A spawn shield.
- The station draws the city in 3D from the board's telemetry (`$ARN $TWR $PIK
  $DRN $DST $AEV $ABL $AEN`, ~10 cycles a second). It hides Wokwi's link stops:
  your drone is predicted from your keys and the rest is carried on.
- Every requirement measured in Wokwi on this build; the fault demo shown live.

**Stretch (final)**
- Run on a real Nucleo-C031C6 board (not done).
- Bots on the board (done 2026-11-29, then removed on purpose for three human
  players; they remain in `arena.c` for the PC version and its tests).

**Out, from the original plan:** four enemy kinds, waves and hunters, three
lives, the best score kept across rounds, the 12-round magazine with a 1.2 s
reload, the `$RNG $TGT $REV $BUL $END` telemetry, and `b` to start a round. All
of these are in `range_v1/`, which is not the firmware that is built.

**Requirements:** R1–R9 below are unchanged and apply to the final game. R2 was
reworded on 2026-12-01 (see its note). R4 is measured from `$KEY` to the first
`$DRN` frame that shows it, as written.

---

# The original plan (week 1, 2026-11-25)

```
TITLE:   Drone Shooting Range                         TRACK: A (game)
TEAM:    (see above)
DATE:    2026-11-25
```

**One sentence.** It lets a player fly a drone over a shooting range and shoot
down enemy drones at five altitudes in two-minute rounds, so that a small
microcontroller is shown running a real-time game: physics, aiming and
scoring on the board, and a 3D picture of it on the PC.

## MVP (demo week 4, end to end, in Wokwi)

1. The drone flies from the station's keys (or the board's stick) and the OLED shows it on the range map.
2. A shot hits an enemy drone at the same altitude: the kill and the score appear on the OLED and in the station.
3. A round ends after 2 min or 3 lives lost; `b` starts the next one.

## Target (final demo)

- Four enemy kinds (hover, patrol, orbit, hunter), waves every 8 kills, hunters that ram, a 12-round magazine with a 1.2 s reload, the best score kept across rounds.
- The station draws the range in 3D from the board's telemetry (`$RNG $TGT $REV $BUL $END`, 10 Hz).
- Every requirement below measured in Wokwi, and the fault demo shown live.

## Stretch (only after the target is done, tested and measured)

- **Power Station Wars**: 3 players on separate PCs over the LAN, 0–2 bots a station (`arena/`, runs on the PCs, not the board).
- Then, if time allows: the arena's rules moved onto the board, with the PC as a relay only.
  *(Done, and now the graded game: see the updated plan above.)*

## Requirements

| # | What is measured | Unit | Limit | How |
|---|---|---|---|---|
| R1 | `app` and `input` tasks meet their deadlines (20 ms, 10 ms) during 60 s of play | overruns; ms | `over` = 0; `late` ≤ 2 ms | `stats` after 60 s |
| R2 | OLED summary kept current (reworded 2026-12-01, see below) | redraws/s; s | ≥ 0.9 redraws/s during play; a change on the panel within 2 s | `stats`: `OLED redraws` ÷ span; design: ≤ 1 s to a redraw + ≤ 4 passes × 150 ms |
| R3 | I²C bytes per OLED frame | B | ≤ 1 088 (8 pages + window commands) | `stats`: `oled bytes` ÷ `flushes` |
| R4 | Key press → first telemetry frame that shows it, worst of 20 presses | ms | ≤ 200 | PC log: time `$KEY,w,1` was sent vs first `$DRN` with the new state; and on the board, `stats`' "key line in → its DRN out" |
| R5 | CPU left over during play | % idle | ≥ 30 | `$ASY` idle per mille, 60 s average |
| R6 | Stack use after the full demo | % of each stack | ≤ 75 every task | `stats` high-water marks |
| R7 | Serial link load, telemetry only | % of 115 200 baud | ≤ 60, and 0 frames lost | `stats` `uart tx waits`; station's bad-frame count |
| R8 | A hung task → the board resets | ms | ≤ 1 600 in Wokwi (software reset); ≤ 1 000 on silicon (IWDG) | `hang app`, then timestamps in the serial log |
| R9 | Random input never breaks the game | out-of-range states | 0 in 30 min (90 000 steps) | host test [7] (fuzz) |

**R2, reworded (2026-12-01).** The first R2 asked for ≥ 4 OLED frames a
second. Measured in Wokwi, redrawing every 150 ms under the app's lock cost
~27 % of the CPU and starved the match (~6 telemetry cycles a second, 0-5 %
idle). The 3D station is the game's picture; the OLED is a summary for
whoever sits at the board. It is now redrawn at most once a second, only when
its numbers change, and that freed the CPU for R5.

**Hardware:** the app board as shipped (`diagram.json`), no added parts.

**Fault I will demonstrate:** `hang app` → health reports `missing: app` within
0.5 s, LD4 stops blinking, and the board resets (IWDG on silicon, a software
reset by the health task in Wokwi, which has no IWDG). The banner then names
the reset cause.

**Biggest risk and fallback:** Wokwi's I²C runs at ~100 kHz, so a full OLED
frame takes ~106 ms against a 50 ms display period. The display task may then
use all spare CPU and starve the shell (the station's keys) and health (the
watchdog). Fallback: the display sleeps at least as long as its last flush
took (lesson 13's overrun guard), and the shell's priority goes above the display's. See
the design review, decision D1.
