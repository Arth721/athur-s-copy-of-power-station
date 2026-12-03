# Design review — Power Station Wars (the system as built, 2026-12-02)

Track A (game). STM32C031C6 (Cortex-M0+, 48 MHz, 32 KB flash, 12 KB RAM) on
the course's app board, in Wokwi. Built on lesson 19's template: the game is
`app.c` + `arena/arena.c`; `Main.c`, `shell.c`, `health.c`, `wdog.c`,
`prof.c`, and this folder's `uart.c` and `oled.c` are the platform.

This review replaces the one held in week 2 for the shooting range, which is
kept unchanged in [DesignReview-2026-11-25.md](DesignReview-2026-11-25.md).
Why the game changed: [Proposal.md](Proposal.md), "Updated plan". How the parts
work in detail: [HowItWorks.md](HowItWorks.md).

Every number is marked:
- **(meas.)** measured, with where it came from. Wokwi figures are from
  [Measurements-2026-12-02.md](Measurements-2026-12-02.md) unless said otherwise.
- **(est.)** estimated, and not measured.

---

## 1. Architecture

```
  LAPTOP 2, LAPTOP 3                 HOST PC                                      THE BOARD (in Wokwi, on the host PC)
  station.py --join                  station.py --host                            STM32C031C6
  (join_game.bat)                    (host_game.bat)
  ┌──────────────┐  TCP 4100 ┌──────────────────────────┐  TCP localhost:4000 ┌──────────────────────────────────────────┐
  │ 3D view      │◄─────────►│ Relay: lines to/from the │◄───────────────────►│ USART2 115 200 baud                      │
  │ keys→$KEY    │  UDP 4100 │ board, "@1 "/"@2 " added │ (Wokwi's serial     │  RX ISR → ring 128 B → shell (wake once  │
  └──────────────┘  (find)   │ Link: the serial line    │  port, rfc2217      │                         a line)          │
                             │ 3D view, keys→$KEY       │  ServerPort)        │  TX ring 256 B ← every printing task     │
                             └──────────────────────────┘                     └──────────────────────────────────────────┘

  On the board:
  ┌──────────┐ shared_pad (IRQ off,   ┌──────────┐  app_lock  ┌──────────┐ app_lock ┌──────────┐
  │  input   │ sticky edges) ───────► │   app    │◄──────────►│  shell   │          │  telem   │
  │ 100 Hz p6│ ◄─── sound mailbox ─── │ 50 Hz p5 │            │ on a line│          │ 10 Hz p3 │── frames ──► TX ring
  │ ADC, GPIO│   (one slot, newest)   │app_step()│            │ p4       │          │ snapshot │   (print_lock)
  │ TIM3     │                        │ = arena  │            │ $KEY,    │          └──────────┘
  └──────────┘                        │  _step() │            │ commands │                ▲ app_lock
                                      └──────────┘            └────┬─────┘          ┌──────────┐
                                                                   │ bus_lock       │ display  │── I2C1 (bus_lock) ──► SSD1306
                                                                   └── scan ───────►│ ~7 Hz p2 │
                                                                                    └──────────┘
  health (4 Hz, p1, the lowest): feeds the IWDG and blinks LD4 only if input, app, display and telem all beat;
                                 in Wokwi (no IWDG) it resets the board itself 1.1 s after the last feed.
```

### Shared data

| Data | Writer(s) | Reader(s) | Protection |
|---|---|---|---|
| `shared_pad` (board controls) | input | app | interrupts off for the copy (2 lines); button edges OR-ed in until app takes them |
| sound request | app (`app_sound`) | input | one-slot mailbox; `snd_req` written last; the newest request wins |
| the match (`s` in arena.c), players, keys | app, shell (`$KEY`, lobby) | display, telem | `app_lock` (mutex, priority inheritance) |
| I2C1 | display, shell (`scan`) | — | `bus_lock` (mutex) |
| UART TX ring | every printing task | the USART2 ISR | `print_lock` for writers (whole lines and frames); lock-free to the ISR: one writer of `tx_head`, one of `tx_tail`, a compiler barrier between data and index |
| UART RX ring | the USART2 ISR | shell | lock-free: the ISR writes `rx_head`, the shell `rx_tail`; one wake-up token a line through a 1-slot queue |
| `tel_quiet` | shell | telem | one writer, one byte |
| heartbeats | each task, its own counter | health | one writer each |
| `fault_hang`, `fault_spin` | shell | every watched task | one writer; read once per loop, holding no lock |

Events are never overwritten. Button edges accumulate, key frames are queued
in the RX ring, and game events go into a 12-entry queue that telemetry
empties every cycle. The sound mailbox is the one deliberate exception: if two
sounds are asked for within 10 ms, playing the newer one is right.

### One owner per peripheral

| Peripheral | Owner |
|---|---|
| GPIO buttons, ADC (stick, knob), TIM3 (buzzer) | input |
| PA5 (LD4), IWDG | health (IWDG started once in `main`) |
| TIM14 (microsecond clock for `stats`) | `prof.c`; the tasks only read it |
| USART2 | `uart.c`: the ISR, fed by the TX ring under `print_lock`; RX to the shell |
| I2C1 | display; the shell's `scan` shares it under `bus_lock` |

---

## 2. Tasks

| Task | Period | Priority | Work per run | Beats health? |
|---|---|---|---|---|
| input | 10 ms | 6 | read 3 buttons, stick and knob; play the buzzer | yes |
| app | 20 ms | 5 | `app_step()`: the lobby and `arena_step()` (flight, bullets with swept hit tests, pickups, towers) | yes |
| shell | on a line | 4 | `$KEY` frames, lobby commands (`join name team start test reset who`), `stats health scan hang spin reboot quiet loud` | no: it sleeps until a line comes |
| telem | 100 ms | 3 | snapshot under `app_lock`, then one cycle of frames written without it; `$ASY` each second | yes |
| display | 150 ms | 2 | copy what the OLED shows (under the lock); redraw at most once a second and only on a change; send 2 pages a pass | yes |
| health | 250 ms | 1 | check the 4 heartbeats; feed the IWDG and toggle LD4 if all beat | — (it is the checker) |
| idle | always | 0 | the kernel's; its ticks give `$ASY`'s idle | — |

**Why these priorities.**
- **input highest:** shortest period and tiny work (119 µs a run, meas.). A late sample means a late or missed press.
- **app second:** the match is a fixed 20 ms step, which keeps it deterministic. Host test `test_app.py` replays it. It has an overrun guard: a step that took longer than its period sleeps as long as it took, so a slow simulator plays in slow motion instead of starving everything below it.
- **shell third (it was the lowest in the week-2 review):** it carries the players' keys, and a key that waits behind the OLED is a drone that does not turn. It sleeps until a line ends, so it costs CPU only when keys come (1.1 % in a 3-player match, meas.). It sits below app because a key line holds `app_lock`, and above app it would delay app's wake-up past R1's 2 ms.
- **telem above display:** the station needs evenly spaced cycles, and display's I²C transfer is the longest work.
- **display low:** the OLED is a summary for whoever sits at the board; the 3D picture is the station's. It skips periods it missed instead of sleeping (an overrun guard here once cost the health check its beat).
- **health lowest, on purpose:** if anything above it hogs the CPU, health starves too, stops feeding the watchdog, and the board resets. A watchdog fed from a high-priority task would hide exactly that.

---

## 3. Timing budget

### CPU per task, in a 3-player match (Wokwi)

| Task | Estimate (silicon, week 2) | Measured in Wokwi | Worst run (meas.) |
|---|---|---|---|
| input | 0.6 % | ~0 % | 235 µs |
| app | 1.5 % | 9.7 % | 3.0 ms of 20 ms |
| shell | < 0.5 % | 1.1 % | — |
| telem | 2 % | 8.5 % | 29.5 ms (it waits for the UART) |
| display | 3 % draw + 49 % flush | 7.1 % | 63.5 ms of 150 ms |
| **Total busy** | ~57 % | **26.7 %** (idle 73.3 %) ✓ < 70 % | |

Wokwi runs this Cortex-M0+ several times slower than silicon, so app and telem
are 4–6 times their silicon estimates. The total is still far below the 70 %
limit, because of D1.

### Decision D1 — the display in Wokwi (resolved)

The review predicted that a full OLED frame (~106 ms on Wokwi's ~100 kHz I²C)
every 50 ms would saturate the CPU and starve the shell and health. Measured on
2026-12-01, it did: a match ran ~6 cycles a second at 0–5 % idle. What was done:
- the OLED is redrawn **at most once a second, and only when its numbers change**;
- pages that come out the same are not resent (`oled_flush_some()` in this folder's `oled.c`);
- a redraw is sent 2 pages a pass (~12.5 ms a page in Wokwi), so no pass overruns;
- the drawing happens outside `app_lock`: the display copies what it needs under the lock, then draws;
- telemetry frames are written by a small integer writer instead of `snprintf`;
- the shell was raised from 1 to 4.

Result: ~10 cycles a second at 73 % idle with three players (meas.).

### Serial link (115 200 baud ≈ 11.5 KB/s)

| Stream | Bytes | Rate | Share of the link |
|---|---|---|---|
| a match cycle (ARN TWR PIK DRN DST AEV ABL AEN) | ~309 B average, 432 B at the 95th percentile (meas., `test_app.py`) | 10 Hz | ~27 % |
| the roster (PLY PLR LOB) | ~120 B | on change, else every 2 s | ~1 % |
| the map (CITY TWP PKP), round and round | ~45 B a frame | 1 every 3rd cycle in a match | ~1 % |
| `$ASY` | ~70 B | 1 Hz | < 1 % |
| **Total, measured** | 3 271 B/s | | **28.4 %** ✓ ≤ 60 % (R7) |

Into the board: key frames of 15–20 B, each sent twice 60 ms apart by the
station, plus a repeat every 200 ms while held. With three players that is up to
~40 lines a second, under 10 % of the link. The relay limits each laptop to 40
lines a second.

### Input latency (R4)

| Step | Key → first telemetry frame showing it |
|---|---|
| `$KEY` frame on the wire (~18 B) | 1.6 ms |
| shell wakes at the line's end (priority 4; waits at most for app's step) | ≤ 3 ms in Wokwi (app's worst run) |
| the key is applied at app's next step | ≤ 20 ms |
| telemetry's next cycle | ≤ 100 ms |
| the cycle's bytes out (≤ ~430 B) | ≤ 37 ms |
| **Total (est.)** | **≤ ~162 ms ≤ 200** ✓ |
| **Measured on the board** (`stats`, key line in → its DRN out) | **max 153 ms, average 55 ms**, 358 keys ✓ |

At the PC, Wokwi adds its link stops: 390–480 ms every ~2.6 s, both ways
(meas.). A key sent then waits for the link, so 2 of 20 presses took longer than
200 ms at the PC (max 359 ms). The station hides this on the screen: your drone
is predicted from your keys (HowItWorks.md §6).

---

## 4. Memory budget

From this build (`arm-none-eabi-size -A`, `nm -S` on `Main.elf`, 2026-12-02):

| | Used | Of | |
|---|---|---|---|
| FLASH | 29 424 B | 32 768 B | 89.8 % |
| RAM | 11 800 B | 12 288 B | 96.0 % → **488 B free ✗ (B3 asks ≥ 1 KB)** |

| RAM item | Bytes |
|---|---|
| task stacks: input 640, app 768, telem 1 152, display 1 024, health 1 088, shell 1 472 | 6 144 |
| idle stack | 256 |
| main stack, also the interrupts' (`link.ld` `_Min_Stack_Size`; no heap) | 1 028 |
| the match `s` (city, drones, bullets, pickups, events) | 1 380 |
| OLED framebuffer | 1 032 |
| UART TX ring 256, RX ring 128, wake queue 12 | 396 |
| task control blocks | 256 |
| newlib `__sf` 312 + `_impure_data` 76 | 388 |
| keys 132, telemetry snapshot `q` 128, `prof` 112, `health` 88 | 460 |
| everything else (players, results, locks, counters) | 460 |
| **Total** | **11 800** |

### Stacks

| Task | Size | High-water after the match (meas.) | Use |
|---|---|---|---|
| input | 160 words | 36 | 22.5 % |
| app | 192 words | 82 | 42.7 % |
| telem | 288 words | 188 | 65.3 % |
| display | 256 words | 176 | 68.8 % |
| health | 272 words | 178 | 65.4 % |
| shell | 368 words | 252 | 68.5 % |
| idle | 64 words | 16 | 25.0 % |

### Decision D2 — ≥ 1 KB RAM free: not met

The week-2 plan was to cut the stacks after measuring them. They were cut, but
the room went back into the stacks that R6 needed (display, health and shell
had reached 73–80 %), and the heap was removed (`link.ld`). Today (2026-12-04) 488 B are free.
The input and app stacks could give ~512 B (input 160 → 96 words, app 192 → 128
words, both still under 65 %). The team decided to leave the RAM as it is, so
B3's ≥ 1 KB item is reported as **not met**.

---

## 5. Test plan and results

### Host tests (PC gcc, the same C as the firmware), all passing (meas., 2026-12-02)

| Test | Checks | What it checks |
|---|---|---|
| `host/test_health.c` | 2 / 2 | the watchdog bookkeeping: all beating → fed; one missing → not fed, reported |
| `host/test_app.py` | 43 / 43 | `app.c` + `arena.c` as `sitl.dll`, driven as the shell would: lobby, three players, `@1`/`@2`, `start`/`test`/`reset`, keys, frames well formed, a cycle averages under 1.4 KB (309 B), the OLED |
| `host/test_relay.py` | 24 / 24 | the three-laptop route on one PC: the board's C behind TCP, the real `Relay`, two clients found by UDP, each flies its own drone, a fourth watches and takes a freed place |
| `host/test_fuzz.py` | R9: 0 | 30 min of game time (90 000 steps) of random keys and commands: 0 out-of-range states |
| `arena/test_arena.py` | 129 / 129 | the rules: flight, hits, towers, pickups, mending, bots (PC build), the PC server |

### Wokwi observations: did / expected / saw

| # | Did | Expected | Saw (2026-12-01/02) |
|---|---|---|---|
| W1 | boot | banner: pad, OLED, watchdog, reset cause | ✓ all four lines |
| W2 | 3 players, `start`, fly and fire | drones move in the 3D view, hits and kills in the feed | ✓ (players 2, 3 relayed as `@1`/`@2`) |
| W3 | 60 s of play, then `stats` | R1, R2, R3, R6 | ✓ see Measurements |
| W4 | `$ASY` over the same 60 s | R5; I²C errors 0 | ✓ 73.3 % idle; 0 errors |
| W5 | 20 key presses with the PC log | R4 | board ✓ 153 ms max; PC 2 of 20 over 200 ms (Wokwi's link stops) |
| W6 | `hang app` | `missing: app` ≤ 0.5 s; reset ≤ 1.6 s; banner | ✓ 281 ms; 1 265 ms; banner at 1 312 ms |
| W7 | `scan` | one device, 0x3C | not checked on this build (the banner's `oled: SSD1306 at 0x3C` shows the device answers) |
| W8 | before/after D1 | display CPU down, the shell answers, idle up | ✓ 0–5 % → 73 % idle |

---

## 6. Faults

| # | Fault | How to cause it | Defined behaviour | Evidence |
|---|---|---|---|---|
| F1 | a task hangs | `hang app` (or input, display, telem) | health sees no beat at its next check (≤ 250 ms) and prints `missing: app`; LD4 stops. Silicon: the IWDG resets ≤ 1.0 s after the last feed. Wokwi (no IWDG): health resets the board 1.1 s after the last feed. The banner names the cause. | **the demo fault**; Wokwi: reset at 1 265 ms |
| F2 | a task runs away | `spin app` | it starves every task below it, health included: no feeds, so the IWDG resets on silicon ≤ 1.0 s. In Wokwi nothing recovers: there is no IWDG, and health cannot run. A simulator limit. | silicon only; not verified |
| F3 | the OLED is missing or the bus fails | remove the OLED from `diagram.json` | banner: `oled: no ACK at 0x3C`; the display skips sending; the game and the stations run on; a failed transfer counts in `i2c errors` | Wokwi run without the part |
| F4 | bad input from a PC | a `$KEY` with a wrong checksum, a flood, unknown commands | a bad frame is dropped and counted (`bad $ lines`); a full RX ring drops bytes and counts `rx dropped`; framing/noise/parity errors are cleared and counted (`rx errors`); an unknown command gets the help line; random input never breaks the game (R9) | `test_fuzz.py`; `stats` |
| F5 | a laptop drops out | close its station, or pull its network | the host's relay sends `@p leave`; the board lets go of that drone's keys and it hovers in place; a watching laptop, or the next one to connect, takes place p and with it that drone | `test_relay.py` |
| F6 | the link stops (Wokwi) | — (Wokwi does it every ~2.6 s) | the board plays on in real time; the station predicts your drone and carries the rest on, then eases into the board's state | HowItWorks.md §6; Measurements |

---

## 7. B3 checklist

| Item | | Where |
|---|---|---|
| Diagram for this project | ✓ | §1 |
| Every shared variable: writer, reader, protection | ✓ | §1 |
| Events accumulated or queued, never overwritten | ✓ (sound: argued exception) | §1 |
| One owner per peripheral | ✓ (I2C1: two users, one lock) | §1 |
| Each task: period, priority, work, why | ✓ | §2 |
| Timing budget < 70 %, estimates marked | ✓ 26.7 % busy (meas.) | §3 |
| Latency as a sum, against the requirement | ✓ ≤ 162 ms (est.), 153 ms (meas., board) | §3 |
| I²C bytes per frame | ✓ 282 B a redraw (meas.) | §3, R3 |
| Flash and RAM from the build; ≥ 1 KB RAM headroom | ✓ / **✗ 488 B** (D2) | §4 |
| Every stack sized with a reason | ✓, every one ≤ 69 % after the match | §4 |
| Every task that should be alive beats health | ✓ input, app, display, telem. The shell does not: it sleeps until a line comes, so a stuck shell would go unnoticed (see Measurements, "Not verified") | §2 |
| Every wait bounded | ✓ I²C (`SPIN_LIMIT`), IWDG start, the ADC switch-off (2 000 polls); a UART writer waits while the TX ring is full, bounded by the UART draining | `Main.c`, `uart.c` |
| ≥ 3 faults with defined behaviour; one chosen for the demo | ✓ F1–F6; demo F1 | §6 |
| Host tests named with their numbers | ✓ | §5 |
| Wokwi observation list | ✓ W1–W8 | §5 |

## 8. Changes since the week-2 review

- The game: the shooting range → Power Station Wars, three players (Proposal.md).
- The shell's priority 1 → 4; display 20 Hz → ~7 Hz with a once-a-second OLED (D1).
- No OLED mirror (`$FB`), no `kbd.c`: `arena.c` reads `$KEY` itself.
- `uart.c` copied and fixed: a compiler barrier in the TX ring (stale bytes),
  a deadlock on texts longer than the ring, and a lock-free RX ring (per-byte
  queue puts lost bytes in Wokwi). `oled.c` copied: `oled_flush_some()`.
- `board_reset()` and `clean_start()`: Wokwi's software reset left the
  peripherals and the stack pointer choice as they were.
- No heap; stacks resized from `stats`.
