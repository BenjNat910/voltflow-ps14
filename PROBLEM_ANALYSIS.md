# PS14 — EV Charging Station Management: Problem Analysis & System Specification

## 1. Domain & Problem Summary
Public EV charging hubs face constrained charger slots (two 50 kW DC fast chargers and two 22 kW AC chargers) and a shared utility transformer cap (100 kW nominal, dropping to 65 kW during brownout stress). Without intelligent scheduling, fast chargers get blocked by slow onboard vehicles (≤11 kW), late-stage Constant-Voltage (CV >80% SoC) tapering ties up bays, urgent/emergency vehicles miss deadlines, and evening peak surges overload the grid.

VoltFlow PS14 solves this using a polymorphic Python OOP engine, multi-criteria weighted scheduling $A(v,c)$, non-linear CC-CV + thermal derating physics, Rooftop Solar + 50 kWh Stationary BESS microgrid boost (100 kW → 125 kW), and a pure-Python Warm-Start Random Forest Continuous Learning pipeline trained on all four workspace datasets.

---

## 2. Actors & External Systems
1. **EV Driver / Fleet User**: Registers vehicle specs, SoC, target SoC, departure deadline, and Eco-Saver preference; confirms or overrides 80% battery-health cap prompts; receives itemized billing receipt with `Carbon Saved (kg CO₂)` badge.
2. **Station Operations Officer**: Selects scheduling policy (`FCFS`, `Priority`, `Dynamic_SJF`, `EDF_FC`, `Weighted_Score`), power distribution policy, traffic mode, waiting threshold, and tunes weights $w_1..w_7$ for $A(v,c)$; triggers Chaos simulations for stress testing.
3. **Charging Hardware Controller (4 Bays)**: Two 50 kW DC fast bays (`Bay_1_DC_50kW`, `Bay_2_DC_50kW`) and two 22 kW AC bays (`Bay_3_AC_22kW`, `Bay_4_AC_22kW`) enforcing connector compatibility (`CCS2`, `Type2`, `Bharat-AC001`) and fault isolation.
4. **Utility Grid & Rooftop Solar + BESS Microgrid**: Supplies up to 100 kW nominal (65 kW brownout), 0–30 kW rooftop solar PV, 50 kWh stationary battery buffer (+25 kW peak boost), time-of-use MoP tariff (+20% peak surge), and real-time grid carbon intensity (`gCO₂/kWh`).
5. **Continuous Learning ML Pipeline**: Trains incrementally across batches from all 4 workspace datasets (`balanced`, `peak burst heavy`, `grid tests and faults`, `evstation_synthetic_dataset`) and live completed session CSV logs.

---

## 3. Core Use Cases (6 Key Flows)
1. **UC1 — Vehicle Registration & Validation**: Validate SoC (`0–100%`), `target >= current`, positive battery capacity/onboard kW, connector compatibility, duplicate registration check (`Set`), and persist each `Vehicle` class instance to JSON (`data/vehicles/{REG}.json`).
2. **UC2 — Dual-Queue Smart Dispatch & No-Waste Guard**: Route cars (`>11 kW`) to 50 kW queue and bikes/autos/≤11 kW EVs to 22 kW queue; enforce 11 kW No-Waste Guard (Req #13), 22→50 kW overflow transfer when 50 kW queue is empty (Req #8), and starvation aging boost when `wait >= threshold` (Req #9, #12).
3. **UC3 — Urgent EDF-FC Preemption**: When all compatible bays are occupied and an urgent vehicle (`Slack <= 10 min` or `ambulance`/`police`/`urgent_walkin`) arrives, pause a flexible incumbent (`SoC >= 70%` and `Slack >= 180 min`) back to queue and assign the bay immediately (Req #14).
4. **UC4 — Grid Cap Enforcement & Flexible Throttling**: When total demand exceeds effective capacity (utility cap + BESS discharge), lock 100% power for Urgent sessions and distribute remaining capacity $P_{rem} = \max(0, P_{cap} - P_{urgent})$ proportionally across Flexible sessions (Req #15, #16).
5. **UC5 — Non-Linear Duration, Cost & Carbon Receipt**: Calculate live duration using CC (`<=80% SoC`) + CV (`>80% SoC` at 50% speed) + `>=40°C` DC thermal derating (-12%), compute cost with +20% MoP evening peak surge (`₹14.40/kWh` vs `₹12.00/kWh`), and generate a receipt with `Carbon Saved (kg CO₂)`.
6. **UC6 — Continuous Microgrid BESS Learning & Chaos Fault Simulation**: Predict shortage risk and automate BESS solar charging / peak discharge boost; append finished sessions to `data/session_history.csv` for incremental warm-start Random Forest retraining; test Bay 1 Fault, 65 kW Brownout, and Walk-In Emergency live.

---

## 4. Inputs & Outputs
- **Inputs**:
  - Vehicle registration payload (`company`, `make`, `registration_number`, `category`, `battery_capacity_kwh`, `onboard_max_kw`, `connector`, `current_soc_pct`, `target_soc_pct`, `departure_window_min`, `priority_tier`, `eco_saver_requested`, `stop_at_80_confirmed`)
  - Officer settings (`scheduling_algorithm`, `distribution_mode`, `traffic_mode`, `weights w1..w7`, `threshold_wait_min`, `bess_mode`, `sim_hour`)
  - Chaos overrides (`bay1_fault`, `brownout_65kw`, `walkin_emergency`)
  - Multi-dataset training CSVs (`microgrid_bess_timeseries.csv`, `grid_telemetry.csv`, `queue_eta.csv`, `scheduler_scenarios.csv`, `ev_sessions_training.csv`)
- **Outputs**:
  - Live bay allocations (`kW`, SoC progress, remaining minutes, rationale)
  - Separate 50 kW & 22 kW Queue & ETA window (`Slack(v)`, blended deterministic + ML next-charger wait estimate, threshold-breach flags)
  - Per-vehicle OOP JSON files & master registry (`data/vehicles/*.json`)
  - Completed session CSV log (`data/session_history.csv`) & itemized Driver Receipts with `Carbon Saved (kg CO₂)`
  - ML model metrics (`accuracy`, `precision`, `recall`, `f1`, `R²`, `MAE`, feature importances, batch history)

---

## 5. Assumptions & Constraints
- Physical bay ratings are fixed at `2 × 50 kW DC` and `2 × 22 kW AC`; actual draw never exceeds `min(bay_max_kw, onboard_max_kw) * thermal_factor`.
- Utility grid cap is `100 kW` nominal (`65 kW` during brownout); on-site BESS (`50 kWh` capacity) boosts total station power up to `+25 kW` (`125 kW` max nominal) without increasing utility import.
- Peak surge tariff applies a `+20%` multiplier (`1.2x`, `₹14.40/kWh`) during peak hours without applying off-peak tariff discounts (Req #20).
- Eco-Saver mode (`80%` cap + minimum power rate) is automatically disallowed during active peak surge hours (Req #29).
- Data structures used purposefully: `List` (queues, histories), `Dict` (bay map, telemetry, configs), `Tuple` (immutable bay specs, CC/CV split, ranking keys), `Set` (duplicate registration guard, supported connectors), `String` (IDs, registration numbers, rationales).
