# Measurements — 2026-12-02, the final build in Wokwi

Requirements R1–R9 of [Proposal.md](Proposal.md), measured on the build that is
demonstrated: three players, no bots (`AR_BOTS_PER_TEAM 0`), drone hit radius
2 m. The raw evidence is [measurements-2026-12-02.log](measurements-2026-12-02.log)
(the board's text output and every command sent, with times).

## Method

- **Where:** the Wokwi VS Code extension on the host PC, the firmware `Main.elf`
  from `build.bat` (zero warnings). The PC talked to the board through Wokwi's
  serial port, TCP `localhost:4000`, with no station running, so nothing else
  was drawing on the PC's CPU.
- **The match:** `reset`, `name Artur`, `@1 join Rustam`, `@2 join Jahongir` (players 2
  and 3 come in exactly as `station.py --host` relays them), `start`. `stats`
  was typed the moment `$AEV,GO` arrived, which clears its counters.
- **60 s of play:** all three drones flown at once by a script. Each player held
  W, turned right, fired (Enter held 1 s), backed up with S and turned left, on
  a 4.5 s loop, with the players offset by 1.3 s. Held keys were repeated every
  200 ms, as the station does. Bullets, hits and pickups happened as in a game.
- **R4 at the PC:** 20 altitude-key presses by player 1 (`2`/`3` alternately,
  2.9 s apart). For each one: the time from sending `$KEY,<band>,1` to the
  first `$DRN,0,...` that carries the new altitude band.
- **R5, R7:** every `$ASY` line (idle per mille) and every byte received
  between GO and the second `stats`. Each `$` frame's checksum was checked at
  the PC.
- **At 61 s:** `stats` and `health`. Then **R8:** `hang app`, with arrival
  times of every line that followed.
- **R9:** `host/test_fuzz.py` on the PC, the same C as the firmware.

The firmware was rebuilt once after this run, to correct one banner line
("bots 2 + start" → "start … test"). Only that string changed (flash
29 300 → 29 316 B), so the timing measured here applies to it.

## Results

| # | Requirement | Limit | Measured | Pass |
|---|---|---|---|---|
| R1 | `app` and `input` meet their deadlines over 60 s | `over` = 0, `late` ≤ 2 ms | input: over 0, late 0 ms; app: over 0, late 1 ms (6 096 and 3 048 runs) | ✅ |
| R2 | OLED kept current | ≥ 0.9 redraws/s; a change within 2 s | 59 redraws in 61.0 s = 0.97 /s | ✅ |
| R3 | I²C bytes per OLED frame | ≤ 1 088 B | 16 641 B in 59 redraws = **282 B** a redraw (unchanged pages are not resent) | ✅ |
| R4 | key → first frame that shows it, worst of 20 | ≤ 200 ms | **On the board** (`stats`): max 153 ms, average 55 ms over 358 key presses. **At the PC:** median 70 ms, max 359 ms; 2 of 20 over 200 ms | board ✅ / PC ❌ |
| R5 | CPU idle during play | ≥ 30 % | mean 73.3 % over 62 `$ASY` seconds, lowest second 70.2 % (`stats`: idle 73.3 %) | ✅ |
| R6 | every stack after the full demo | ≤ 75 % | display 176/256 words (68.8 %), shell 252/368 (68.5 %), health 178/272 (65.4 %), telem 188/288 (65.3 %), app 82/192 (42.7 %), idle 16/64 (25 %), input 36/160 (22.5 %) | ✅ |
| R7 | serial load, telemetry; frames lost | ≤ 60 %; 0 | 3 271 B/s = **28.4 %** of 115 200 baud; 5 053 frames, **0** with a bad checksum; `rx dropped` 0, `rx overruns` 0 | ✅ |
| R8 | a hung task → the board resets | ≤ 1 600 ms in Wokwi | `missing: app` at 281 ms, software reset at **1 265 ms**, banner at 1 312 ms, game frames again at 1 765 ms | ✅ |
| R9 | random input never breaks the game | 0 out-of-range states in 90 000 steps | 0 (seed 2026, 38 matches, 61 % of the time in a match) | ✅ |

### R4 at the PC: why two presses were slow

During the 61 s the link from Wokwi stopped **24 times**, for up to **484 ms**
each time (no cycle arrived for longer than 220 ms). Measured the same day with
nothing else running: Wokwi stops its serial link **in both directions** for
390–480 ms every 2.55–2.62 s. A key sent inside such a stop reaches the board
only when the link comes back (the board's own clock showed the change 265–434
ms after the key was sent). The two slow presses are those keys. The board's own
measurement, which starts when the key line arrives, never went above 153 ms.
No firmware change can shorten a stop that happens inside the simulator.
The station hides it on the screen instead; see [HowItWorks.md](HowItWorks.md), §6.

### Timing, estimated against measured

| Task | Design review estimate (silicon) | Measured in Wokwi, CPU | Worst run |
|---|---|---|---|
| input | 0.6 % | ~0 % (119 µs a run) | 235 µs |
| app | 1.5 % | 9.7 % (2.08 ms a run) | 3.0 ms (of a 20 ms period) |
| telem | 2 % | 8.5 % (10.2 ms a run) | 29.5 ms (waits for the UART) |
| display | 3 % + 49 % flush | 7.1 % (12.4 ms a run) | 63.5 ms (a 2-page I²C pass) |
| shell | < 0.5 % | 1.1 % | — |
| idle | — | **73.3 %** | — |

Wokwi runs this Cortex-M0+ several times slower than silicon, which accounts for
app and telem running 4–6× over their silicon estimates (the estimates assumed
silicon). The display's flush is far below the review's 49 % because the OLED
is redrawn at most once a second and unchanged pages are not resent (design
decision D1).

## Not verified, or open

- **After R8's reset** the board's first `stats`, sent ~10 s later over port
  4000, got no answer. A few seconds after that the board stopped sending too.
  Wokwi still listened on port 4000. `host_game.bat` warns that Wokwi pauses its
  simulation when its tab is hidden, so this may be the VS Code tab; it was not
  established. Earlier the same day, before any reset, the board once stopped
  taking input while still sending (84–90 % idle; no reply to `stats` over a
  raw socket or RFC 2217). The firmware's receive path was read through:
  `uart.c` clears ORE, the ring and the one-token wake-up have no lost-wake-up
  path, and `os_queue_get` checks and blocks with interrupts masked. The cause
  was not found. To repeat: after a Wokwi restart, run a match and `hang app`
  with the Wokwi tab visible, then type `stats`.
- `stats` shows `late 65535 ms` for **telem** and **display** after a match,
  where the lobby showed 1 ms and 25–26 ms. 65535 is the cap of the 16-bit field.
  `prof_begin()` computes `now - release` as unsigned, so a task that began
  before its release time would wrap to the cap. The kernel's wake-ups were read
  through and none can wake a sleeping task early, so the cause was not found.
  These two tasks are not part of R1.
- `health` reported **1 check starved** in the 61 s (the watchdog was fed 687
  times; nothing went missing). It did not lead to a reset.
- Not run on a real Nucleo board. Not yet played on three separate PCs (the
  three-laptop route is tested on one PC by `host/test_relay.py`, 24/24).
