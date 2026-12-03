# Power Station Wars — Final Report

| | |
|---|---|
| Course | SOC3050 Embedded Systems, final project (Lab 19), track A (game) |
| Team | Artur An (U2310033), Adilov Rustam (U2310020), Abdurahimov Jahongir (U2310012) |
| Date | 2026-12-04 (measurements 2026-12-02) |
| Repository | github.com/Arth721/athur-s-copy-of-power-station, tag `final`; project folder `projects2026_arm/20_Drone_Shooting_Range` |
| Board | ST Nucleo-C031C6 (STM32C031C6, Cortex-M0+ at 48 MHz, 32 KB flash, 12 KB RAM) with the course's app board, in Wokwi |

*Team size: Lab 19 B1 asks for 1–2 members; this team has three, which is to be
agreed with the instructor.*

---

## 1. Summary

Three players on three laptops each defend a power station (Yandex, Beeline,
Ucell) on a tower above a city. Each flies a drone and shoots the other
stations' cores. **The microcontroller runs the whole match**: flight, bullets,
swept hit tests, pickups, the stations' HP, the lobby and the results. The PCs
only draw it in 3D and send keys. The host PC runs the board in Wokwi and relays
the two other laptops to it over the network. The last station standing wins.

![The host's station during a 3-player match](station-view.svg)

*Figure 1. The host's station 8 s into a 3-player match: the 3D view (left);
the stations' HP, the minimap and the event feed (right). Rendered off-screen
by the station's real view code, from the firmware's own C running on the PC
(`host/sitl.py`).*

**Headline numbers** (Wokwi, a 3-player match, 60 s; [Measurements-2026-12-02.md](Measurements-2026-12-02.md)):

| | |
|---|---|
| CPU idle during play | **73 %** (limit ≥ 30 %) |
| Key → its frame, on the board | **max 153 ms**, average 55 ms (limit 200 ms) |
| Serial link load | **28 %** of 115 200 baud, 0 bad frames in 5 053 |
| Hung task → reset (Wokwi) | **1.27 s** (limit 1.6 s) |
| Every stack | **≤ 69 %** used (limit 75 %) |
| Flash / RAM | 29 424 B (89.8 %) / 11 800 B (96.0 %) |
| Host tests | 2 + 43 + 24 + 129 checks pass; 30-min fuzz: 0 bad states |

**The final build and the measured build.** R1–R9 were measured in Wokwi on
2026-12-02, on the build of that day (29 316 B flash). The final build
(2026-12-04) differs only in:

- the fire key's name (`SPACE`, was `ENTER`);
- the UART clearing and counting framing/noise/parity errors;
- four receive counters added to `$ASY`;
- `stats`' lateness computed signed (§9).

It passes every host test again. It has not been re-measured in Wokwi.

The plan changed during the project: the proposal's single-player shooting range
was built first, then replaced on the board by its stretch goal, Power Station
Wars. The change is recorded in [Proposal.md](Proposal.md), "Updated plan".

---

## 2. Requirements and results

| # | Requirement | Limit | Measured | Method | Pass |
|---|---|---|---|---|---|
| R1 | `app` and `input` meet deadlines over 60 s | `over` 0; `late` ≤ 2 ms | over 0; late: app 1 ms, input 0 ms | `stats` after 60 s of play | ✅ |
| R2 | OLED kept current | ≥ 0.9 redraws/s; change within 2 s | 0.97 redraws/s (59 in 61 s) | `stats`: OLED redraws ÷ span | ✅ |
| R3 | I²C bytes per OLED frame | ≤ 1 088 B | 282 B a redraw | `stats`: OLED bytes ÷ redraws | ✅ |
| R4 | key → first frame showing it, worst of 20 | ≤ 200 ms | board: max 153 ms (358 keys); PC: max 359 ms, 2 of 20 over | `stats` (board); PC log of 20 presses | board ✅ / PC ❌ |
| R5 | CPU idle during play | ≥ 30 % | 73.3 % (lowest second 70.2 %) | `$ASY`, 60 s average | ✅ |
| R6 | every stack after the demo | ≤ 75 % | max 68.8 % (display) | `stats` high-water marks | ✅ |
| R7 | serial load; frames lost | ≤ 60 %; 0 | 28.4 %; 0 of 5 053 | bytes received ÷ 11 520 B/s; checksums at the PC | ✅ |
| R8 | hung task → reset | ≤ 1 600 ms (Wokwi) | 1 265 ms | `hang app`, line times at the PC | ✅ |
| R9 | random input never breaks the game | 0 bad states / 90 000 steps | 0 | `host/test_fuzz.py` | ✅ |

**R4 at the PC fails, and why.** Wokwi stops its serial link in both directions
for 390–480 ms every 2.55–2.62 s (measured with nothing else running). A key sent
during a stop reaches the board only when the link resumes: the board's own clock
showed the change 265–434 ms after the key was sent. The two slow presses are
such keys. The board's own path, from the key line arriving to its frame going
out, never exceeded 153 ms. No firmware change can shorten a stop inside the
simulator. The station hides the stops on screen (§3, and [HowItWorks.md](HowItWorks.md) §6).

R2 was reworded on 2026-12-01, from "≥ 4 OLED frames a second", after
measurement showed that redrawing every 150 ms took ~27 % of the CPU and starved
the match (Proposal.md).

---

## 3. Architecture

```
 Laptop 2, 3: station --join ──TCP 4100──► Host PC: station --host (Relay + Link) ──TCP 4000──► Wokwi: USART2 of the STM32C031
             (found by UDP broadcast 4100)   adds "@1 "/"@2 " to their lines          115 200 baud, 8N1

 On the board (preemptive RTOS, priorities 6 = most urgent):
   input  10 ms  p6 ─ controls (IRQ-off copy, sticky edges) ─► app 20 ms p5 (the match) ◄─ app_lock ─► shell (on a line) p4
   telem 100 ms  p3 ─ snapshot under app_lock, frames out without it ──► UART TX ring 256 B (print_lock) ──► ISR
   display 150 ms p2 ─ copy under app_lock, draw outside it, ≤ 1 redraw/s, 2 pages a pass ──► I2C1 (bus_lock) ──► SSD1306
   health 250 ms p1 ─ feeds the IWDG only if input, app, display and telem all beat; resets the board itself in Wokwi
   UART RX: ISR ─► lock-free 128 B ring ─► one wake-up token a line ─► shell
```

| Task | Period | Prio | Stack | Work | Beats health |
|---|---|---|---|---|---|
| input | 10 ms | 6 | 160 w | buttons, stick, knob (ADC), buzzer (TIM3) | yes |
| app | 20 ms | 5 | 192 w | lobby + `arena_step()`, fixed step, overrun guard | yes |
| shell | on a line | 4 | 368 w | keys, lobby and system commands | no (sleeps for input) |
| telem | 100 ms | 3 | 288 w | one cycle of frames; `$ASY` each second | yes |
| display | 150 ms | 2 | 256 w | OLED summary | yes |
| health | 250 ms | 1 | 272 w | watchdog, LD4 | — |

| Shared data | Writers | Readers | Protection |
|---|---|---|---|
| board controls | input | app | interrupts off for a 2-line copy; button edges accumulate |
| sound request | app | input | one-slot mailbox, newest wins (deliberate) |
| the match, players, keys | app, shell | display, telem | `app_lock` (mutex with priority inheritance) |
| I2C1 | display, shell `scan` | — | `bus_lock` |
| UART TX ring | every printing task | ISR | `print_lock` among writers; lock-free index pair to the ISR |
| UART RX ring | ISR | shell | lock-free index pair; 1-slot token queue |
| heartbeats, `tel_quiet`, fault bits | one writer each | health / telem / tasks | single writer |

**Priority argument.** Input has the shortest period and tiny work. App's fixed
step must not drift. The **shell is third** because it carries the players'
keys; it sleeps until a line arrives, and sits below app because a key line holds
`app_lock`. Telem comes above display so that cycles stay evenly spaced. Display
is a summary and tolerates delay. **Health is lowest on purpose**: if anything
hogs the CPU, health starves and the watchdog resets the board. The full review
is [DesignReview.md](DesignReview.md); how every part works is [HowItWorks.md](HowItWorks.md).

**On the PC.** The station maps the board's clock onto the PC's (from the
least-delayed cycle). It draws the other drones 50 ms behind it, interpolating
between cycles, or carrying them on at their speed when the link stops. It
predicts the player's own drone from their keys with a floating-point copy of
the firmware's flight model and walls, and fades any correction over 0.12 s.

---

## 4. Timing budget

| Task | Estimated (design review, silicon) | Measured (Wokwi) | Ratio | Why |
|---|---|---|---|---|
| input | 0.6 % | ~0 % (119 µs/run) | < 1× | |
| app | 1.5 % | 9.7 % (2.1 ms/run, max 3.0 ms) | 6.5× | Wokwi runs the M0+ several times slower than silicon; the estimate was for silicon. The match is also larger (95 buildings, 3 drones, 24 bullets) than the range it was made for. |
| telem | 2 % | 8.5 % (10.2 ms/run) | 4× | Wokwi's speed, and it waits for the UART (966 waits) |
| display | 3 % + 49 % flush | 7.1 % | 0.14× | decision D1: ≤ 1 redraw/s, unchanged pages not sent |
| shell | < 0.5 % | 1.1 % | 2× | three players' keys, ~40 lines/s |
| **busy** | **~57 %** | **26.7 %** | | under 70 % ✓ |

| Link | Estimated | Measured |
|---|---|---|
| serial load | ≤ 56 % (range) | 28.4 % |
| a cycle | ~250–650 B | 309 B avg, 432 B p95 (host test) |

| Latency, key → frame | Estimated | Measured |
|---|---|---|
| on the board | ≤ 162 ms (sum: wire 1.6 + shell ≤ 3 + app ≤ 20 + cycle ≤ 100 + bytes ≤ 37) | max 153, avg 55 |

---

## 5. Memory budget

| | Used | Of | |
|---|---|---|---|
| FLASH | 29 424 B | 32 768 B | 89.8 % |
| RAM | 11 800 B | 12 288 B | 96.0 % — **488 B free** |

RAM: task stacks 6 144 B, idle stack 256, main/interrupt stack 1 028 (no
heap), the match 1 380, OLED framebuffer 1 032, UART rings 396, task blocks
256, newlib 388, keys / snapshot / profiling / health 460, the rest 460.

| Stack | Size | High-water | Use |
|---|---|---|---|
| input | 160 words | 36 | 22.5 % |
| app | 192 | 82 | 42.7 % |
| telem | 288 | 188 | 65.3 % |
| display | 256 | 176 | 68.8 % |
| health | 272 | 178 | 65.4 % |
| shell | 368 | 252 | 68.5 % |
| idle | 64 | 16 | 25.0 % |

The design-review checklist asks for ≥ 1 KB of RAM free; 488 B are free. The
input and app stacks could give back ~512 B, but the team decided to leave the
RAM as it is (DesignReview.md, decision D2).

---

## 6. Testing

**Host tests** (PC gcc and Python, the same C as the firmware; full output in
[host-tests-2026-12-04.txt](host-tests-2026-12-04.txt), run on the final build):

| Test | Result | Checks |
|---|---|---|
| `host/test_health.c` | 2 / 2 | the watchdog is fed only when every task beats |
| `host/test_app.py` | 43 / 43 | lobby, three players (`@1`/`@2`), start/test/reset, keys, well-formed frames, cycle size (309 B), the OLED |
| `host/test_relay.py` | 24 / 24 | the three-laptop route on one PC: UDP discovery, two players each flying their own drone, a fourth connection watching and taking a freed place |
| `host/test_fuzz.py` | 0 bad states | **long run:** 90 000 steps (30 min of game time) of random keys and commands, 38 matches |
| `arena/test_arena.py` | 129 / 129 | the rules: flight, hits, stations, pickups, mending, bots and the PC server |

**Station view, through the PC stand-in with Wokwi-like link stops**
(0.43 s every 2.6 s, 45 s of keys): the player's drone froze on screen 0 times
(15 before the prediction), was drawn 0.03 m (median) from the board's position
(0.80 m before), and a turn key showed in at most 78 ms (610 ms before).

**Wokwi observation log**

| Did | Expected | Saw |
|---|---|---|
| boot | banner: pad, OLED, watchdog, reset cause | all four lines |
| 3 players, `start`, fly and fire for 60 s | drones fly, hits in the feed, no overruns | ✓; `over` 0 for every task |
| `stats` after 60 s | R1, R2, R3, R6 | see §2 |
| `$ASY` over the same 60 s | R5; I²C errors 0 | 73.3 % idle; 0 errors |
| 20 key presses | R4 | board 153 ms max; PC 359 ms max (Wokwi's link stops) |
| `hang app` | `missing: app`; reset ≤ 1.6 s; banner | 281 ms; 1 265 ms; banner at 1 312 ms; frames at 1 765 ms |
| before/after decision D1 (2026-12-01) | idle up, shell answers | 0–5 % → 40 % idle (8 drones); 73 % with 3 |

---

## 7. Faults

| Fault | Defined behaviour | Evidence |
|---|---|---|
| **F1 a task hangs** (`hang app`; the demo fault) | health reports `missing: app` at its next check and stops feeding; IWDG reset ≤ 1 s on silicon; in Wokwi (no IWDG) health resets the board 1.1 s after the last feed; the banner names the cause | Wokwi: 281 ms, reset at 1 265 ms |
| F2 a task runs away (`spin app`) | every lower task starves, health included; the IWDG resets on silicon. In Wokwi nothing recovers (no IWDG) | silicon only, not verified |
| F3 the OLED is missing / the bus fails | banner `oled: no ACK at 0x3C`; display stops sending; the game runs on; failures counted in `i2c errors` | design; Wokwi without the part |
| F4 bad input from a PC | bad checksum → dropped and counted; RX overflow → counted; framing/noise/parity error → flag cleared and counted (`rx errors`, since 2026-12-04); unknown command → help; random input never breaks the game | R9 fuzz test; `stats` counters 0 |
| F5 a laptop drops out | the relay sends `@p leave`; the drone hovers; the next laptop takes the place | `test_relay.py` |
| F6 Wokwi's link stops | the board plays on; the stations carry on and predict, then ease into the board's state | measured, §6 |

---

## 8. Facts checked

**Registers and bits.** Every peripheral register and bit name in the project's
own C files was extracted and checked to be defined in the vendored ST header
`tools/cmsis/Device/ST/STM32C0xx/Include/stm32c031xx.h`, or in the CMSIS core
header `tools/cmsis/Core/Include/core_cm0plus.h`. That is 55 macro names (the
six error flags added on 2026-12-04 included) and 28 register fields, each looked up in its peripheral's struct; all were found.

| Peripheral | Names used (file) |
|---|---|
| RCC | `IOPENR` `GPIOAEN`; `APBENR1` `USART2EN` `DBGEN`; `APBENR2` `ADCEN` `TIM14EN`; `IOPRSTR` `GPIOA/B/C/D/FRST`; `APBRSTR1` `TIM3RST` `USART2RST` `I2C1RST`; `APBRSTR2` `TIM14RST` `ADCRST`; `CSR2` `IWDGRSTF` `WWDGRSTF` `SFTRSTF` `PINRSTF` `PWRRSTF` `LPWRRSTF` `OBLRSTF` `RMVF` (uart.c, prof.c, Main.c, wdog.c) |
| USART2 | `BRR`; `CR1` `TE` `RE` `UE` `RXNEIE_RXFNEIE` `TXEIE_TXFNFIE`; `ISR` `ORE` `FE` `NE` `PE` `RXNE_RXFNE` `TXE_TXFNF`; `ICR` `ORECF` `FECF` `NECF` `PECF`; `RDR`; `TDR`; `USART2_IRQn` (uart.c) |
| TIM14 | `PSC` `ARR` `EGR` `UG` `CR1` `CEN` `CNT` (prof.c) |
| IWDG | `KR` `PR` `PR_0` `PR_1` `RLR` `SR` `PVU` `RVU` `WVU` (wdog.c) |
| ADC1 | `CR` `ADSTART` `ADSTP` `ADEN` `ADDIS` (Main.c) |
| GPIOA | `ODR` (Main.c, LD4 on PA5) |
| Core (CMSIS) | `SysTick->CTRL`; `SCB->ICSR` `PENDSTCLR_Msk` `PENDSVCLR_Msk`; `NVIC->ICER` `ICPR`; `NVIC_SetPriority` `NVIC_EnableIRQ` `NVIC_SystemReset`; `__get/__set_CONTROL` `__get_PSP` `__get_MSP` `__ISB` (Main.c, uart.c) |

Constants from the course's own drivers (`ADC_CH_PA4`, `ADC_CH_VREFINT` in
`_lib/adc.h`; `I2C_OK`, `I2C_NACK`, `I2C_TIMEOUT` in `_lib/i2c.h`) were checked
there.

**Wokwi parts** (`diagram.json`), as named in Wokwi's catalogue
(docs.wokwi.com/parts/…): `board-st-nucleo-c031c6`, `board-ssd1306` (I²C 0x3C),
`wokwi-analog-joystick`, `wokwi-pushbutton` ×2 (A, B), `wokwi-potentiometer`
(knob), `wokwi-buzzer`. Serial and debug forwarding: `rfc2217ServerPort = 4000`,
`gdbServerPort = 3333` in `wokwi.toml` (Wokwi VS Code extension's configuration
docs). The simulation runs with these parts; the doc pages were not re-read for
this report.

---

## 9. What was not verified

- **No real hardware.** Everything ran in Wokwi; nothing ran on a physical Nucleo-C031C6. The IWDG reset (F1 on silicon) and F2 are therefore unverified.
- **Not played on three separate PCs.** The three-laptop route was tested on one PC (`test_relay.py`, real sockets, UDP discovery on loopback). A real LAN, and school Wi-Fi that may block broadcasts, were not tried.
- **R4 at the PC** fails inside Wokwi (§2); how it behaves on silicon over USB was not measured.
- **The board stopped taking input twice on 2026-12-02:**
    - Once before any reset: it still sent, at 84–90 % idle.
    - Once after R8's software reset: it then also stopped sending. Wokwi pauses a simulation whose tab is hidden, which may explain the second case.
    - The firmware's receive path was reviewed (ORE cleared, lock-free ring, no lost-wake-up path in the kernel), but the cause was not found.
    - Since 2026-12-04 the ISR also clears the framing, noise and parity flags (a flag left set is one way a UART model stops receiving). `$ASY` now reports the bytes received, receive errors, bytes dropped and lines the shell handled, once a second, so the next stop can be told apart: bytes not arriving, or arriving and not read. Neither change has run in Wokwi yet.
    - The shell does not beat the health task (it sleeps for input), so the watchdog would not notice a stuck shell.
- **`stats` showed `late 65535 ms`** for telem and display after a match. Both ran hundreds of times in those 61 s, so neither was 65 s late. The value was a wake-up *before* its release time: the negative difference wrapped as an unsigned number and hit the clamp in `prof_begin()`. Since 2026-12-04 the difference is signed and an early wake counts as 0 ms late. Why a wake came early was not found. It does not affect R1's tasks.
- **Wokwi's speed:** CPU figures are Wokwi's, several times slower than silicon; the silicon figures are estimates only.
- **The screenshot** (§1) is the station's real view code drawing a match from the firmware's C on the PC (`host/sitl.py`), rendered off-screen, not a capture of a Wokwi session.
- **RAM headroom:** ≥ 1 KB free is not met (488 B; §5).
- **The final build in Wokwi:** see §1. The 2026-12-04 changes passed the host tests but were not run in Wokwi.

---

## 10. AI use

**Tool:** Claude Code (Anthropic's coding agent; Claude models, Opus 5.5 on
2026-12-02 and 2026-12-04), used in VS Code, from the start of project 20 (2026-11-15) to this
report. The repository's `CLAUDE.md` status table records each session's work.

**What it was used for:**

- **Code:** it wrote and changed most of project 20's code:
    - `app.c` and `arena/arena.c` (the game and its move onto the board);
    - this folder's fixed `uart.c` and `oled.c`, `Main.c`'s reset path and task tuning;
    - the station's 3D view, its relay (`--host`/`--join`), and the prediction and smoothing that hide Wokwi's link stops;
    - the host tests and the fuzz test;
    - the launch scripts.
- **Measurement and debugging:** it wrote and ran the scripts that measured R1–R9 in Wokwi over the serial port. It diagnosed Wokwi-specific faults: the UART byte loss and deadlock, the reset path, and the link stops.
- **Documents:** it drafted the proposal's updated plan, the design review, the measurement record, HowItWorks.md, the demo script and slide content (Demo.md), and this report.

**What the team did and decided:**

- chose the project and the game, and its rules and look;
- decided the scope changes: Power Station Wars on the board, three human players and no bots, lower graphics, bigger drones and hit box, no music, no frame cap, renamed launch scripts, Space to fire;
- makes the presentation itself;
- ran and played the game in Wokwi, and reported what felt wrong (lag, stalls);
- decided to leave the RAM headroom as it is.

**Verification:**

- Register and bit names were checked against the ST/CMSIS headers (§8), as slide 26 asks.
- Every number in this report comes from a measurement or test whose output is in the repository.

**What each member changed or wrote by hand, and can explain:**
*[TEAM: each member adds two or three lines here before submitting, e.g. the
parts of `app.c`, `Main.c` or the station they reviewed or changed and can
explain in the oral.]*

---

## 11. Appendix

### A. `stats` and `health` after 61 s of a 3-player match (Wokwi, 2026-12-02)

```
over the last 61004 ms:
task     pri  cpu%   stack used/size   period  runs  resp avg/max us  late  over
input      6   0.0    36/160   words   10 ms  6096    119/235       0 ms    0
app        5   9.7    82/192   words   20 ms  3048   2079/3000      1 ms    0
telem      3   8.5   188/288   words  100 ms   610  10177/29456  65535 ms    0
display    2   7.1   176/256   words  150 ms   406  12379/63528  65535 ms    0
health     1   0.0   178/272   words
shell      4   1.1   252/368   words
idle       0  73.3    16/64    words
switches 50531, i2c errors 0, oled 16641 bytes in 116 flushes, uart tx waits 966, rx dropped 0, rx overruns 0, bad $ lines 0
R4 on the board: key line in -> its DRN out: max 153 ms, avg 55 ms, 358 keys; OLED redraws 59
heartbeats: input=17224 app=8612 display=1148 telem=1722
watchdog fed 687 times, 1 checks starved, missing now 0x00
last reset: none recorded - a simulator, most likely (CSR2 0x00000000)
```

The complete serial log of that run, with R8's reset, is
[measurements-2026-12-02.log](measurements-2026-12-02.log).

### B. Host test output, final build (summary; full text in host-tests-2026-12-04.txt)

```
host/test_health.c     2 of 2 checks pass
host/test_app.py       43 of 43 checks pass
host/test_relay.py     24 of 24 checks pass
host/test_fuzz.py      90000 steps (30 min of game time), seed 2026: 38 matches started
                       ok  R9: out-of-range states: 0 (limit 0)
arena/test_arena.py    129 of 129 checks pass
```

### C. Build

```
build.bat   FLASH: 29424 B of 32 KB (89.79 %)   RAM: 11800 B of 12 KB (96.03 %)   zero warnings   (final, 2026-12-04)
build.bat   FLASH: 29316 B of 32 KB (89.47 %)   RAM: 11784 B of 12 KB (95.90 %)   zero warnings   (measured in Wokwi, 2026-12-02)
```
