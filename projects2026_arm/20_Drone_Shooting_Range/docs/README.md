# Power Station Wars — the hand-ins

SOC3050 final project (Lab 19), track A (game). Team: Artur An (U2310033),
Adilov Rustam (U2310020), Abdurahimov Jahongir (U2310012).

## The documents

| Document | Lab 19 | What it is |
|---|---|---|
| [Proposal.md](Proposal.md) | B2, week 1; week 4's "updated plan" | the one-page proposal (MVP, target, stretch, R1–R9), then the dated updated plan, with the original kept below it |
| [DesignReview.md](DesignReview.md) | B3, week 2 | the design review of the system as built: architecture, shared data, tasks and priorities, timing, serial and memory budgets, test plan, faults, the B3 checklist ticked |
| [DesignReview-2026-11-25.md](DesignReview-2026-11-25.md) | B3, week 2 | the review as first written, kept for comparison |
| [Measurements-2026-12-02.md](Measurements-2026-12-02.md) + [.log](measurements-2026-12-02.log) | week 5 | how every requirement was measured in Wokwi, and the raw serial log |
| [Report.md](Report.md) / [Report.pdf](Report.pdf) | B4, week 6 | the final report, the 11 sections of the template |
| [HowItWorks.md](HowItWorks.md) | — (extra) | how the system operates: the devices and their connections, discovery, the relay, the sockets, the frames, the RTOS, the drivers, the game step, a key's journey |
| [Demo.md](Demo.md) | B5 | the demo in order, the pitch, the fault demo, what goes on each slide, oral preparation |
| [host-tests-2026-12-04.txt](host-tests-2026-12-04.txt) | B4 §6, §11 | the full output of every host test on the final build |
| [station-view.svg](station-view.svg) | B4 §1 | the screenshot |
| the presentation (.pptx) | B5 | made by the team, from Demo.md Part 2 |

How to run the game, the controls and the commands: [../README.md](../README.md).

## Lab 19's week-by-week checklist (B1), and where each item is

| Week | Item | Done | Where |
|---|---|---|---|
| 1 | track chosen, team formed (1–2) | ✓ track A / ⚠ team of **three** — to be agreed with the instructor | Proposal |
| 1 | proposal ≤ 1 page, ≥ 5 measurable requirements (unit, limit, method), MVP ≤ 3 lines | ✓ 9 requirements | Proposal, "The original plan" |
| 1 | template builds, `host\run.bat` passes | ✓ | — |
| 2 | architecture diagram, every arrow's protection | ✓ | DesignReview §1 |
| 2 | task table and the priority argument | ✓ | DesignReview §2 |
| 2 | timing budget, estimates marked | ✓ | DesignReview §3 |
| 2 | memory budget from the build | ✓ | DesignReview §4 |
| 2 | test plan; ≥ 3 faults with defined behaviour | ✓ F1–F6 | DesignReview §5, §6 |
| 2 | B3 checklist ticked | ✓ (RAM ≥ 1 KB: ✗, 488 B — decision D2) | DesignReview §7 |
| 3 | core logic in pure C with host tests | ✓ `app.c`, `arena/arena.c`, 4 host test programs | Report §6 |
| 3 | first on-board run, banner and `stats` saved | ✓ | Measurements, log |
| 3 | zero warnings, every commit | ✓ | `build.bat` |
| 4 | MVP live in Wokwi | ✓ (range, then Power Station Wars) | Proposal, updated plan |
| 4 | host tests incl. a fuzz or long run | ✓ `host/test_fuzz.py`, 90 000 steps | Report §6 |
| 4 | updated plan: in / out | ✓ | Proposal, "Updated plan" |
| 5 | every requirement measured, method written | ✓ R1–R9 | Measurements; Report §2 |
| 5 | fault demo repeatable | ✓ `hang app` (F1) | Report §7; Demo Part 1 |
| 5 | `stats` after a long run: no `over`, stacks ≤ 75 % | ✓ over 0; max 68.8 % | Report §11 A |
| 6 | report as PDF | ✓ | Report.pdf |
| 6 | repository tagged `final`; build and host tests clean from a fresh clone | ✓ | Report header; checked on a fresh clone 2026-12-04 |
| 6 | demo checklist (B5) rehearsed once, timed | team | Demo.md |

## What is left for the team

1. **Report §10**: each member writes two or three lines on what they reviewed
   or changed and can explain (the `[TEAM: …]` placeholder), then the PDF is
   rebuilt.
2. **The presentation** (.pptx), from Demo.md Part 2.
3. **The team size**: Lab 19 allows 1–2; agree the team of three with the
   instructor.
4. Rehearse the demo once, timed (Demo.md Part 1).
