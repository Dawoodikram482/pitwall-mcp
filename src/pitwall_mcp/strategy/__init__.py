"""Pit Wall's strategy model: deterministic, fitted from real laps, backtested.

The language model explains; this package calculates (design decision 005). Everything here
is plain Python over a ``RaceData`` snapshot, so the same inputs always give the same numbers.

- ``model``: a lap-time model per race (driver pace, compound offset and degradation, fuel).
- ``pitloss``: time lost to a pit stop, measured from real stops under green, VSC and SC.
- ``simulate``: a driver's race time for any stint plan, with the race's real neutralisations.
- ``backtest``: how well the model reproduces real races.
"""
