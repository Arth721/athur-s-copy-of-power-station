# Design review — Drone Shooting Range (as reviewed, 2026-11-25)

> **Kept as it was reviewed in week 2.** The game changed afterwards (see
> Proposal.md, "Updated plan"); the review of the system as built is
> [DesignReview.md](DesignReview.md).

Track A (game). STM32C031C6 (Cortex-M0+, 48 MHz, 32 KB flash, 12 KB RAM) on
the course's app board, in Wokwi. Built on lesson 19's template: the game is
`app.c`; `Main.c`, `shell.c`, `health.c`, `wdog.c` and `prof.c` are the
platform.

Every number is marked:
- **(meas.)** measured, with where it came from;
- **(est.)** estimated, to be replaced by a Wokwi measurement in week 5.

---

## 1. Architecture

```
  board pins                                PC (station.py)
  buttons, stick, knob                      keys ──► $KEY,<k>,1|0 ─┐
        │                                                         │ USART2 115200
        ▼                                                         ▼
  ┌──────────┐ shared_pad (IRQ-off,    ┌──────────┐  RX ISR ─► rx queue ─► ┌────────┐
  │  input   │ sticky edges) ────────► │   app    │                         │ shell  │
  │ 100 Hz p5│ ◄──── sound mailbox ─── │ 50 Hz p4 │      kbd (kbd_lock) ◄───┤ p1     │
  │ owns ADC,│   (one slot, newest)    │app_step()│                         │ stats  │
  │ TIM3     │                         └────┬─────┘                         │ hang.. │
  └────┬─────┘                              │ app state (app_lock)          └───┬────┘
       │ kbd_apply (kbd_lock)               ├──────────────┐                    │ I2C scan
       ▼                                    ▼              ▼                    │ (bus_lock)
  station keys                        ┌──────────┐   ┌───────────┐              │
  folded into the pad                 │  telem   │   │  display  │ ◄────────────┘
                                      │ 10 Hz p3 │   │ 20 Hz p2  │── I2C1 (bus_lock) ──► SSD1306 OLED
                                      │ snapshot │   │ app_draw  │
                                      └────┬─────┘   └─────┬─────┘
                                           │ print_lock     │ $FB mirror (mirror_lock, print_lock)
                                           ▼                ▼
                                       UART TX ring 256 B ──► PC: 3D view (l20_range.py)

  health (4 Hz, p1, lowest): checks that input, app, display, telem have all beaten → feeds the IWDG, toggles LD4
```

### Shared data

| Data | Writer(s) | Reader(s) | Protection |
|---|---|---|---|
| `shared_pad` (controls) | input | app | interrupts off for the copy (2 lines); button edges OR-ed in until app takes them |
| sound request | app (`app_sound`) | input | one-slot mailbox; `snd_req` written last; the newest request wins (see note) |
| game state `s` | app | display, telem | `app_lock` (mutex) |
| I2C1 | display, shell (`scan`) | — | `bus_lock` (mutex) |
| UART output | every printing task | ISR | `print_lock` (mutex): whole lines only |
| `kbd` (station keys) | shell | input | `kbd_lock` (mutex) |
| mirror state | shell (`$MIRROR`) | display | `mirror_lock` (mutex) |
| `tel_quiet` | shell only | telem | one writer, one byte |
| heartbeats | each task, its own counter | health | one writer each |
| `fault_hang`, `fault_spin` | shell | every watched task | one writer; read once per loop |

Note on the sound mailbox: B3 asks that events are never overwritten. A
sound is the exception, on purpose: if two sounds are asked for in one 10 ms
window, playing the newer one is the right behaviour. Button presses, which
must not be lost, accumulate (sticky edges).

### One owner per peripheral

| Peripheral | Owner |
|---|---|
| GPIO buttons, ADC (stick, knob), TIM3 (buzzer) | input |
| PA5 (LD4) | health |
| IWDG | health (started once in `main`) |
| TIM14 (profiling clock) | `prof.c`, read only by the tasks |
| USART2 | the TX ring, under `print_lock`; RX: the ISR → shell |
| I2C1 | display; the shell's `scan` shares it under `bus_lock` (a second user, made safe by the lock) |

---

## 2. Tasks

| Task | Period | Priority | Work per run | Beats health? |
|---|---|---|---|---|
| input | 10 ms | 5 | read buttons + 3 ADC channels, fold in station keys, buzzer | yes |
| app | 20 ms | 4 | `app_step()`: flight, 8 enemy slots, 6 bullets with swept hit tests | yes |
| telem | 100 ms | 3 | snapshot under `app_lock`, then RNG / TGT… / REV… / BUL… / END; `$RSY` each second | yes |
| display | 50 ms | 2 | `oled_clear` + `app_draw` under `app_lock`, then `oled_flush` (I²C, busy-wait) | yes |
| health | 250 ms | 1 | check heartbeats; feed the IWDG only if all 4 beat | — (it is the checker) |
| shell | on input | 1 | `$KEY`, `$MIRROR`, `stats`, `health`, `scan`, `hang`, `spin`, `reset`, `quiet`, `loud` | — (blocks waiting for input) |
| idle | always | 0 | the kernel's; its ticks give `$RSY` idle | — |

**Why these priorities.**
- **input highest:** shortest period and tiny work. A late sample means a late or missed press.
- **app second:** the game is a fixed 20 ms step (deterministic: host test [6]). It must not drift.
- **telem above display,** although its period is longer (not rate-monotonic, on purpose). Display busy-waits up to ~25 ms on I²C. Below it, telemetry would leave up to 25 ms late, and the station would see uneven gaps. Telemetry's own work is short.
- **display low:** the longest work, and the most tolerant of being late (a frame shown 10 ms late is invisible).
- **health lowest, on purpose:** if any task above it hogs the CPU, health starves too, stops feeding the watchdog, and the board resets. A watchdog fed from a high-priority task would hide exactly that.
- **shell lowest:** interactive, not time-critical. Cost: the station's keys wait behind display's I²C (see latency below, and D1).

---

## 3. Timing budget

### CPU per task

| Task | Work per run | Period | CPU, silicon | CPU, Wokwi |
|---|---|---|---|---|
| input | ~60 µs (est.) | 10 ms | 0.6 % (est.) | ? (Wokwi is slower) |
| app | ~300 µs (est.) | 20 ms | 1.5 % (est.) | ? |
| telem | ~2 ms (est.: ~12 `printf`-built frames) | 100 ms | 2 % (est.) | ? |
| display: draw | ~1.5 ms (est.) | 50 ms | 3 % (est.) | ? |
| display: I²C flush | 1 088 B = **24.5 ms** at 400 kHz (meas., lesson 19 host model) | 50 ms | **49 %** | **~106 ms** a full frame (meas. in Wokwi, lesson 12: ~100 kHz) → **over 100 %** |
| health, shell | < 0.5 ms (est.) | 250 ms / on input | < 0.5 % | — |
| **Total** | | | **~57 % (est.) < 70 % ✓** | **saturated ✗ (until D1)** |

The flush dominates: `i2c.c` polls each byte, so the CPU is busy for the
whole transfer. The UART does not add CPU: a writer that finds the TX ring
full sleeps (`os_delay(1)`) while the ISR drains it.

### Decision D1 — the display in Wokwi (before the first Wokwi run)

In Wokwi a full frame takes ~106 ms, so a 50 ms display task never catches
up. `os_delay_until()` does not sleep a task that is behind (found in lesson
13), so display would run back to back and use all spare CPU. **Predicted
effect: the shell and health (priority 1) starve.** That means no station
keys, no `stats`, and no watchdog feeds. Wokwi has no IWDG, and health cannot
run its software reset either, so nothing recovers. Predicted from lesson 12's
and 13's measurements; not yet observed in this project.

Plan:
1. **An overrun guard in display:** after a flush, sleep at least as long as the flush took (lesson 13's fix). That caps display at ~50 % CPU: ~4.7 frames/s in Wokwi, unchanged 20 frames/s on silicon.
2. **Shell to priority 3:** it blocks on its input queue, so it costs CPU only when a line arrives. Keys then no longer wait for the I²C transfer.

Both are a few lines in `Main.c`. Measure before and after (`stats`, `$RSY`).

### Serial link (115 200 baud ≈ 11.5 KB/s)

| Stream | Bytes | Rate | Share of the link |
|---|---|---|---|
| telemetry, typical cycle | ~250 B (est. from host test [9]: 5.2 TGT a cycle) | 10 Hz | ~22 % |
| telemetry, worst cycle | ~650 B (est.: RNG 70 + 8 TGT + 2 BUL + 6 REV + END) | 10 Hz | ~56 % |
| `$RSY` | ~50 B | 1 Hz | < 1 % |
| `$FB` OLED mirror (only while the station asks) | ≤ 2 × 96 B | 20 Hz | ≤ 33 %; uses only free room in the TX ring, never waits |

The longest frame body is 65 B (meas., host test [9]), well inside
telemetry's 112 B buffer.

### Input latency

Worst cases, as sums:

| Step | Key → first telemetry frame (R4) | Key → OLED pixel |
|---|---|---|
| `$KEY` frame on the wire (15 B) | 1.3 ms | 1.3 ms |
| shell waits behind display's I²C (priority 1) | ≤ 26 ms (≤ 1 ms after D1) | ≤ 26 ms |
| input's next tick | ≤ 10 ms | ≤ 10 ms |
| app's next step | ≤ 20 ms | ≤ 20 ms |
| telemetry's next cycle / display's next run | ≤ 100 ms | ≤ 50 ms |
| bytes out: UART ring backlog (≤ 256 B) + `$RNG` / I²C flush | ≤ 29 ms | ≤ 26 ms (silicon) |
| **Total, silicon (est.)** | **~186 ms ≤ 200 ✓** | **~133 ms** |

On the PC, the station draws 100 ms in the past on purpose, interpolating
between two cycles for smooth motion. Its frame is ≤ 33 ms. So key → 3D
picture is ~320 ms (est.). In Wokwi the OLED path is longer (~106 ms flush,
display period after D1). Both are measured in week 5.

---

## 4. Memory budget

From this build (`arm-none-eabi-size -A`, `nm -S` on `Main.elf`, 2026-11-25):

| | Used | Of | |
|---|---|---|---|
| FLASH | 24 432 B | 32 768 B | 74.6 % |
| RAM | 11 376 B | 12 288 B | 92.6 % → **912 B free ✗ (B3 asks ≥ 1 KB)** |

| RAM item | Bytes |
|---|---|
| task stacks: input 160, app 256, telem 288, display 224, health 256, shell 320 words | 6 016 |
| idle stack | 256 |
| heap + main stack (`link.ld`) | 1 536 |
| OLED framebuffer | 1 032 |
| game state `s` | 640 |
| telemetry snapshot `q` | 220 |
| task control blocks | 256 |
| UART TX ring 256 + RX store 64 + queue 12 | 332 |
| newlib `__sf` + `_impure_data` | 388 |
| `prof` 112, `health` 88, `kbd` 76, display's `$FB` buffer 96 | 372 |
| everything else (mutexes, mirror state, counters) | 324 |
| **Total** | **11 376** |

### Stacks

Sizes are lesson 19's static estimate. A task that prints needs ~650 B for
newlib's `printf` chain; telem, health and shell print, and display prints
through `oled_printf`.

| Task | Size | Prints? | Reason | High-water (`stats`, week 5) |
|---|---|---|---|---|
| input | 640 B | no | pad, kbd, beep | — |
| app | 1 024 B | no | `app_step()` is integer-only, no `printf`: probably the most oversized | — |
| telem | 1 152 B | yes | `snprintf` + `say()` | — |
| display | 896 B | yes (`oled_printf`) | draw + mirror | — |
| health | 1 024 B | yes (`say()`) | | — |
| shell | 1 280 B | yes | the deepest command, `stats` | — |

### Decision D2 — reach ≥ 1 KB free

After the first `stats` in Wokwi, cut any stack that is less than 50 % used,
keeping a ≥ 25 % margin (R6). The likely candidate is app: 256 → 128 words
saves 512 B, leaving 1 424 B free. This decision follows the measurement; it
is not a guess.

---

## 5. Test plan

### Host tests (`host\run.bat`, PC gcc): 35 checks, all passing (meas., 2026-11-25)

| # | Test | The number it checks |
|---|---|---|
| 1 | power-up | state READY, hp 3, ammo 12, 0 targets after 3 s |
| 2 | flight | band 3 → 5 976 mm (want 6 000); top speed 8 080 mm/s (limit 8 571); fence holds; stops in 12 s; 60 ms tap = 2.5° |
| 3 | the gun | 7 shots in 1 s held; 12 then reload; ≤ 6 bullets in flight |
| 4 | a whole round by a bot | ends at 120.0 s; 23 kills = 23 HIT events; wave 3; best score kept |
| 5 | hunters | appear in wave 3; a ram costs 1 life |
| 6 | determinism | same seed → same score, kills, shots |
| 7 | **fuzz, 30 min** | 0 out-of-range states in 90 000 steps (2 676 presses) — R9 |
| 8 | OLED | drone drawn at its map position |
| 9 | telemetry | 1 200 cycles well formed; longest body 65 B |
| 10 | health | all beating → 4 feeds in 1 s |

### Wokwi observations (week 3–5): did / expected / saw

| # | Do | Expect |
|---|---|---|
| W1 | boot | banner: pad, `oled: SSD1306 at 0x3C`, watchdog, reset cause |
| W2 | station keys: fly, `a` to fire | drone moves on the OLED and in the 3D view; a kill scores |
| W3 | play 60 s, then `stats` | R1, R2, R3, R6 read from the table |
| W4 | `$RSY` over the same 60 s | R5 idle; i2c errors 0 |
| W5 | press `a` 20 times with the PC log running | R4, worst case |
| W6 | `hang app` | `missing: app` ≤ 0.5 s; LD4 stops; reset ≤ 1.6 s; banner names the cause — R8 |
| W7 | `scan` | one device, 0x3C |
| W8 | before/after D1 | display CPU, shell responsiveness, idle |

---

## 6. Faults

| # | Fault | How to cause it | Defined behaviour | Evidence |
|---|---|---|---|---|
| F1 | a task hangs (deadlock) | `hang app` (or input, display, telem) | health sees no beat at its next check (≤ 250 ms) and prints `missing: app`. LD4 stops. Silicon: IWDG resets ≤ 1.0 s after the last feed. Wokwi (no IWDG): health forces `NVIC_SystemReset()` 1.5 s after the last feed. Banner names the cause. | **demo fault**; lesson 19 host model: starved at 1 250 ms, reset at 2 500 ms for a hang at 1 000 ms |
| F2 | a task runs away | `spin app` | It starves every task below it, health included: no feeds, so the IWDG resets on silicon ≤ 1.0 s. **In Wokwi nothing recovers:** there is no IWDG, and health cannot run. Documented as a simulator limit. | silicon only; stated in the report's "not verified" |
| F3 | the OLED is missing or the bus fails | remove the OLED from `diagram.json` | banner: `oled: no ACK at 0x3C`; `oled_ok = 0` → display skips the flush; the game and the station run on. At run time a failed flush counts in `i2c errors` (`stats`, `$RSY`), and the page stays dirty for the next flush. | Wokwi run without the part |
| F4 | bad input from the PC | a `$KEY` frame with a wrong checksum; a flood of bytes; unknown commands | a bad checksum is dropped; a full RX queue drops bytes and counts `rx dropped`; an unknown command gets the help line; random controls never break the game (R9) | host fuzz test [7]; shell |

---

## 7. B3 checklist

| Item | | Where |
|---|---|---|
| Diagram for this project | ✓ | §1 |
| Every shared variable: writer, reader, protection | ✓ | §1 table |
| Events accumulated or queued, never overwritten | ✓ (sound: argued exception) | §1 note |
| One owner per peripheral | ✓ (I2C1: two users, one lock) | §1 |
| Each task: period, priority, work, why | ✓ | §2 |
| Timing budget < 70 %, estimates marked | ✓ silicon ~57 %; ✗ Wokwi until D1 | §3 |
| Latency as a sum, against the requirement | ✓ R4 ~186 ms ≤ 200 (est.) | §3 |
| I²C bytes per frame estimated | ✓ 1 088 B | §3 |
| Flash and RAM from the build; ≥ 1 KB RAM headroom | ✓ / **✗ 912 B** → D2 | §4 |
| Every stack sized with a reason; printing tasks ≥ ~650 B | ✓ | §4 |
| Every task that should be alive beats health | ✓ input, app, display, telem | §2 |
| Every wait bounded | ✓ I²C (`SPIN_LIMIT`), IWDG start (200 000 polls); the UART writer waits while the ring is full, and is bounded only by the UART draining | §1 |
| ≥ 3 faults with defined behaviour; one chosen for the demo | ✓ F1–F4; demo F1 | §6 |
| Host tests named with their numbers | ✓ | §5 |
| Wokwi observation list | ✓ W1–W8 | §5 |

## 8. Open, before the final

- D1 (display in Wokwi) and D2 (RAM headroom): both need the first Wokwi run.
- R4 needs a small PC script that logs when `$KEY` was sent and when the matching `$RNG` arrived.
- Every **(est.)** above becomes a **(meas.)**, or the report explains why not.
