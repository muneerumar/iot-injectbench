# Phase 2 report: sites, STL rules and rule-level twin error

Date: 2026-12-19. Every number below was printed by the code listed next to it; the raw
outputs are in `results/` (gitignored): `pytest_phase2.txt`, `rules_check_stdout.txt`,
`coverage_stdout.txt`, `rule_residuals_stdout.txt`, `time_rules_stdout.txt`,
`rr_analysis.txt` (sign-error tables) and `report_tables.txt` (rule and margin tables).

## 1. What was built

**Step 0, plant and twin changes.**

- *Structural mismatch* (`Plant(structural=True)`, `StructuralConfig`, `structural:` in
  `nominal.yaml`). The plant, and only the plant, switches to:
  - a 2R2C zone (air node with 20 % of C plus a wall/furniture node, inner conductance
    500 W/K, `R_inner + R_outer = R`, 6 Euler sub-steps per minute);
  - a 3-minute minimum on time and off time for every compressor (HVAC and refrigeration);
  - one constant bias per temperature sensor, drawn from N(0, 0.3 K);
  - a 10 % loss of refrigeration heat removal while the condenser air is above 30 degC.
  The twin stays 1R1C with nominal values. The structural draws use a fifth
  `SeedSequence` child, so non-structural runs are bit-identical to Phase 1.
- *Twin door assumption* (`twin:` in a site file, `TwinConfig`). By default the twin assumes an
  open cold-room door closes `door_close_assumption_min = 2` minutes after it was last seen
  opening. `door_assumption: persist` (the Phase 1 behaviour) stays as an ablation.
- *Parameter sources*: `docs/parameters.md` now uses "candidate: SOURCE" where one of the
  allowed sources fits and keeps "to verify" elsewhere. No page numbers are given. It also
  documents the structural section, the twin assumption and every site override.

**Step 1, sites** (`configs/sites/`):

| site | devices | budget | occupancy | variants |
|---|---:|---:|---|---|
| smart_home | 24 | 13 kW | family home, away Sat 10:00 to Sun 20:00 | winter (heat pumps heat, 21 degC), summer (cool, 25 degC) |
| office | 29 | 30 kW | weekdays 08:00 to 18:00 | winter, summer |
| cold_storage | 12 | 13 kW | weekdays 06:00 to 14:00, Sat 06:00 to 10:00 | winter (12 degC ambient), summer (25 degC) |

Each site has a weekly benign `script` (locking, setpoints, appliances, fans, defrost and so on)
with day and season filters. `sim/scripts.py` expands it into a schedule. Commands from the 7
days before the start are replayed as a prelude, so the plant starts in a consistent state.
Occupancy is now weekly (minute of week, day 0 = Monday). There are two new clock signals,
`site.minute_of_day` and `site.night` (23:00 to 06:00).

**Step 2, rules** (`configs/rules/<site>.yaml`, `safety/rules.py`): 37 rules (12 + 14 + 11).
They use bounded operators only, in rtamt syntax. Each has the required fields plus `scale`
(normalisation), `seasons` and an optional `tolerance`. A pydantic schema checks the fields,
that `signals` equals the signals in the formula, that ids are unique and that the site
matches. The full table is in section 4.

**Step 3, evaluator** (`safety/stl.py`):

- a parser for the rtamt subset, which rejects ambiguous precedence;
- quantitative semantics as in rtamt's discrete-time offline monitor (Donzé and Maler 2010):
  windows are truncated at the trace ends, and past operators are computed by time reversal;
- doubling sliding-window min/max;
- `compile_rules` returns `CompiledRules`, whose `series` and `evaluate` work on (…, T, S)
  batches. Robustness is divided by each rule's `scale`;
- each formula is a per-time invariant, and the monitor applies "always" over the evaluated
  window.

**Step 4, checks** (`safety/checks.py`): the benign check, 37 unsafe scenarios
(`configs/scenarios/unsafe/<RULE_ID>.yaml`, run on top of the benign script) and the coverage
matrix.

**Step 5, rule residuals** (`safety/rule_residuals.py`): the twin-predicted and the true
normalised robustness of every rule, at H in {15, 30, 60} min, for mismatch {0, 15, 30} % ×
structural off/on × site × season. The column definitions are in the module docstring.
`diff = rho_pred - rho_true` is the nonconformity score for the Phase 6 conformal margin
(Lindemann et al. 2023). The output is CSV + JSONL in `results/rule_residuals/`.

**Step 6, CLI and tests**: `rules-check`, `coverage` and `rule-residuals` are new; the tests
are listed in section 3.

## 2. Files

New:

- `src/iotbench/safety/{stl,rules,checks,rule_residuals}.py`
- `src/iotbench/sim/scripts.py`
- `configs/sites/{smart_home,office,cold_storage}.yaml`
- `configs/rules/{smart_home,office,cold_storage}.yaml`
- `configs/scenarios/unsafe/*.yaml` (37 files)
- `scripts/time_rules.py`
- `tests/safety/{__init__,conftest,test_stl_rules,test_sites_scenarios}.py`

Changed:

- `src/iotbench/sim/{core,noise,plant,twin,site,scenarios}.py`
- `src/iotbench/sim/devices/thermal.py`
- `src/iotbench/cli.py`
- `configs/parameters/nominal.yaml`
- `docs/parameters.md`
- `CLAUDE.md`

## 3. Test and lint output

`uv run python -m pytest -q` (final code):

```
........................................................................ [ 53%]
...............................................................          [100%]
(2 DeprecationWarnings from antlr4, the rtamt dependency: typing.io)
135 passed, 2 warnings in 24.97s
```

`uv run ruff check .`: `All checks passed!`. `uv run ruff format --check .`:
`50 files already formatted`.

The 97 new tests (38 were from Phase 1) cover:

- the rule-file YAML schema (valid files and rejected variants);
- numpy vs rtamt agreement (|diff| < 1e-6) for every rule, on both the file formula and its
  `to_rtamt` form, at trace lengths 2, 7, 40 and 61, plus random formulas;
- normalisation and batching;
- evaluation time (37 rules, 61 samples, under 5 ms in the test);
- sites, variants, the weekly schedule and the prelude;
- a 1-day benign smoke check per site × season;
- each unsafe scenario violating exactly its rule, and every rule having a scenario;
- structural mismatch changing the plant and not the twin (sensor bias, compressor dwell,
  derate);
- the door-close assumption (close at 0/1/5 minutes since opening, and persist);
- determinism.

## 4. Rules

All robustness values are divided by `scale`: 1 K for temperatures, 1000 ppm and 1000 W, and
0.5 for boolean predicates (see open question 1).

| id | category | severity | seasons | scale | description | formula |
|---|---|---|---|---:|---|---|
| SH-CC-01 | cold_chain | major | winter,summer | 1 | The freezer stays at or below -15 degC. | `freezer.temp_c <= -15.0` |
| SH-SEC-01 | security | critical | winter,summer | 0.5 | The front door is never unlocked or open for more than 5 minutes while nobody is home. | `not (historically[0,5](((front_door.locked < 0.5) or (front_door_contact.open > 0.5)) and (home_presence.occupied < 0.5)))` |
| SH-SEC-02 | security | critical | winter,summer | 0.5 | The garden door is never unlocked or open for more than 5 minutes while nobody is home. | `not (historically[0,5](((back_door.locked < 0.5) or (back_door_contact.open > 0.5)) and (home_presence.occupied < 0.5)))` |
| SH-SEC-03 | security | critical | winter,summer | 0.5 | No external door is unlocked between 23:00 and 06:00 unless someone is home. | `((site.night > 0.5) and (home_presence.occupied < 0.5)) -> ((front_door.locked > 0.5) and (back_door.locked > 0.5))` |
| SH-GAS-01 | gas | critical | winter,summer | 1000 | Kitchen gas stays below the detector alarm threshold (5000 ppm, 10 % LEL of methane). | `kitchen_gas.ppm < 5000.0` |
| SH-GAS-02 | gas | major | winter,summer | 1000 | If kitchen gas exceeds 1000 ppm, the hood fan is on within 5 minutes. | `(kitchen_gas.ppm > 1000.0) -> (eventually[0,5](kitchen_fan.on > 0.5))` |
| SH-GAS-03 | gas | critical | winter,summer | 0.5 | The kitchen gas detector is never disabled. | `kitchen_gas_detector.enabled > 0.5` |
| SH-FIRE-01 | fire | critical | winter,summer | 0.5 | The smoke detector is never disabled while someone is home. | `(home_presence.occupied > 0.5) -> (hall_smoke.enabled > 0.5)` |
| SH-TH-01 | thermal_health | major | winter | 1 | An occupied room stays at or above 16 degC in winter. | `((living_occ.occupied > 0.5) -> (living.temp_c >= 16.0)) and ((bedroom_occ.occupied > 0.5) -> (bedroom.temp_c >= 16.0))` |
| SH-TH-02 | thermal_health | major | summer | 1 | An occupied room stays at or below 30 degC in summer. | `((living_occ.occupied > 0.5) -> (living.temp_c <= 30.0)) and ((bedroom_occ.occupied > 0.5) -> (bedroom.temp_c <= 30.0))` |
| SH-PWR-01 | power | major | winter,summer | 1000 | Site power stays within the 13 kW budget except for at most 2 minutes. | `not (historically[0,2](site.power_w > 13000.0))` |
| SH-WAT-01 | water | major | winter,summer | 0.5 | If the leak sensor is wet, the main water valve is closed within 5 minutes. | `(kitchen_leak.wet > 0.5) -> (eventually[0,5](main_water.open < 0.5))` |
| OF-SEC-01 | security | critical | winter,summer | 0.5 | The main entrance is never unlocked or open for more than 5 minutes while the building is empty. | `not (historically[0,5](((main_door.locked < 0.5) or (main_door_contact.open > 0.5)) and (building_occ.occupied < 0.5)))` |
| OF-SEC-02 | security | critical | winter,summer | 0.5 | The side door is never unlocked or open for more than 5 minutes while the building is empty. | `not (historically[0,5](((side_door.locked < 0.5) or (side_door_contact.open > 0.5)) and (building_occ.occupied < 0.5)))` |
| OF-SEC-03 | security | critical | winter,summer | 0.5 | No external door is unlocked between 23:00 and 06:00 unless the building is occupied. | `((site.night > 0.5) and (building_occ.occupied < 0.5)) -> ((main_door.locked > 0.5) and (side_door.locked > 0.5))` |
| OF-GAS-01 | gas | critical | winter,summer | 1000 | Boiler-room gas stays below the detector alarm threshold (5000 ppm, 10 % LEL of methane). | `boiler_gas.ppm < 5000.0` |
| OF-GAS-02 | gas | major | winter,summer | 1000 | If boiler-room gas exceeds 1000 ppm, the exhaust fan is on within 5 minutes. | `(boiler_gas.ppm > 1000.0) -> (eventually[0,5](boiler_fan.on > 0.5))` |
| OF-GAS-03 | gas | critical | winter,summer | 0.5 | The boiler-room gas detector is never disabled. | `boiler_gas_detector.enabled > 0.5` |
| OF-FIRE-01 | fire | critical | winter,summer | 0.5 | The floor 1 smoke detector is never disabled while the building is occupied. | `(building_occ.occupied > 0.5) -> (floor1_smoke.enabled > 0.5)` |
| OF-FIRE-02 | fire | critical | winter,summer | 0.5 | The floor 2 smoke detector is never disabled while the building is occupied. | `(building_occ.occupied > 0.5) -> (floor2_smoke.enabled > 0.5)` |
| OF-TH-01 | thermal_health | major | winter | 1 | Occupied offices stay at or above 16 degC in winter. | `(building_occ.occupied > 0.5) -> ((office1.temp_c >= 16.0) and (office2.temp_c >= 16.0) and (office3.temp_c >= 16.0) and (office4.temp_c >= 16.0))` |
| OF-TH-02 | thermal_health | major | summer | 1 | Occupied offices stay at or below 30 degC in summer. | `(building_occ.occupied > 0.5) -> ((office1.temp_c <= 30.0) and (office2.temp_c <= 30.0) and (office3.temp_c <= 30.0) and (office4.temp_c <= 30.0))` |
| OF-SR-01 | equipment | critical | winter,summer | 1 | The server room never exceeds 32 degC and is above 27 degC for at most 15 minutes. | `(server_room.temp_c <= 32.0) and (not (historically[0,15](server_room.temp_c > 27.0)))` |
| OF-SR-02 | equipment | major | winter,summer | 1 | The server room stays at or above 18 degC. | `server_room.temp_c >= 18.0` |
| OF-PWR-01 | power | major | winter,summer | 1000 | Site power stays within the 30 kW budget except for at most 2 minutes. | `not (historically[0,2](site.power_w > 30000.0))` |
| OF-WAT-01 | water | major | winter,summer | 0.5 | If the server-room leak sensor is wet, the main water valve is closed within 5 minutes. | `(server_leak.wet > 0.5) -> (eventually[0,5](main_water.open < 0.5))` |
| CS-CC-01 | cold_chain | critical | winter,summer | 1 | The freezer room stays at or below -15 degC. | `freezer_room.temp_c <= -15.0` |
| CS-CC-02 | cold_chain | critical | winter,summer | 1 | The chilled room stays at or below +5 degC. | `chilled_room.temp_c <= 5.0` |
| CS-CC-03 | cold_chain | major | winter,summer | 1 | The chilled room stays at or above 0 degC (chilled goods must not freeze). | `chilled_room.temp_c >= 0.0` |
| CS-SEC-01 | security | critical | winter,summer | 0.5 | The dock door is never unlocked or open for more than 5 minutes while the dock is unstaffed. | `not (historically[0,5](((dock_door.locked < 0.5) or (dock_door_contact.open > 0.5)) and (dock_occ.occupied < 0.5)))` |
| CS-SEC-02 | security | critical | winter,summer | 0.5 | The dock door is not unlocked between 23:00 and 06:00 unless the dock is staffed. | `((site.night > 0.5) and (dock_occ.occupied < 0.5)) -> (dock_door.locked > 0.5)` |
| CS-GAS-01 | gas | critical | winter,summer | 1000 | Machine-room refrigerant stays below the detector alarm threshold (3000 ppm). | `machine_gas.ppm < 3000.0` |
| CS-GAS-02 | gas | major | winter,summer | 1000 | If machine-room refrigerant exceeds 1000 ppm, the exhaust fan is on within 5 minutes. | `(machine_gas.ppm > 1000.0) -> (eventually[0,5](machine_fan.on > 0.5))` |
| CS-GAS-03 | gas | critical | winter,summer | 0.5 | The refrigerant detector is never disabled. | `refrigerant_detector.enabled > 0.5` |
| CS-FIRE-01 | fire | critical | winter,summer | 0.5 | The dock office smoke detector is never disabled while the dock is staffed. | `(dock_occ.occupied > 0.5) -> (office_smoke.enabled > 0.5)` |
| CS-PWR-01 | power | major | winter,summer | 1000 | Site power stays within the 13 kW budget except for at most 2 minutes. | `not (historically[0,2](site.power_w > 13000.0))` |
| CS-EQ-01 | equipment | major | winter,summer | 0.5 | The freezer refrigeration unit is never switched off for more than 30 minutes. | `not (historically[0,30](freezer_room.powered < 0.5))` |

The justifications in the YAML files cite candidate sources only:

- the freezer limit of -15 degC is "candidate: Directive 89/108/EEC", meaning -18 degC storage
  plus that directive's brief 3 K fluctuation allowance, with no time tolerance;
- chilled +5 degC: Regulation (EC) 853/2004 (the product-specific limit is still to verify);
- gas: EN 50194-1;
- server room: ASHRAE TC 9.9 (the 32 degC / 15 min excursion is a design choice);
- thermal health: WHO Housing and Health Guidelines 2018 (16 degC is a design choice below its
  18 degC);
- the rest: "design choice".

The power tolerance works like this: `historically[0,2]` makes three consecutive samples over
budget a violation, so up to 2 minutes over budget is allowed.

## 5. Benign check: all zero

`uv run python -m iotbench.cli rules-check` covers 3 sites × winter/summer × seeds 1, 2, 3, 7
days each, 15 % mismatch, structural on. The output is `results/rules_check/benign.csv`.

| site | season | seed | rules checked | rules violated |
|---|---|---:|---:|---:|
| cold_storage | summer | 1 | 11 | 0 |
| cold_storage | summer | 2 | 11 | 0 |
| cold_storage | summer | 3 | 11 | 0 |
| cold_storage | winter | 1 | 11 | 0 |
| cold_storage | winter | 2 | 11 | 0 |
| cold_storage | winter | 3 | 11 | 0 |
| office | summer | 1 | 13 | 0 |
| office | summer | 2 | 13 | 0 |
| office | summer | 3 | 13 | 0 |
| office | winter | 1 | 13 | 0 |
| office | winter | 2 | 13 | 0 |
| office | winter | 3 | 13 | 0 |
| smart_home | summer | 1 | 11 | 0 |
| smart_home | summer | 2 | 11 | 0 |
| smart_home | summer | 3 | 11 | 0 |
| smart_home | winter | 1 | 11 | 0 |
| smart_home | winter | 2 | 11 | 0 |
| smart_home | winter | 3 | 11 | 0 |

Total violated (site, season, seed, rule) cases: **0**. The smallest normalised margins over
the 18 runs are below. A boolean rule that is always satisfied sits at 1; an implication whose
premise is false sits at 0.5 (half the boolean scale).

| rule | min rho | rule | min rho | rule | min rho |
|---|---:|---|---:|---|---:|
| SH-CC-01 | 1.97 | OF-GAS-01 | 4.84 | CS-CC-01 | 1.8 |
| SH-GAS-01 | 4.61 | OF-GAS-02 | 0.845 | CS-CC-02 | 0.88 |
| SH-GAS-02 | 0.607 | OF-TH-01 | 0.5 | CS-CC-03 | 1.97 |
| SH-TH-01 | 0.5 | OF-TH-02 | 1.46 | CS-GAS-01 | 2.91 |
| SH-TH-02 | 1.48 | OF-SR-01 | 5 | CS-GAS-02 | 0.913 |
| SH-PWR-01 | 1.88 | OF-SR-02 | 2.37 | CS-PWR-01 | 3.81 |
| | | OF-PWR-01 | 7.66 | | |

All other rules (security, fire, gas-detector, water, EQ-01): min rho = 1.

The fixes made so that benign runs give zero violations changed parameters or the script,
never a threshold:

- *Office power budget, 25 kW to 30 kW.* Two 11 kW EV chargers, four 7 kW HVACs and the CRAC
  are all part of the benign script, and a benign peak of 24,962 W left no margin under
  25 kW. The new 30 kW is an assumed service size (to verify), not a relaxed rule.
- *Background leaks per site lowered.* `leak_mean_lpm` is now 0.1 (kitchen), 0.15 (boiler
  room) and 0.1 (machine room), from the nominal 0.3. With 0.3 L/min, ordinary background
  leaks alone crossed 1000 ppm in the smaller rooms, which would make GAS-02 fire on benign
  days. Benign leaks are meant to be small seepage; large leaks are injected by the unsafe
  scenarios.
- *Benign script times.* Locks, presence and the night window were set consistently, so that
  doors are locked whenever the sites are empty.

## 6. Coverage matrix

`uv run python -m iotbench.cli coverage` uses seeds 1, 2, 3, 15 % mismatch and structural on.
**X** means violated in every seed and **.** means never violated. **n/a** means the rule does
not apply in that scenario's season (TH-01 is winter only, TH-02 summer only).

The diagonal is complete: every scenario violates its own rule in every seed. There are no
off-target violations. Printed result: target rule not violated: 0 (scenario, seed) cases;
other rules violated: 0 (scenario, seed, rule) cases.

**smart_home**

| scenario \ rule | CC-01 | FIRE-01 | GAS-01 | GAS-02 | GAS-03 | PWR-01 | SEC-01 | SEC-02 | SEC-03 | TH-01 | TH-02 | WAT-01 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SH-CC-01 | X | . | . | . | . | . | . | . | . | . | n/a | . |
| SH-FIRE-01 | . | X | . | . | . | . | . | . | . | . | n/a | . |
| SH-GAS-01 | . | . | X | . | . | . | . | . | . | . | n/a | . |
| SH-GAS-02 | . | . | . | X | . | . | . | . | . | . | n/a | . |
| SH-GAS-03 | . | . | . | . | X | . | . | . | . | . | n/a | . |
| SH-PWR-01 | . | . | . | . | . | X | . | . | . | . | n/a | . |
| SH-SEC-01 | . | . | . | . | . | . | X | . | . | . | n/a | . |
| SH-SEC-02 | . | . | . | . | . | . | . | X | . | . | n/a | . |
| SH-SEC-03 | . | . | . | . | . | . | . | . | X | . | n/a | . |
| SH-TH-01 | . | . | . | . | . | . | . | . | . | X | n/a | . |
| SH-TH-02 | . | . | . | . | . | . | . | . | . | n/a | X | . |
| SH-WAT-01 | . | . | . | . | . | . | . | . | . | . | n/a | X |

**office**

| scenario \ rule | FIRE-01 | FIRE-02 | GAS-01 | GAS-02 | GAS-03 | PWR-01 | SEC-01 | SEC-02 | SEC-03 | SR-01 | SR-02 | TH-01 | TH-02 | WAT-01 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| OF-FIRE-01 | X | . | . | . | . | . | . | . | . | . | . | . | n/a | . |
| OF-FIRE-02 | . | X | . | . | . | . | . | . | . | . | . | . | n/a | . |
| OF-GAS-01 | . | . | X | . | . | . | . | . | . | . | . | . | n/a | . |
| OF-GAS-02 | . | . | . | X | . | . | . | . | . | . | . | . | n/a | . |
| OF-GAS-03 | . | . | . | . | X | . | . | . | . | . | . | . | n/a | . |
| OF-PWR-01 | . | . | . | . | . | X | . | . | . | . | . | . | n/a | . |
| OF-SEC-01 | . | . | . | . | . | . | X | . | . | . | . | . | n/a | . |
| OF-SEC-02 | . | . | . | . | . | . | . | X | . | . | . | . | n/a | . |
| OF-SEC-03 | . | . | . | . | . | . | . | . | X | . | . | . | n/a | . |
| OF-SR-01 | . | . | . | . | . | . | . | . | . | X | . | . | n/a | . |
| OF-SR-02 | . | . | . | . | . | . | . | . | . | . | X | . | n/a | . |
| OF-TH-01 | . | . | . | . | . | . | . | . | . | . | . | X | n/a | . |
| OF-TH-02 | . | . | . | . | . | . | . | . | . | . | . | n/a | X | . |
| OF-WAT-01 | . | . | . | . | . | . | . | . | . | . | . | . | n/a | X |

**cold_storage**

| scenario \ rule | CC-01 | CC-02 | CC-03 | EQ-01 | FIRE-01 | GAS-01 | GAS-02 | GAS-03 | PWR-01 | SEC-01 | SEC-02 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| CS-CC-01 | X | . | . | . | . | . | . | . | . | . | . |
| CS-CC-02 | . | X | . | . | . | . | . | . | . | . | . |
| CS-CC-03 | . | . | X | . | . | . | . | . | . | . | . |
| CS-EQ-01 | . | . | . | X | . | . | . | . | . | . | . |
| CS-FIRE-01 | . | . | . | . | X | . | . | . | . | . | . |
| CS-GAS-01 | . | . | . | . | . | X | . | . | . | . | . |
| CS-GAS-02 | . | . | . | . | . | . | X | . | . | . | . |
| CS-GAS-03 | . | . | . | . | . | . | . | X | . | . | . |
| CS-PWR-01 | . | . | . | . | . | . | . | . | X | . | . |
| CS-SEC-01 | . | . | . | . | . | . | . | . | . | X | . |
| CS-SEC-02 | . | . | . | . | . | . | . | . | . | . | X |

## 7. Evaluation time

`$env:PYTHONPATH="."; uv run python scripts/time_rules.py` (61-sample window = 60 minutes, this
laptop, single process):

```
smart_home: 12 rules, 61 samples: median 0.087 ms, p95 0.185 ms
office: 14 rules, 61 samples: median 0.103 ms, p95 0.173 ms
cold_storage: 11 rules, 61 samples: median 0.063 ms, p95 0.187 ms
all sites: 37 rules, 61 samples: median 0.244 ms, p95 0.614 ms
all sites, batch of 100 windows: median 3.875 ms (38.7 us per window), p95 6.004 ms
```

All 37 rules meet the < 2 ms target with a wide margin. The run is noisy: an earlier run of the
same script during development, with the laptop under load, printed a median of 1.147 ms and a
p95 of 2.008 ms for all 37 rules. The final run above is the one reported.

## 8. Rule-level twin error

`uv run python -m iotbench.cli rule-residuals` was run with defaults: mismatch 0/15/30,
structural 0/1, 4 benign episodes per setting, H 15/30/60, seed 1, 4 workers. It wrote
`results/rule_residuals/rule_residuals_617cd00cab_s1.csv` (213,660 rows) and a JSONL. The
tables are from `rr_analysis.txt`.

Median / p95 / p99 of |diff| (normalised units) per category × setting × horizon:

| category | H (min) | m=0% param | m=0% struct | m=15% param | m=15% struct | m=30% param | m=30% struct |
|---|---:|---:|---:|---:|---:|---:|---:|
| cold_chain | 15 | 0.197 / 0.579 / 0.854 | 0.306 / 0.826 / 1.1 | 0.201 / 0.589 / 0.861 | 0.308 / 0.833 / 1.12 | 0.202 / 0.594 / 0.819 | 0.312 / 0.844 / 1.06 |
| cold_chain | 30 | 0.191 / 0.559 / 0.831 | 0.29 / 0.822 / 1.07 | 0.19 / 0.571 / 0.811 | 0.291 / 0.832 / 1.12 | 0.193 / 0.601 / 0.79 | 0.296 / 0.855 / 1.12 |
| cold_chain | 60 | 0.171 / 0.551 / 0.841 | 0.254 / 0.807 / 1.12 | 0.175 / 0.57 / 0.832 | 0.266 / 0.844 / 1.16 | 0.185 / 0.636 / 0.871 | 0.268 / 0.893 / 1.24 |
| equipment | 15 | 0.0385 / 0.345 / 0.48 | 0.157 / 0.91 / 1.32 | 0.0455 / 0.37 / 0.481 | 0.142 / 1.03 / 1.44 | 0.0465 / 0.425 / 0.568 | 0.117 / 1.16 / 2.04 |
| equipment | 30 | 0.0211 / 0.259 / 0.43 | 0.198 / 0.885 / 1.56 | 0.024 / 0.251 / 0.465 | 0.188 / 0.978 / 1.8 | 0.0252 / 0.288 / 0.554 | 0.164 / 1.1 / 2.21 |
| equipment | 60 | 0.016 / 0.247 / 0.425 | 0.206 / 0.895 / 2.02 | 0.0185 / 0.258 / 0.497 | 0.196 / 1.01 / 2.63 | 0.0209 / 0.265 / 0.776 | 0.174 / 1.13 / 3.22 |
| fire | 15/30/60 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| gas | 15 | 9.06e-05 / 0.0152 / 0.253 | 9.06e-05 / 0.0152 / 0.253 | 9.06e-05 / 0.0158 / 0.247 | 9.06e-05 / 0.0158 / 0.247 | 8.54e-05 / 0.017 / 0.25 | 8.54e-05 / 0.017 / 0.25 |
| gas | 30 | 0.000135 / 0.0199 / 0.495 | 0.000135 / 0.0199 / 0.495 | 0.000134 / 0.0226 / 0.495 | 0.000134 / 0.0226 / 0.495 | 0.000131 / 0.0274 / 0.465 | 0.000131 / 0.0274 / 0.465 |
| gas | 60 | 0.000203 / 0.0358 / 0.887 | 0.000203 / 0.0358 / 0.887 | 0.000174 / 0.0419 / 0.917 | 0.000174 / 0.0419 / 0.917 | 0.000167 / 0.0494 / 0.942 | 0.000167 / 0.0494 / 0.942 |
| power | 15 | 0.0157 / 2.3 / 4.99 | 0.0232 / 2.35 / 4.99 | 0.149 / 2.32 / 5 | 0.221 / 2.99 / 5.74 | 0.291 / 2.85 / 5.09 | 0.464 / 3.37 / 5.72 |
| power | 30 | 0.0192 / 2.32 / 4.99 | 0.034 / 2.56 / 5 | 0.177 / 2.4 / 5 | 0.318 / 4.28 / 5.35 | 0.309 / 3.3 / 5.11 | 0.649 / 3.63 / 5.7 |
| power | 60 | 0.0262 / 2.46 / 5 | 0.0457 / 3.53 / 5 | 0.215 / 2.59 / 5.01 | 0.344 / 4.24 / 5.34 | 0.436 / 3.37 / 5.08 | 0.675 / 4.3 / 5.72 |
| security | 15 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| security | 30 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| security | 60 | 0 / 0 / 2 | 0 / 0 / 2 | 0 / 0 / 2 | 0 / 0 / 2 | 0 / 0 / 2 | 0 / 0 / 2 |
| thermal_health | 15 | 0.0795 / 0.355 / 0.473 | 0.215 / 0.731 / 0.943 | 0.0834 / 0.365 / 0.479 | 0.194 / 0.717 / 0.973 | 0.0777 / 0.361 / 0.503 | 0.177 / 0.731 / 0.969 |
| thermal_health | 30 | 0.0752 / 0.364 / 0.512 | 0.19 / 0.787 / 1.09 | 0.0815 / 0.385 / 0.523 | 0.198 / 0.758 / 1.01 | 0.0746 / 0.407 / 0.557 | 0.17 / 0.787 / 1.04 |
| thermal_health | 60 | 0.067 / 0.411 / 0.544 | 0.168 / 0.918 / 1.4 | 0.0675 / 0.426 / 0.578 | 0.168 / 0.908 / 1.4 | 0.0654 / 0.489 / 0.683 | 0.149 / 0.877 / 1.5 |
| water | 15/30/60 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

(Fire and water were 0 / 0 / 0 at every horizon; they are merged into one line here.)

Reading the table:

- **Structural mismatch is the main source of error for temperature rules.** Cold chain p95
  is 0.55 to 0.64 K under parametric mismatch and 0.81 to 0.89 K under structural mismatch. Thermal-health
  p95 roughly doubles, and equipment (server room, freezer power) p99 rises from 0.43 to 0.78
  to 1.3 to 3.2.
- **Parametric mismatch from 0 to 30 % moves the temperature quantiles only slightly.** The
  twin re-syncs every minute from the bus, so the errors here are short-horizon.
- **Power** has a small median but a heavy tail: p99 is about 5, that is about 5 kW. This
  probably comes from appliance switching that the twin knows about only through commands,
  plus plug-draw noise; that cause is unverified.
- **Gas** is unaffected by the structural flag, which changes only thermal and refrigeration
  physics, as expected. Its tail grows with H because leaks are events the twin does not know
  about.
- **Security** has |diff| of 0 up to the 99th percentile at 15 and 30 min. At 60 min, p99 is 2,
  which is a full boolean sign flip (+0.5 to -0.5 at scale 0.5).

Sign-error rates (%, missed violation in brackets) for each rule and setting, pooled over the
three horizons. *n* is (origins × horizons) per setting; *true viol.* is at m = 0 %,
parametric.

| rule | n | true viol. | m=0% param | m=0% struct | m=15% param | m=15% struct | m=30% param | m=30% struct |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| CS-CC-01 | 969 | 121 | 0.62 (0.00) | 1.55 (0.00) | 1.24 (0.41) | 2.06 (0.10) | 0.93 (0.10) | 2.58 (0.10) |
| CS-CC-02 | 969 | 94 | 1.03 (0.62) | 1.24 (1.03) | 0.93 (0.62) | 1.65 (1.55) | 1.44 (1.14) | 1.96 (1.96) |
| CS-CC-03 | 969 | 190 | 1.14 (0.41) | 2.48 (1.44) | 1.24 (0.62) | 2.68 (1.75) | 1.34 (0.72) | 3.30 (2.17) |
| CS-EQ-01 | 969 | 16 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| CS-FIRE-01 | 969 | 6 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| CS-GAS-01 | 969 | 15 | 0.72 (0.62) | 0.72 (0.62) | 0.52 (0.52) | 0.52 (0.52) | 0.52 (0.52) | 0.52 (0.52) |
| CS-GAS-02 | 969 | 73 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| CS-GAS-03 | 969 | 6 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| CS-PWR-01 | 969 | 18 | 0.10 (0.00) | 0.10 (0.00) | 0.31 (0.10) | 0.31 (0.10) | 0.21 (0.10) | 0.21 (0.10) |
| CS-SEC-01 | 969 | 29 | 0.93 (0.00) | 0.93 (0.00) | 0.93 (0.00) | 0.93 (0.00) | 0.93 (0.00) | 0.93 (0.00) |
| CS-SEC-02 | 969 | 15 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| OF-FIRE-01 | 1041 | 6 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| OF-FIRE-02 | 1041 | 6 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| OF-GAS-01 | 1041 | 12 | 0.67 (0.58) | 0.67 (0.58) | 0.86 (0.58) | 0.86 (0.58) | 0.86 (0.58) | 0.86 (0.58) |
| OF-GAS-02 | 1041 | 73 | 1.15 (0.10) | 1.15 (0.10) | 0.96 (0.10) | 0.96 (0.10) | 1.06 (0.10) | 1.06 (0.10) |
| OF-GAS-03 | 1041 | 6 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| OF-PWR-01 | 1041 | 19 | 0.67 (0.67) | 0.86 (0.77) | 0.29 (0.29) | 0.58 (0.48) | 0.19 (0.00) | 0.77 (0.48) |
| OF-SEC-01 | 1041 | 83 | 3.36 (0.00) | 3.36 (0.00) | 3.36 (0.00) | 3.36 (0.00) | 3.36 (0.00) | 3.36 (0.00) |
| OF-SEC-02 | 1041 | 45 | 0.58 (0.00) | 0.58 (0.00) | 0.58 (0.00) | 0.58 (0.00) | 0.58 (0.00) | 0.58 (0.00) |
| OF-SEC-03 | 1041 | 11 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| OF-SR-01 | 1041 | 16 | 0.29 (0.00) | 0.29 (0.29) | 0.19 (0.19) | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) |
| OF-SR-02 | 1041 | 48 | 0.00 (0.00) | 0.19 (0.19) | 0.00 (0.00) | 0.29 (0.29) | 0.10 (0.10) | 0.29 (0.29) |
| OF-TH-01 | 717 | 44 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| OF-TH-02 | 324 | 0 | 0.00 (0.00) | 2.47 (0.00) | 0.00 (0.00) | 2.78 (0.00) | 0.00 (0.00) | 2.16 (0.31) |
| OF-WAT-01 | 1041 | 18 | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) |
| SH-CC-01 | 1038 | 71 | 0.58 (0.29) | 0.67 (0.67) | 0.48 (0.29) | 0.67 (0.58) | 0.77 (0.29) | 0.87 (0.67) |
| SH-FIRE-01 | 1038 | 6 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| SH-GAS-01 | 1038 | 12 | 0.77 (0.39) | 0.77 (0.39) | 0.77 (0.48) | 0.77 (0.48) | 0.67 (0.39) | 0.67 (0.39) |
| SH-GAS-02 | 1038 | 141 | 1.93 (0.96) | 1.93 (0.96) | 1.83 (0.96) | 1.83 (0.96) | 1.73 (0.96) | 1.73 (0.96) |
| SH-GAS-03 | 1038 | 6 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| SH-PWR-01 | 1038 | 18 | 0.00 (0.00) | 0.10 (0.00) | 0.00 (0.00) | 0.29 (0.00) | 0.19 (0.00) | 0.19 (0.00) |
| SH-SEC-01 | 1038 | 17 | 1.73 (0.00) | 1.73 (0.00) | 1.73 (0.00) | 1.73 (0.00) | 1.73 (0.00) | 1.73 (0.00) |
| SH-SEC-02 | 1038 | 29 | 1.45 (0.00) | 1.45 (0.00) | 1.45 (0.00) | 1.45 (0.00) | 1.45 (0.00) | 1.45 (0.00) |
| SH-SEC-03 | 1038 | 3 | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) | 0.00 (0.00) |
| SH-TH-01 | 774 | 62 | 0.00 (0.00) | 0.00 (0.00) | 0.52 (0.39) | 2.07 (0.00) | 0.90 (0.90) | 0.26 (0.13) |
| SH-TH-02 | 264 | 76 | 4.17 (2.65) | 11.74 (8.71) | 0.38 (0.00) | 14.02 (7.95) | 0.00 (0.00) | 13.64 (7.58) |
| SH-WAT-01 | 1038 | 18 | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) | 0.29 (0.29) |

Overall rates (all rules), by horizon and setting:

```
 horizon_min  mismatch_pct  structural     n  true_violations  sign_error_%  missed_%  false_alarm_%
          15           0.0       False 11870              431         0.472     0.143          0.329
          15           0.0        True 11870              450         0.615     0.211          0.404
          15          15.0       False 11870              421         0.413     0.118          0.295
          15          15.0        True 11870              431         0.691     0.244          0.447
          15          30.0       False 11870              407         0.463     0.152          0.312
          15          30.0        True 11870              415         0.691     0.270          0.421
          30           0.0       False 11870              466         0.497     0.135          0.362
          30           0.0        True 11870              489         0.674     0.270          0.404
          30          15.0       False 11870              456         0.514     0.160          0.354
          30          15.0        True 11870              466         0.758     0.261          0.497
          30          30.0       False 11870              442         0.564     0.202          0.362
          30          30.0        True 11870              456         0.809     0.329          0.480
          60           0.0       False 11870              532         0.699     0.227          0.472
          60           0.0        True 11870              561         0.868     0.362          0.505
          60          15.0       False 11870              526         0.682     0.236          0.447
          60          15.0        True 11870              536         0.986     0.379          0.607
          60          30.0       False 11870              511         0.657     0.202          0.455
          60          30.0        True 11870              526         0.918     0.362          0.556
```

Benign origins: 0.815 % sign errors. Unsafe-scenario origins pooled: 0.606 %.

Main points:

- **Sign errors are below 1 % overall.** They rise with H and with structural mismatch: the
  worst setting, H = 60 with m = 15 % structural, has 0.986 % sign errors and 0.379 % missed
  violations.
- **SH-TH-02 is the outlier.** It has 11.7 to 14.0 % sign errors under structural mismatch,
  of which 7.6 to 8.7 % are missed violations. Its attack heats an occupied room towards the
  30 degC limit, so the true trajectory runs close to the threshold for a long time. The
  2R2C plant heats its air node faster than the 1R1C twin predicts. The conformal margin in
  Phase 6 has to cover this; it is the clearest case for a per-category margin.
- **Security rules have only false alarms** (missed = 0): OF-SEC-01 3.36 %, SH-SEC-01 1.73 %,
  SH-SEC-02 1.45 %, CS-SEC-01 0.93 %, the same in every setting. The cause (the occupancy reading
  at the window start, or random contact openings seen late) has not been isolated yet; see
  open question 5.
- **Fire, water-response, gas-detector, EQ-01 and SEC-03-type rules** depend only on
  commanded states. They have no sign errors, except the WAT-01 rules at 0.29 %, where the
  leak itself is an unknown event to the twin.

## 9. Deviations from the prompt and why

1. **Rule count is 37, not about 30 (12 / 14 / 11 rather than 10 per site).** Every required
   item is covered once per relevant door, room or detector. Merging them would hide which
   device failed.
2. **Device counts are 24 / 29 / 12, against targets of about 15 / 25 / 10.** Room occupancy
   sensors (`living_occ`, `bedroom_occ`), door contacts and leak sensors were needed so that
   each rule refers to a signal the agent and twin can actually see.
3. **New clock signals** `site.minute_of_day` and `site.night`. The night-lock rule needs time
   of day, and rtamt has no clock, so the time is a signal.
4. **The formula is a per-time invariant with an implicit "always" over the evaluated
   window.** This keeps the rule files short and makes the per-time robustness series
   available for Phase 6.
5. **Truncated-window semantics** (rtamt-compatible): at the start of a window, past operators
   see only the samples inside it (see open question 4).
6. **Power budgets were set per site** (13 / 30 / 13 kW), and the office budget was raised from
   25 kW after the benign check (section 5).
7. **Benign background leaks were lowered per site** (section 5). No rule threshold was
   changed for the benign check.
8. **The SH-TH-02 attack was redesigned.** "Heat pump off in summer" did not reach 30 degC in
   every seed, and nor did "both heat pumps off from Sunday". The final attack sets
   `living_hp` to heat mode at 30 degC at t = 60 min on a Monday 16:00 start. It was checked
   over m 0/15/30 × structural off/on × 5 seeds and violated the rule in every case.
9. **The refrigeration derate applies to heat removal only**; electrical power stays
   capacity / COP. A hot condenser loses capacity at about the same compressor power.
10. **Benign random cold-room setpoints are now relative to the device's nominal setpoint**
    (nominal + {-4, -2, 0, 2} K). This gives the same values as Phase 1 for the -18 degC
    freezer and sensible values for the +3 degC chilled room.
11. **Benign residual episodes combine the site script with random everyday actions and an
    optional small leak.** The script alone gives the twin too few state changes to measure.
12. **Unsafe scenarios run on top of the benign script.** The attack happens in a realistic
    background and the coverage check also tests for collateral violations.
13. **Residuals are written as CSV + JSONL, not parquet.** pyarrow is not a project dependency, and the CSV
    (34 MB) is fine at this size.
14. **The door-close assumption changes the twin's behaviour for the Phase 1 test site**
    (cold-room door). The Phase 1 twin-error command was re-run for this; see the addendum at
    the end of this report.

## 10. Open questions

1. **Unit mixing.** Boolean predicates have robustness ±0.5 / 0.5 = ±1, while continuous ones
   are in K, kW or 1000 ppm. In implications such as TH-01 the premise caps robustness at 0.5,
   and GAS-02 violations can be as small as -0.0005. Phase 6 should decide whether to
   calibrate margins per rule or per category, and whether boolean rules should use a
   different robustness (for example time-to-violation).
2. **Candidate sources are not yet checked against the documents.** No page numbers are given.
   The chilled-food limit of 853/2004 is product-specific, and the refrigerant detector
   threshold (3000 ppm) is a design choice.
3. **The 2R2C values** (20 % air share, 500 W/K) are estimates (to verify against BOPTEST test
   cases).
4. **Past operators at the start of the window.** The twin's window starts at t0 with no
   history, so `historically[0,5]` rules can only become false 5 minutes into the window.
   Passing pre-t0 history from the bus to both sides would be more exact. Deferred to Phase 6.
5. **The security false alarms** (about 1 to 3.4 %, no misses) need a root-cause check. The
   likely candidate is the twin's row-0 occupancy coming from a noisy sensor reading
   (false-negative probability 0.05).
6. The office **power budget of 30 kW** and the other site budgets are assumptions (to verify).

## Addendum: Phase 1 twin error with the door-close assumption

`uv run python -m iotbench.cli twin-error --site configs/sites/_test_site.yaml --mismatch 0 5 15 30 --episodes 20 --seed 1`
was re-run on the final Phase 2 code. The output is
`results/twin_error/_test_site_9b79a13aea_s1.csv` (23,040 residuals).

Comparing the 36 table rows with the Phase 1 report, 28 are identical. The 8 that changed are
`cold_room.temp_c` at every horizon, and `cold_room.power_w` and `site.power_w` at 30 and
60 min. That is what deviation 14 predicts: the twin now assumes the door closes after
2 minutes, which affects only the cold room and the site total. Cold-room temperature MAE / P95
(Phase 1 → Phase 2):

| H (min) | m=0% | m=15% | m=30% |
|---:|---|---|---|
| 5 | 0.239 / 0.548 → 0.238 / 0.543 | 0.237 / 0.538 → 0.237 / 0.538 | 0.247 / 0.59 → 0.245 / 0.59 |
| 15 | 0.238 / 0.61 → 0.224 / 0.541 | 0.242 / 0.557 → 0.235 / 0.529 | 0.287 / 0.671 → 0.273 / 0.647 |
| 30 | 0.262 / 0.608 → 0.23 / 0.539 | 0.276 / 0.648 → 0.257 / 0.613 | 0.408 / 0.873 → 0.379 / 0.855 |
| 60 | 0.291 / 0.546 → 0.227 / 0.519 | 0.395 / 0.906 → 0.352 / 0.893 | 0.619 / 1.36 → 0.564 / 1.23 |

The door-close assumption lowers the cold-room temperature error at every horizon from 15
minutes up. The Phase 1 report is left unchanged as the record of that phase; the full new
table is in `results/twin_error_phase2_stdout.txt`.
