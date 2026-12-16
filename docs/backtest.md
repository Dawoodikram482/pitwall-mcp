# Strategy model backtest (2026)

Generated 2026-12-16 by `pitwall_mcp.strategy.backtest` from 23 races (22 modelled). Regenerate with `uv run poe backtest`.

## Summary

| Check | Result |
| --- | --- |
| Held-out stints | 887 stints, 16822 laps |
| Lap time error, model | 0.587 s per lap (mean absolute) |
| Lap time error, baseline (driver's median lap, no tyre model) | 1.368 s per lap |
| Stints where the model beats the baseline | 813 of 887 |
| Race replays (real strategy, simulated) | 219 finishers |
| Race time error, median absolute | 4.45 s (0.078% of race time) |
| Race time bias, median (simulated - real) | -3.57 s |
| Green pit loss vs same circuit's other races | needs a circuit raced in more than one season |

How to read it: the lap error is the model's quality on laps it did not see. The race bias
is negative because the model predicts clean-air pace and real races lose time in traffic;
comparing two plans for the same driver cancels it.

## Priors

Used where a race had too little of a compound: the median of 21 dry races (2026).

| Compound | Offset vs medium | Degradation per lap |
| --- | --- | --- |
| HARD | +0.019 s | 0.0487 s |
| MEDIUM | +0.000 s | 0.0515 s |
| SOFT | -0.005 s | 0.0488 s |

Fuel and track effect: -0.0550 s per lap.

## Per race

| Race | Lap MAE | Held-out MAE (baseline) | Replay median error | Green pit loss | Compounds (offset / degradation) |
| --- | --- | --- | --- | --- | --- |
| 2026 Australian Grand Prix | 0.323 | 0.659 (1.215) | -0.8 s | 24.8 s | S -1.02/0.056, M +0.00/0.000, H -0.69/0.041 |
| 2026 Chinese Grand Prix | 0.287 | 0.458 (1.529) | -7.1 s | 29.9 s | M +0.00/0.124, H +0.31/0.035, S -0.01/0.049 (prior) |
| 2026 Japanese Grand Prix | 0.246 | 0.426 (1.740) | -5.0 s | 22.3 s | M +0.00/0.053, H +0.01/0.046, S -0.01/0.049 (prior) |
| 2026 Miami Grand Prix | 0.236 | 0.492 (0.976) | -3.5 s | 19.7 s | S -0.82/0.010, M +0.00/0.018, H -0.51/0.026 |
| 2026 Canadian Grand Prix | 0.355 | 0.685 (1.256) | -8.8 s | 22.1 s | S +0.01/0.000, M +0.00/0.000, H +0.02/0.049 (prior) |
| 2026 Monaco Grand Prix | 0.696 | 0.992 (1.246) | -6.7 s | 21.5 s | S +0.05/0.027, M +0.00/0.042, H +0.42/0.041 |
| 2026 Barcelona Grand Prix | 0.338 | 0.509 (1.170) | -1.0 s | 23.8 s | S +0.20/0.114, M +0.00/0.183, H +0.31/0.132 |
| 2026 Austrian Grand Prix | 0.322 | 0.475 (1.015) | -1.8 s | 21.5 s | S +0.22/0.058, M +0.00/0.081, H -0.07/0.074 |
| 2026 British Grand Prix | 0.302 | 0.531 (1.498) | -7.5 s | 21.0 s | M +0.00/0.051, H -0.04/0.068, S -0.01/0.049 (prior) |
| 2026 Belgian Grand Prix | 0.264 | 0.516 (1.221) | -2.8 s | 23.2 s | M +0.00/0.085, H +0.40/0.056, S -0.01/0.049 (prior) |
| 2026 Hungarian Grand Prix | 0.390 | 0.567 (1.335) | -2.5 s | 22.0 s | S -0.02/0.052, M +0.00/0.049, H -0.18/0.079 |
| 2026 Dutch Grand Prix | 0.338 | 0.562 (1.174) | -4.4 s | 19.8 s | S +0.15/0.061, M +0.00/0.082, H +0.25/0.054 |
| 2026 Italian Grand Prix | 0.281 | 0.634 (1.152) | -5.1 s | - | S -0.07/0.047, M +0.00/0.027, H +0.09/0.020 |
| 2026 Spanish Grand Prix | 0.599 | 0.973 (2.332) | -2.5 s | 26.6 s | S +0.61/0.000, M +0.00/0.066, H +0.06/0.010 |
| 2026 Azerbaijan Grand Prix | 0.255 | 0.488 (2.056) | -7.9 s | - | S -0.10/0.009, M +0.00/0.022, H +0.02/0.049 (prior) |
| 2026 Bahrain Grand Prix | 0.641 | 0.938 (1.546) | -10.0 s | 27.1 s | S -0.40/0.018, M +0.00/0.023, H -0.97/0.036 |
| 2026 Singapore Grand Prix | 0.360 | 0.636 (1.405) | -5.0 s | 24.2 s | S -0.70/0.056, M +0.00/0.025, H +0.02/0.049 (prior) |
| 2026 United States Grand Prix | 0.335 | 0.486 (1.487) | -0.3 s | 21.6 s | S +0.21/0.051, M +0.00/0.083, H +0.03/0.063 |
| 2026 Mexico City Grand Prix | 0.270 | 0.444 (0.994) | -2.2 s | 23.7 s | S +0.04/0.025, M +0.00/0.038, H +0.02/0.049 (prior) |
| 2026 São Paulo Grand Prix | not modelled: 2026 São Paulo Grand Prix was run on intermediates or wets for 36% of laps; the model covers dry running only. | | | 26.4 s | |
| 2026 Las Vegas Grand Prix | 0.329 | 0.964 (1.366) | +6.5 s | - | M +0.00/0.000, S -0.01/0.049 (prior), H +0.02/0.049 (prior) |
| 2026 Qatar Grand Prix | 0.337 | 0.533 (1.321) | +0.9 s | 28.0 s | M +0.00/0.074, H -0.01/0.051, S -0.01/0.049 (prior) |
| 2026 Abu Dhabi Grand Prix | 0.292 | 0.473 (1.223) | -2.7 s | 23.5 s | S -0.82/0.094, M +0.00/0.066, H +0.02/0.049 (prior) |
