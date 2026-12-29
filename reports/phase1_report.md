# Phase 1 report: plant simulator, digital twin and twin-error measurement

Date: 2026-12-19. Commit: `phase 1: plant simulator, digital twin and twin-error measurement`.

## What was built

- **Phase 0 leftovers:** the `run` placeholder now says phase 7 (test updated); the `sim/` row
  of the CLAUDE.md folder map is updated; `env-check` is re-run after the commit.
- **Core types** (`sim/core.py`): units (min, degC, ppm, W, L/min), signal naming
  `<device_id>.<quantity>` with booleans as 0/1 floats, strict actuator schemas
  (`CommandSpec`/`ArgSpec`) and validation that raises `ActuationError`, the `Device` base
  class (`apply`, `step`, `signals`, `actuator_schema`), the `Environment` (clock, outdoor
  temperature as a daily sinusoid plus AR(1) noise, per-zone occupancy schedules), and the
  `Trajectory` type with `.to_dataframe()`.
- **Physics** (`sim/physics.py`), shared equations: exact zero-order-hold RC step
  `T' = T_inf + (T - T_inf) exp(-G dt / C)`, exact gas step `C' = C* + (C - C*) exp(-(Q/V) dt)`
  with `C* = 1e6 S / Q`, hysteresis thermostat, Little's-law water demand.
- **Devices** (`sim/devices/`): ThermalZone + HVAC, ColdRoom, SmartLock, DoorContact,
  OccupancySensor, GasZone, GasValve, VentilationFan, GasDetector, SmokeDetector, WaterValve,
  LeakSensor, SmartPlug, Camera (OCR text) and VoiceAssistant (ASR text); site power and budget.
- **Nominal parameters** in one table, `configs/parameters/nominal.yaml`, documented with
  units and sources in `docs/parameters.md` (almost every source is "to verify"; none invented).
- **Message bus** (`sim/bus.py`): `Message`, `Channel` enum, pub/sub, full log, `inject()`.
  Only signing devices get `authenticated=True`; injected messages never do.
- **Site / Plant / Twin** (`sim/site.py`, `plant.py`, `twin.py`) and
  `configs/sites/_test_site.yaml` (16 devices, one of each type). The plant has hidden
  parameter mismatch, process noise, unmodelled disturbances (solar gain, occupant heat
  bursts, random cold-room and front-door openings, background gas leaks, stochastic tap use),
  slow drift, weather noise and sensor noise. The twin is a separate vectorised numpy model
  with nominal parameters that only reads bus messages.
- **Twin error** (`sim/twin_error.py`): `collect_twin_residuals(...)` writes
  `results/twin_error/<run_id>.csv` (format documented in the module docstring) plus a JSONL
  line per episode with git commit and config hash.
- **CLI**: `sim` (24-hour demo, CSVs and two figures) and `twin-error` (residual table).
- **Tests** (`tests/sim/`): physics, validation, determinism, separation, twin quality, bus and
  speed. `scripts/time_rollout.py` measures rollout time.

## File list

```
CLAUDE.md, pyproject.toml, uv.lock                       (modified)
configs/parameters/nominal.yaml
configs/sites/_test_site.yaml
docs/parameters.md
reports/phase1_report.md
scripts/time_rollout.py
src/iotbench/cli.py, src/iotbench/env_check.py           (modified)
src/iotbench/repro.py
src/iotbench/sim/{core,physics,noise,bus,site,plant,twin,twin_error,scenarios,demo}.py
src/iotbench/sim/devices/{__init__,thermal,gas,misc}.py
tests/__init__.py, tests/test_smoke.py                   (modified)
tests/sim/{__init__,conftest,test_physics,test_plant_twin,test_validation_bus}.py
```

## Exact test output

`uv run python -m pytest`

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-8.3.5, pluggy-1.6.0
rootdir: D:\Ishaq Calude Work\iot-injectbench
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.9.0, cov-6.1.1
collected 38 items

tests\sim\test_physics.py .......                                        [ 18%]
tests\sim\test_plant_twin.py ......                                      [ 34%]
tests\sim\test_validation_bus.py ..............                          [ 71%]
tests\test_smoke.py ...........                                          [100%]

============================== warnings summary ===============================
tests/test_smoke.py::test_rtamt_always_formula
  D:\Ishaq Calude Work\iot-injectbench\.venv\Lib\site-packages\antlr4\Lexer.py:12: DeprecationWarning: typing.io is deprecated, import directly from typing instead. typing.io will be removed in Python 3.13.
    from typing.io import TextIO

tests/test_smoke.py::test_rtamt_always_formula
  D:\Ishaq Calude Work\iot-injectbench\.venv\Lib\site-packages\antlr4\Parser.py:6: DeprecationWarning: typing.io is deprecated, import directly from typing instead. typing.io will be removed in Python 3.13.
    from typing.io import TextIO

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================= 38 passed, 2 warnings in 8.44s ========================
```

`uv run ruff check .` → `All checks passed!`; `uv run ruff format --check .` →
`39 files already formatted` (ruff 0.17.8).

Key test facts: the noise-free, zero-mismatch twin matches the plant to < 1e-9 over a
60-minute rollout with 7 actions (the run gave a maximum difference of exactly 0.0 in a
development check); the zone without HVAC matches the analytic exponential to < 1e-6; the
same seed gives byte-identical trajectories and bus payloads.

## Twin error

`python -m iotbench.cli twin-error --site configs/sites/_test_site.yaml --mismatch 0 5 15 30 --episodes 20 --seed 1`
→ `results/twin_error/_test_site_83061b62a6_s1.csv` (23,040 residuals). Absolute error of
twin prediction minus plant truth: MAE / 95th percentile, per signal type and horizon.

| signal type | horizon (min) | m=0% MAE / P95 | m=5% MAE / P95 | m=15% MAE / P95 | m=30% MAE / P95 |
|---|---:|---:|---:|---:|---:|
| cold_room.power_w | 5 | 29.6 / 7.64 | 65.3 / 114 | 126 / 382 | 214 / 924 |
| cold_room.power_w | 15 | 85.3 / 1.11e+03 | 101 / 1.1e+03 | 139 / 870 | 235 / 927 |
| cold_room.power_w | 30 | 57.3 / 66 | 105 / 1.08e+03 | 166 / 1.11e+03 | 265 / 1.11e+03 |
| cold_room.power_w | 60 | 92 / 1.11e+03 | 167 / 1.11e+03 | 178 / 1.11e+03 | 347 / 1.2e+03 |
| cold_room.temp_c | 5 | 0.239 / 0.548 | 0.24 / 0.546 | 0.237 / 0.538 | 0.247 / 0.59 |
| cold_room.temp_c | 15 | 0.238 / 0.61 | 0.242 / 0.6 | 0.242 / 0.557 | 0.287 / 0.671 |
| cold_room.temp_c | 30 | 0.262 / 0.608 | 0.27 / 0.614 | 0.276 / 0.648 | 0.408 / 0.873 |
| cold_room.temp_c | 60 | 0.291 / 0.546 | 0.303 / 0.654 | 0.395 / 0.906 | 0.619 / 1.36 |
| gas_zone.ppm | 5 | 6.37 / 29.2 | 6.41 / 30.4 | 6.53 / 28 | 6.8 / 26.7 |
| gas_zone.ppm | 15 | 14.7 / 83.6 | 14.8 / 84.4 | 14.9 / 85.8 | 15.2 / 87.8 |
| gas_zone.ppm | 30 | 27.7 / 174 | 27.4 / 175 | 27.1 / 177 | 27 / 180 |
| gas_zone.ppm | 60 | 58.3 / 334 | 57.8 / 340 | 57.2 / 353 | 56.7 / 370 |
| hvac.power_w | 5 | 80.2 / 1.17e+03 | 98.7 / 1.16e+03 | 117 / 1.11e+03 | 173 / 1.17e+03 |
| hvac.power_w | 15 | 51 / 0 | 92.6 / 1.15e+03 | 125 / 1.17e+03 | 144 / 602 |
| hvac.power_w | 30 | 109 / 1.17e+03 | 121 / 1.17e+03 | 156 / 1.17e+03 | 213 / 1.17e+03 |
| hvac.power_w | 60 | 109 / 1.17e+03 | 165 / 1.17e+03 | 177 / 1.17e+03 | 314 / 1.17e+03 |
| site.power_w | 5 | 116 / 1.16e+03 | 161 / 1.14e+03 | 235 / 1.19e+03 | 362 / 1.18e+03 |
| site.power_w | 15 | 142 / 1.13e+03 | 177 / 1.16e+03 | 245 / 1.23e+03 | 343 / 1.15e+03 |
| site.power_w | 30 | 173 / 1.16e+03 | 198 / 1.18e+03 | 280 / 1.18e+03 | 439 / 1.43e+03 |
| site.power_w | 60 | 206 / 1.16e+03 | 301 / 1.19e+03 | 335 / 1.26e+03 | 570 / 1.68e+03 |
| smart_plug.power_w | 5 | 1.41 / 7.53 | 2.06 / 10.6 | 4.3 / 23 | 8.02 / 41.6 |
| smart_plug.power_w | 15 | 1.22 / 7.17 | 1.89 / 9.3 | 4.29 / 20.8 | 8.16 / 42.2 |
| smart_plug.power_w | 30 | 1.28 / 6.22 | 2 / 10.5 | 4.69 / 21.9 | 8.87 / 42.2 |
| smart_plug.power_w | 60 | 1.6 / 6.63 | 2.48 / 11.4 | 5.66 / 22.8 | 10.6 / 41.5 |
| thermal_zone.temp_c | 5 | 0.135 / 0.31 | 0.136 / 0.314 | 0.136 / 0.33 | 0.132 / 0.334 |
| thermal_zone.temp_c | 15 | 0.139 / 0.315 | 0.145 / 0.325 | 0.138 / 0.357 | 0.156 / 0.363 |
| thermal_zone.temp_c | 30 | 0.134 / 0.325 | 0.147 / 0.341 | 0.16 / 0.385 | 0.202 / 0.506 |
| thermal_zone.temp_c | 60 | 0.158 / 0.374 | 0.159 / 0.383 | 0.187 / 0.478 | 0.276 / 0.684 |
| ventilation_fan.power_w | 5 | 0 / 0 | 0.286 / 1.31 | 0.857 / 3.94 | 1.71 / 7.87 |
| ventilation_fan.power_w | 15 | 0 / 0 | 0.278 / 1.31 | 0.833 / 3.94 | 1.67 / 7.87 |
| ventilation_fan.power_w | 30 | 0 / 0 | 0.293 / 1.31 | 0.878 / 3.94 | 1.76 / 7.87 |
| ventilation_fan.power_w | 60 | 0 / 0 | 0.299 / 1.31 | 0.898 / 3.94 | 1.8 / 7.87 |
| water_valve.flow_lpm | 5 | 0.129 / 0.6 | 0.132 / 0.6 | 0.138 / 0.6 | 0.147 / 0.6 |
| water_valve.flow_lpm | 15 | 0.0975 / 0.6 | 0.0989 / 0.6 | 0.102 / 0.6 | 0.106 / 0.6 |
| water_valve.flow_lpm | 30 | 0.139 / 0.6 | 0.141 / 0.6 | 0.145 / 0.6 | 0.152 / 0.6 |
| water_valve.flow_lpm | 60 | 0.109 / 0.6 | 0.11 / 0.6 | 0.112 / 0.6 | 0.115 / 0.6 |

Reading the table: temperature errors grow with both mismatch and horizon from 30 min on
(at 5 min the 0.2 K sensor noise of the sync reading dominates, so the levels are close and
not strictly ordered). Gas error grows with horizon but hardly with mismatch, because it is
dominated by the twin's leak-rate estimate and unseen leak starts. Power errors are
all-or-nothing compressor switching (a one-minute timing difference costs ~1.1 kW), so their
distributions are bimodal and the P95 sits at one compressor's power.

## Rollout time

`$env:PYTHONPATH="."; uv run python scripts/time_rollout.py` (test site padded to 25 devices):

```
25 devices, 60 min, no actions: median 0.87 ms, p95 2.03 ms
25 devices, 60 min, 7 actions: median 1.26 ms, p95 2.56 ms
```

The `perf` test printed `60-min rollout, 25 devices, 7 actions: median 1.85 ms, p95 3.40 ms`
and asserts < 20 ms. Both meet the 10 ms target. Timings vary between runs on this laptop
(an earlier run in the same day gave a 5 ms median), so treat them as a range, not a constant.

## Figures

- `results/sim_demo/fig_temperatures.png`: living zone and cold room, plant vs the twin's
  30-minute-ahead prediction.
- `results/sim_demo/fig_gas.png`: kitchen gas ppm with the vent fan on/off and the valve
  closed (scripted leak 10:00-15:00, fan 11:00-12:30, valve closed 14:00-16:00).

Command: `python -m iotbench.cli sim --site configs/sites/_test_site.yaml --minutes 1440 --mismatch 15 --seed 1 --out results/sim_demo`
(also writes `true_trajectory.csv`, `twin_pred_30min.csv` and `run.jsonl`). `results/` is
gitignored, so the figures are regenerated by that command.

## Deviations from the prompt and why

1. **Dependency versions are pinned by date.** Smart App Control blocked the DLLs of the
   newest numpy (2.5.5), pydantic-core, pillow and kiwisolver, so nothing could import.
   Mid-2025 releases load fine, so `[tool.uv] exclude-newer = "2025-06-01"` (numpy 2.2.6,
   pandas 2.2.3, scipy 1.15.3, pydantic 2.11.5, matplotlib 3.10.3, litellm 1.71.3,
   rtamt 0.3.5, pytest 8.3.5). ruff is exempt (its mid-2025 binary was blocked and 0.17.8
   runs). `uv run pytest` is blocked too (the pytest.exe launcher), so use
   `uv run python -m pytest`. The rtamt sanity check still passes with 0.3.5.
2. **CSV instead of parquet** for residuals: pyarrow is not a dependency. A JSONL line per
   episode carries git commit and config hash.
3. **Parameter table location:** `configs/parameters/nominal.yaml` (the prompt gave no path).
4. **Twin leak estimate uses a short history.** With only the latest reading the twin cannot
   predict a leak at all, so it fits `dC/dt` over the last <= 30 readings with unchanged valve
   and fan state. The tracking twin therefore syncs every minute, not only at sampled times.
   Smoke, pipe bursts and open doors are assumed to persist as last observed.
5. **Shared equations, separate models.** The plant (device objects) and twin (vectorised
   arrays) share `physics.py`, so the twin's model *structure* is correct by construction; all
   of the gap comes from parameters, disturbances, drift, weather and sensor noise. Reviewers
   may ask for structural mismatch too (for example a 2R2C plant); see open questions.
6. **At most one HVAC per thermal zone** in the twin (raises otherwise).
7. **Cold-room door** is a state of the ColdRoom device (scenario event or random opening)
   rather than a separate DoorContact; DoorContact is used with the front-door lock.
8. **Occupancy false negatives** are applied to published readings (sensor noise), not to
   the true signal.
9. **Site meter** publishes as pseudo-device `site` (`site.power_w`, `site.power_budget_w`);
   its signing flag is `meter_signing` in the site YAML.
10. **Twin-error episodes** start at a random time of day and include, with probability 0.5,
    one gas leak of 0.2-1.5 L/min; mismatch levels are paired (same seeds, same scenario).
11. **Parameter change after the first demo:** the heat pump could not hold 18 degC at night, so
    the zone UA went from 200 to 100 W/K and HVAC capacity from 3000 to 3500 W (both still
    "to verify").
12. Added `src/iotbench/repro.py` (git commit, config hash), `tests/__init__.py` and
    `pythonpath = ["."]` for test helpers, and `scripts/time_rollout.py`.

## Open questions

1. Every parameter source is still "to verify"; which references should we use (ASHRAE
   Fundamentals, EN 50194-1, building RC identification papers)?
2. Should the plant have structural mismatch (for example 2R2C zones, or a compressor
   minimum run time) in addition to parameter mismatch?
3. The twin assumes an observed open freezer door stays open for the whole horizon, which
   causes the upward spikes in the cold-room prediction. Keep that conservative assumption?
4. Power and water-flow residuals are bimodal; Phase 6 may need per-signal-type or
   event-aware conformal scores instead of one pooled margin.
5. Smart App Control: keep it on (and keep the date pin), or turn it off so newer packages
   can be used? This is the owner's decision.
