# Final demo — script, presentation content, oral preparation

Lab 19, **B5 demo checklist**, for Power Station Wars. Part 1 is the order of
the demo, with what to type and what the audience should see. Part 2 is what
goes on each slide of the presentation, which the team makes. Part 3 prepares
the oral: the questions most likely to come, with short answers and where in
the code each answer is.

Roles below are suggestions: **A** = Artur An (host PC, Wokwi),
**R** = Adilov Rustam (laptop 2, Beeline), **J** = Abdurahimov Jahongir
(laptop 3, Ucell).

---

## Part 1 — The demo, step by step (about 12 minutes)

### Before the session (the day before)

- [ ] Report PDF ([Report.pdf](Report.pdf)) and the tagged commit (`final`)
      submitted. The tag is on GitHub: `git ls-remote mine` shows `refs/tags/final`.
- [ ] Every laptop: `git pull`, then `uv sync` once (or `pip install pyserial`).
- [ ] Laptops 2 and 3 joined once over the room's network or Radmin VPN, and the
      host's firewall let Python in (README, "Players 2 and 3").
- [ ] The whole demo rehearsed once, **timed**.

### B5 checklist, in demo order

| # | Who | Do / type | The audience sees | B5 item |
|---|---|---|---|---|
| 1 | A | a fresh clone (`git clone https://github.com/Arth721/athur-s-copy-of-power-station.git`), then in `projects2026_arm\20_Drone_Shooting_Range`: `build.bat` | `Build OK`, **zero warnings**, `FLASH: 29424 B … 89.79 %`, `RAM: 11800 B … 96.03 %` | fresh clone → build |
| 2 | A | `host\run.bat` | `2 of 2`, `43 of 43`, `24 of 24 checks pass`, `R9: out-of-range states: 0` | host tests all PASS |
| 3 | A | 30-second pitch (below) while step 4 starts | — | pitch |
| 4 | A | `host_game.bat Artur`, then in VS Code: F1 → **Wokwi: Start Simulator** (keep its tab visible) | the board's banner; read it aloud (below) | simulate, banner |
| 5 | R, J | `join_game.bat Rustam <host IP>` / `join_game.bat Jahongir <host IP>` | the host's console: `Rustam joined, flying for BEELINE`, `Jahongir joined, flying for UCELL` | — |
| 6 | A | in the station's console: `who`, then `start` | `MATCH starts in 3 s`, 3-2-1-GO on all three screens | live demo |
| 7 | all | click the picture; fly (**W A S D**, **← →**), aim (**↑ ↓**), fire (**Space**), altitude (**1-5**, **Q E**); pick up a heal or gun upgrade over the centre; shoot a station's core | hits in the event feed, HP bars falling, a station falls | target behaviour |
| 8 | A | show the slide with R1–R9 (Part 2, slide 6) | — | one slide: requirement / limit / measured / pass |
| 9 | A | `stats` in the station's console, after ≥ 60 s of play | the task table: `over` 0 for every task, stacks ≤ 75 %, `R4 on the board: … max … ms` | `stats` after the demo |
| 10 | A | `hang app` | see "The fault", below | fault injected live |
| 11 | all | questions | — | every member explains their code |

**Wokwi notes.** Keep the Wokwi tab visible: Wokwi pauses a simulation whose tab
is hidden. If the board stops answering commands but keeps sending (the open
issue in Report §9), stop and start the simulator; it boots into the lobby and
the laptops reconnect by themselves.

### The 30-second pitch (read aloud, ~75 words)

> "Power Station Wars is a three-player drone battle. Each of us defends a power
> station — Yandex, Beeline, Ucell — and shoots the others' cores. The whole
> game runs on one STM32C031 with 12 KB of RAM: flight physics, bullets, hit
> tests, the lobby, the results. The PCs only draw it in 3D and send keys over
> the network. Six RTOS tasks share the chip, a watchdog guards them, and we
> measured all nine requirements in Wokwi. Let us show you."

### The banner (what the board prints at boot)

```
=== SOC3050 project 20 - Power Station Wars: Yandex vs Beeline vs Ucell ===
  reset    : none recorded - a simulator, most likely (CSR2 0x00000000; booted on MSP, ...)
  pad      : buttons + ADC ready
  oled     : SSD1306 at 0x3C
  watchdog : IWDG 1000 ms, fed by health every 250 ms if all 4 tasks beat
  station  : uv run tools/station/station.py [--host] - the city in 3D; type help there
  you      : player 0 (the host), flying for YANDEX.  start: a match (2-3 players); test: alone
```

What to say: the reset cause is read from `RCC->CSR2` (none in a simulator);
the pad and the OLED were found; the watchdog is fed only while all four
periodic tasks beat.

### The fault: `hang app` (F1, the demo fault)

Type `hang app` in the host's console. The app task blocks forever; the game
freezes on every screen.

| Time after `hang app` (measured, Wokwi 2026-12-02) | The console shows |
|---|---|
| ~0 ms | `hang: app - watch 'health', LD4 and the screen` |
| ~280 ms | `health: NOT feeding the watchdog - missing: app (IWDG resets within 1000 ms on silicon)` |
| ~1 270 ms | `health: no IWDG reset after 1100 ms - no hardware watchdog here? NVIC_SystemReset()` |
| ~1 310 ms | the banner again |
| ~1 770 ms | telemetry again; the game is back in the lobby |

What to say: health is the **lowest**-priority task, so anything that hogs the
CPU starves it too. It feeds the watchdog only when every task has beaten. On
silicon the IWDG would reset the chip within 1 s; Wokwi has no IWDG, so health
resets the board itself — R8, limit 1.6 s, measured 1.27 s. After the reset the
laptops are still connected; type `who` and `start` again if there is time.

---

## Part 2 — What goes on the slides

The team makes the presentation. Below is the content for each slide, with
the source each figure comes from, so nothing on a slide needs a new number.
Suggested: 8 slides, ~5 minutes, before the live part.

**Slide 1 — Title.** Power Station Wars · SOC3050 final project, track A
(game) · Artur An (U2310033), Adilov Rustam (U2310020), Abdurahimov Jahongir
(U2310012) · STM32C031C6 (Nucleo-C031C6) in Wokwi. Picture:
[station-view.svg](station-view.svg).

**Slide 2 — What it is.** Three players, three laptops, three power stations on
40 m towers above a city. Fly a drone, shoot the other stations' cores (26–34 m
up); last station standing wins. Rules in one line each: drone 100 HP, −15 a
hit, back after 2 s; station 100 HP, −10/15/20 by gun level, mends +5 every
1.5 s; heals and gun upgrades over the centre. (README, "Playing".)

**Slide 3 — The board computes, the PC draws.** The architecture diagram
(Report §3, first block): laptops 2, 3 —TCP 4100→ host station (relay, adds
`@1`/`@2`) —TCP 4000→ Wokwi's USART2, 115 200 baud. The board runs the whole
match; the PCs draw it in 3D and send keys. (HowItWorks §1, §3.)

**Slide 4 — Six tasks on one chip.** The task table (Report §3): input 10 ms p6,
app 20 ms p5, shell on a line p4, telem 100 ms p3, display 150 ms p2, health
250 ms p1 — and the priority argument in two lines: shortest period and the
fixed game step on top; health lowest, so a hog starves it and the watchdog
fires. Shared data: `app_lock`, `print_lock`, `bus_lock`, all with priority
inheritance.

**Slide 5 — A key's journey.** Key down on laptop 2 → `$KEY,w,1*CS` over TCP →
relay adds `@1 ` → UART ISR → lock-free 128 B ring → one wake-up a line → shell
→ `app_lock` → arena step → next telemetry cycle → every station draws it.
Board's own figure: max 153 ms, average 55 ms. (HowItWorks §9.)

**Slide 6 — Requirements: the one slide B5 asks for.** Copy Report §2's table:

| # | Requirement | Limit | Measured | Pass |
|---|---|---|---|---|
| R1 | app, input on time | over 0; late ≤ 2 ms | over 0; late 1 / 0 ms | ✅ |
| R2 | OLED kept current | ≥ 0.9 redraws/s | 0.97/s | ✅ |
| R3 | I²C bytes per OLED frame | ≤ 1 088 B | 282 B | ✅ |
| R4 | key → its frame | ≤ 200 ms | board 153 ms; PC 359 ms (Wokwi link stops) | board ✅ / PC ❌ |
| R5 | CPU idle in play | ≥ 30 % | 73.3 % | ✅ |
| R6 | every stack | ≤ 75 % | max 68.8 % | ✅ |
| R7 | serial load; lost frames | ≤ 60 %; 0 | 28.4 %; 0 of 5 053 | ✅ |
| R8 | hung task → reset | ≤ 1.6 s (Wokwi) | 1.27 s | ✅ |
| R9 | random input never breaks it | 0 bad states | 0 in 90 000 steps | ✅ |

**Slide 7 — What we found and fixed.** Pick three (Report §6–§7,
README "Changed from the shared library"):
- GCC stored the UART's TX index before the byte → stale bytes (`$,RN`): a compiler barrier.
- A queue call per received byte was slower than a byte in Wokwi → lost key lines: a lock-free ring, one wake-up a line.
- Telemetry and the OLED took ~56 % of the CPU → 0–5 % idle: an integer frame writer, the OLED redrawn ≤ 1/s outside the lock → 73 % idle.
- Wokwi stops the serial link ~0.4 s every ~2.6 s → the station predicts your drone from your keys: frozen frames 15 → 0 in 45 s.

**Slide 8 — Honest limits.** No real hardware (IWDG, F2 unverified); R4 at the
PC fails inside Wokwi; the board twice stopped taking input in Wokwi (receive
counters added to `$ASY` to tell why); 488 B RAM free, under the 1 KB rule
(decision D2). AI use disclosed in Report §10. (Report §9.)

---

## Part 3 — Oral preparation

B6 gives 5 points for "every member explains the lines asked", and a line nobody
can explain scores zero for that question. Each member should be able to
explain the files of their part, and everyone the first five questions.

| Question | Short answer | Where |
|---|---|---|
| Why is health the lowest priority? | So that anything hogging the CPU starves it too; it then stops feeding the watchdog, and the board resets. A watchdog fed from a high task would hide a hog. | `Main.c`, `task_health` |
| Why is the shell above telem and display but below app? | It carries the players' keys, so it must not wait behind slow tasks; but a key line takes `app_lock`, and app's 20 ms step must not wait for it. | Report §3; `Main.c` top comment |
| What does `app_lock` protect, and what is priority inheritance? | The match state, written by app and shell, read by telem and display. If a low task holds it, it is lent the waiter's priority, so a middle task cannot delay the holder. | `_lib/os.c`, `os_mutex_lock` |
| How does a byte get from the UART to the shell? | The ISR puts it in a 128-byte lock-free ring (ISR writes head, shell writes tail) and posts one wake-up token per line. | `uart.c`, `USART2_IRQHandler`, `uart_getc` |
| Why the compiler barrier in `tx_put`? | Without it GCC stored the index before the byte; the ISR could send a stale byte. | `uart.c`, `tx_put` |
| How do laptops find the host? | A UDP broadcast `POWERSTATIONWARS?` to port 4100; the host answers; then TCP 4100. Over a VPN, give the IP. | `station.py`, `find_server`, `Relay` |
| How does the board know which player a line is from? | The host's relay puts `@1 ` or `@2 ` in front of each laptop's lines. | `station.py`, `Relay`; `app.c`, `app_line` |
| What is a frame, and how is it checked? | `$BODY*CS`: CS is the XOR of the body's bytes in hex. A bad one is dropped and counted. | HowItWorks §5.1 |
| Why integers, not floats, on the board? | The M0+ has no FPU; software floats are slow in Wokwi. Positions are mm, angles 1024 to a turn, a sine table. | `arena/arena.c` |
| Why does the picture not freeze when Wokwi stalls? | The station draws 50 ms behind the board's clock, carries others on at their speed, and predicts your own drone from your keys with a float copy of the flight model; corrections fade over 0.12 s. | `l20_arena.py`, `_carry`, `_predict`, `_smooth` |
| How did you measure R4 on the board? | The shell stamps a key line's arrival; the telemetry task stamps when that drone's frame goes out; `stats` prints max/avg. | `app.c`, `app_key_latency` |
| What happens on `spin app`? | Every lower task starves, health included; on silicon the IWDG resets the chip; in Wokwi (no IWDG) nothing recovers. | Report §7, F2 |
| Why 488 B free RAM, below the 1 KB rule? | Stacks were sized from measured high-water marks with margin; the team chose to leave it (D2). | DesignReview §4 |

Files and who should know them (suggestion — adjust to who actually reviewed
what, and write the same in Report §10):
- **A**: `Main.c` (tasks, priorities, health, reset), `uart.c`, `shell.c`, `prof.c`.
- **R**: `app.c` (lobby, players, telemetry, OLED), `arena/arena.c` (rules, flight, hits).
- **J**: `tools/station/station.py` (`Link`, `Relay`, `find_server`), `views/l20_arena.py` (drawing, prediction).
