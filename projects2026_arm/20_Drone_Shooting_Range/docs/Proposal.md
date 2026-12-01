# Proposal — Drone Shooting Range

```
TITLE:   Drone Shooting Range                         TRACK: A (game)
TEAM:    ______________________   ______________________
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
