# 6. A deterministic strategy model, fitted per race

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Pit Wall answers "what if" questions: would a one-stop have won, was pitting under the VSC
right, how much did a late stop cost. A language model asked to estimate that will produce
confident, unrepeatable numbers. Design decision 005 says the LLM explains and a
deterministic model calculates. That model has to be good enough to rank strategies, honest
about where it is guessing, and checked against real races.

The data is OpenF1 timing for 2023 to 2026: lap times, tyre stints with ages, pit stops,
race control (SC and VSC) and gaps. It has known faults: neutralisations without an end,
stint boundaries one lap off the pit flag, red-flag laps lasting half an hour, damp phases
on slick tyres, and compounds a race barely used.

## Decision

**Lap times.** For each race, fit
`pace[driver] + offset[compound] + degradation[compound] × tyre age + fuel × lap` to clean
green-flag laps with least squares, trimming residuals beyond 3 robust sigmas.

- Driver pace absorbs car and driver; offsets are relative to a new medium; degradation is
  linear per lap of tyre age; one fuel-and-track term per race.
- A compound is estimated only with at least 3 stints and 40 clean laps. Its parameters must
  also be plausible (offset within ±2 s, degradation between −0.03 and 0.30 s per lap),
  otherwise the race is refitted without it.
- Missing or dropped compounds come from the same circuit in other seasons, then from priors
  shipped with the package (`strategy/priors.json`, the median of fitted races, written by the
  backtest). Every parameter records its source.
- Wet races (over 10% of laps on intermediates or wets) are not modelled.

**Clean laps** exclude lap 1, pit in and out laps, SC and VSC laps and the lap after, laps
where the whole field is more than 7% off its usual pace, red-flag laps, and a driver's laps
slower than 110% of their median.

**Data repairs**, applied in the race snapshot and never written back:

- an open-ended neutralisation ends before the next one starts, or at the last slow lap of
  its run;
- stint ends are aligned with the pit-in flag when they are one lap off;
- a lap over three times the field's usual lap includes a red-flag stoppage.

**Pit loss** is measured, not assumed:

- green flag: in-lap plus out-lap minus the driver's clean laps either side;
- VSC or SC: growth of the gap to the leader over the in-lap and out-lap, minus the median
  growth of cars that did not stop (lap times under a neutralisation are not comparable
  between cars);
- stops outside 5 to 45 s are left out; a condition needs 2 (neutralised) or 3 (green) stops,
  otherwise the circuit's other races, the package priors, or a fixed share of the green loss.

**Simulation** of a stint plan for one driver: real lap 1; modelled green laps; on neutralised
or slow laps the driver's real time, or, where they pitted in reality, the time of the
non-stopping car nearest to them on track; the measured loss per stop; no loss for a tyre
change under red flag. A comparison simulates the real plan too, and reports the difference.
That difference is applied to the real race time to estimate a finishing position.

## What the model ignores, and why that is acceptable

| Not modelled | Effect | Why acceptable |
| --- | --- | --- |
| Traffic and dirty air | Real races are slower than predicted (median −3.6 s per race) | Equal for two plans of the same driver, so the comparison cancels it; flagged in every result |
| Track position and overtaking difficulty | An undercut that rejoins behind a slower car loses more | Flagged; position effects need the agent's judgement and the gap data |
| Non-linear tyre cliffs | Very long stints may be optimistic | Stints beyond the race's oldest tyre plus 3 laps are flagged as extrapolated |
| Temperature changes in the race | Degradation can change over a race | One set of parameters per race; acceptable over a race distance |
| Other cars reacting | Rivals would respond to a different strategy | The estimated position keeps rivals' real races and says so |
| Starts and lap 1 | | The real lap 1 is used for every plan |

## Alternatives considered

- **Let the LLM estimate:** unrepeatable and unverifiable; rejected by decision 005.
- **One global model across races:** more data, but circuits differ too much in degradation
  and pit loss; the per-race fit with circuit priors keeps the circuit's character.
- **Quadratic or piecewise degradation (tyre cliffs):** fits better in-sample, but with 3 to 20
  stints per compound per race it overfits; linear with an extrapolation warning is honest.
- **Pit loss from pit-lane times only:** misses the slow in-lap and the cold-tyre out-lap, and
  says nothing about neutralised stops, which are the interesting ones.
- **A full race simulator with overtaking:** far more assumptions than the data can support.

## Consequences

- The backtest (`uv run poe backtest`, `docs/backtest.md`) is the model's contract. On the
  2026 season: held-out lap error 0.59 s against 1.37 s for a no-tyre-model baseline, the
  model better on 813 of 887 held-out stints, and real strategies replayed to a median of
  4.5 s (0.08% of race time).
- PW-15 exposes the model as MCP tools; results carry their sources and notes, so the agent
  can say where a number came from and how far to trust it.
- Rerunning the backtest on 2023 to 2026 (Neon) and committing the new priors is part of
  upgrading the model.
