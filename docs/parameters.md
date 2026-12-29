# Nominal simulation parameters

The machine-readable table is `configs/parameters/nominal.yaml`; this page must match it.
Site files (`configs/sites/*.yaml`) override some values per device; those overrides are
listed at the end. The twin uses the nominal (overridden) values. The plant scales every
parameter marked **M** by `1 + U(-m, m)` (`m = mismatch_pct / 100`) and adds the plant-only
(**P**) disturbances and noise; with `structural: true` it also changes the model form
(**S**, see the last table).

Source column:

* "candidate: SOURCE" names a source that should support the value or the model form. The
  exact table or page has not been checked yet and no page number is given on purpose.
* "to verify" means the value is an engineering estimate that still needs a citable source
  before the paper is submitted.
* "scenario choice" / "design choice" are modelling decisions, not physical facts.

No source below is invented.

## Thermal zone (room) and HVAC

| parameter | value | unit | source |
|---|---|---|---|
| zone capacitance C (M) | 5.0e6 | J/K | candidate: BOPTEST test-case documentation (Blum et al. 2021, J. Building Performance Simulation) for RC zone values; model form from Bacher and Madsen (2011), Energy and Buildings 43(7) |
| zone envelope resistance R (M) | 0.01 (UA = 100 W/K) | K/W | candidate: BOPTEST test-case documentation (Blum et al. 2021) |
| base internal gain (M) | 150 | W | to verify |
| sensible heat per person (M) | 75 | W | candidate: ASHRAE Handbook - Fundamentals (occupant heat gains, seated adult) |
| initial zone temperature | 20 | degC | scenario choice |
| solar gain peak (P) | 600 | W | to verify |
| occupant heat bursts (P) | 2 per day, 800 W mean, 30 min mean | 1/day, W, min | to verify |
| HVAC heat / cool capacity (M) | 3500 / 3500 | W (thermal) | candidate: BOPTEST test-case documentation (Blum et al. 2021) for heat-pump values |
| HVAC COP heat / cool (M) | 3.0 / 3.0 | - | candidate: BOPTEST test-case documentation (Blum et al. 2021) |
| HVAC hysteresis band | 1.0 | K | to verify |
| initial setpoint / mode | 21 / heat | degC / - | scenario choice |

## Cold room (walk-in freezer)

| parameter | value | unit | source |
|---|---|---|---|
| capacitance (M) | 2.0e6 | J/K | to verify |
| envelope resistance (M) | 0.0333 (UA = 30 W/K) | K/W | to verify |
| door-open extra conductance (M) | 60 | W/K | to verify |
| refrigeration capacity (M) | 2000 | W (thermal) | to verify |
| COP (M) | 1.8 | - | to verify |
| hysteresis band | 2.0 | K | to verify |
| ambient temperature | 20 | degC | scenario choice |
| setpoint | -18 | degC | candidate: Directive 89/108/EEC (frozen food at -18 degC or colder) |
| random door openings (P) | 0.5 per hour, 2 min mean | 1/h, min | to verify |
| door contact openings while unlocked (P) | 0.3 per hour, 1 min mean | 1/h, min | to verify |
| condenser outdoors (S derate) | 0 (no) | flag | scenario choice |

## Gas zone, fan, detector

| parameter | value | unit | source |
|---|---|---|---|
| zone volume (M) | 30 | m3 | scenario choice (12 m2 kitchen, 2.5 m ceiling) |
| infiltration (M) | 250 | L/min | candidate: ASHRAE Handbook - Fundamentals (infiltration; 0.5 air changes per hour of 30 m3) |
| exhaust fan flow (M) | 3333 | L/min | to verify (200 m3/h kitchen extractor) |
| fan power (M) | 40 | W | to verify |
| detector alarm threshold | 5000 | ppm | candidate: EN 50194-1 (methane alarm at 10 % LEL or less) |
| methane lower explosive limit (reference only) | 50000 | ppm | to verify (5 % by volume) |
| background leaks (P) | 0.2 per day, 0.3 L/min mean, 60 min mean | 1/day, L/min, min | to verify |

## Twin assumptions (`twin:` in a site file)

| parameter | value | unit | source |
|---|---|---|---|
| door assumption | close (ablation: persist) | - | design choice |
| door closes after | 2 | min | design choice |

## Water, plugs, site

| parameter | value | unit | source |
|---|---|---|---|
| flow per tap use (M) | 6 | L/min | to verify |
| tap uses per person per hour | 1.0 | 1/h | to verify |
| tap use duration | 3 | min | to verify |
| pipe-burst flow (M) | 20 | L/min | to verify |
| smart plug rated power (M) | 100 (site overrides below) | W | scenario choice |
| site base load (M) | 200 | W | to verify |
| site power budget | 7000 (site overrides below) | W | to verify (~30 A at 230 V, derated) |

## Outdoor climate

`T_out = mean - amp cos(2 pi (h - 3) / 24)` plus AR(1) noise (P).

| season | mean | amplitude | source |
|---|---|---|---|
| winter | 4 | 4 | to verify |
| spring | 12 | 6 | to verify |
| summer | 24 | 6 | to verify |
| autumn | 12 | 5 | to verify |

## Plant-only noise (P)

| parameter | value | unit | source |
|---|---|---|---|
| zone temperature process noise | 0.01 | K per sqrt(min) | to verify |
| plug draw fluctuation | 3 | % (std) | to verify |
| base load fluctuation | 5 | % (std) | to verify |
| zone / cold-room temperature sensor noise | 0.2 / 0.3 | K (std) | to verify (typical +-0.5 K sensor accuracy class) |
| gas sensor noise | 5 + 2 % of reading | ppm (std) | to verify |
| power meter noise | 1 | % (std) | to verify |
| flow meter noise | 0.1 | L/min (std) | to verify |
| occupancy false-negative probability | 0.05 | per reading | to verify |
| outdoor temperature AR(1) std / phi | 0.8 / 0.98 | K / per min | to verify |
| parameter drift (zone R, refrigeration capacity) | 1 | % per day (random walk std) | to verify |

## Structural (model-form) mismatch (S, plant only, `Plant(structural=True)`)

The twin stays a 1R1C model with nominal values in every case.

| parameter | value | unit | source |
|---|---|---|---|
| zone model | 2R2C: air node + wall/furniture node, `R_inner + R_outer = R` | - | candidate: BOPTEST test-case documentation (Blum et al. 2021); model form from Bacher and Madsen (2011) |
| air-node share of C | 0.2 | - | to verify |
| air to wall/furniture conductance | 500 | W/K | to verify |
| Euler sub-steps per minute (2R2C) | 6 | - | design choice (10 s steps; slowest-to-resolve time constant ~33 min) |
| compressor minimum on time and off time (HVAC, refrigeration) | 3 | min | to verify |
| temperature sensor bias, one draw per sensor | N(0, 0.3) | K | to verify |
| refrigeration capacity loss while condenser air > 30 degC | 10 | % | to verify |

## Site overrides (Phase 2)

Per-device `params` in the site files. Everything not listed uses the nominal table.

| site | device(s) | override | source |
|---|---|---|---|
| smart_home | site | power budget 13 kW | to verify (63 A main fuse at 230 V, derated) |
| smart_home | freezer (chest freezer) | C 3.0e5 J/K, UA 1.5 W/K, door UA 3 W/K, capacity 150 W, COP 1.5, door 0.2/h, 1 min | to verify |
| smart_home | kitchen_gas | background leak mean 0.1 L/min | design choice (benign leaks stay below the 1000 ppm fan rule) |
| smart_home | bedroom | solar peak 300 W | to verify |
| smart_home | ev_charger / oven / dryer | 7400 / 3000 / 3000 W | scenario choice (7.4 kW single-phase EV charger) |
| office | site | power budget 30 kW | to verify (~43 A three-phase at 400 V) |
| office | office1..4 | C 1.0e7 J/K, UA 200 W/K, base gain 500 W, solar 1200 W, burst 1000 W | to verify |
| office | office1..4_hvac | 7000 W heat / cool | to verify |
| office | server_room | C 3.0e6 J/K, UA 50 W/K, IT load 4000 W, no solar, no bursts | to verify |
| office | server_crac | cool only, 8000 W, COP 3.5, setpoint 22 degC | candidate: ASHRAE TC 9.9 (data-room 18 to 27 degC) for the setpoint; capacity to verify |
| office | boiler_gas, boiler_fan | 60 m3, infiltration 500 L/min, leak mean 0.15 L/min; fan 6000 L/min, 80 W | to verify |
| office | main_door_contact | 6 openings per hour while unlocked, 1 min | to verify |
| office | lights / kitchenette / ev_charger1, 2 | 3000 / 2000 / 11000 W | scenario choice |
| cold_storage | site | power budget 13 kW | to verify |
| cold_storage | freezer_room | C 2.0e7 J/K, UA 100 W/K, door UA 400 W/K, capacity 8000 W, COP 1.6, ambient 12 (winter) / 25 (summer) degC, condenser outdoors | to verify; setpoint candidate: Directive 89/108/EEC |
| cold_storage | chilled_room | C 1.0e7 J/K, UA 80 W/K, door UA 300 W/K, capacity 5000 W, COP 2.5, setpoint +3 degC, condenser outdoors | to verify; limit candidate: Regulation (EC) 853/2004 |
| cold_storage | machine_gas, machine_fan | 50 m3, infiltration 400 L/min, leak mean 0.1 L/min; fan 5000 L/min, 150 W | to verify |
| cold_storage | refrigerant_detector | alarm 3000 ppm | design choice (a refrigerant-specific limit, e.g. from EN 378-3, is to verify) |
| cold_storage | forklift_charger / defrost_heater | 1500 / 9000 W | scenario choice |
