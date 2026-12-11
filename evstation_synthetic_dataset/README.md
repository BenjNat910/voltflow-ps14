# EV Charging Station Manager — Synthetic Training Data

This package is a reproducible, fully synthetic dataset for the PS14 hackathon prototype. It reflects the uploaded requirements: two 50 kW car bays, two 22 kW bike/auto bays, a 100 kW grid cap, separate queues, vehicle acceptance limits, scheduling modes, priority/urgent handling, CV taper above 80% SoC, solar/BESS, tariffs, carbon intensity, charger faults, brownouts, and queue ETAs.

## Files

- `vehicles.csv` / `vehicles.jsonl`: 500 synthetic vehicle registration records (the JSONL is suitable for loading as one class-like object per line). Each has a typed unique ID (`EVcar####`, `EVbike####`, `EVrikshaw####`), a specific model name (for example, `Tata Nexon EV` or `Ather 450X`), and a unique synthetic Indian-style registration number (for example, `AP31EB0027`).
- `vehicle_registry.json`: the same registration data as a single JSON object with a schema version.
- `charging_sessions.csv`: 10,000 synthetic charging requests/outcomes, including vehicle ID, model name, registration number, service estimates, queue wait, costs, tariff period, temperature derating, solar, emissions, priority, and compatibility.
- `scheduler_scenarios.csv`: 12,000 decision examples, including deliberate edge-case categories and recommended action/rationale labels.
- `queue_eta.csv`: 5,000 queue snapshots with estimated wait and threshold-breach labels.
- `grid_telemetry.csv`: 5,000 15-minute synthetic observations of demand, grid cap, rooftop solar, BESS charge/discharge, utility import, and emissions intensity.
- `validation_edge_cases.csv`: explicit input validation and boundary tests.
- `generate_dataset.py`: seeded generator (`SEED=140714`) to regenerate the files. Change `N_SESSIONS` / `N_SCENARIOS` to scale.

## Station and simulation assumptions

The dataset models four bays total: two 50 kW DC fast bays and two 22 kW AC bays; the grid cap is generally 100 kW (65 kW in brownout examples; telemetry can include other caps). Vehicle power is always limited by the lesser of bay rating and onboard acceptance. The 11 kW-onboard guard case prioritizes an available AC bay over a DC bay. Eligible 22 kW-lane overflow may use an idle 50 kW bay without exceeding the vehicle acceptance rate.

Charging-duration estimates use a two-stage approximation: energy up to 80% SoC is charged at the effective rate, while energy above 80% uses half that rate. Ambient temperature at/above 35°C applies a derating, with stronger derating at/above 40°C. It is an educational approximation, not a battery model or operational charging promise. Peak solar-hour tariff factor is 0.8× base, evening peak is 1.2×, otherwise 1.0×. Cost is delivered kWh × tariff. Synthetic emissions factors are illustrative only.

## Important modeling notes

All records are fabricated; no personal or real station data is included. Labels such as `recommended_action` are rule-based examples, not ground truth from deployed operations. Treat them as a starting point for a hackathon prototype and review policies with domain experts before any real-world deployment. Some rows intentionally represent unusual and invalid inputs; filter using `case_type`, `connector_compatible`, and validation expectations rather than silently treating every row as normal training data.

The requirement sheet mentions both peak-hour 80% target capping and allowing a user to request 100% with confirmation. Implement that as a configurable prompt/override, rather than silently changing a user's target. The emergency preemption action is explicitly conditional: only pause a flexible session that has reached at least 70% SoC and has at least 180 minutes of departure slack. FCFS, priority, and dynamic scheduling labels are examples; add an aging/fairness guard to prevent starvation.

## Quick load

```python
import pandas as pd
sessions = pd.read_csv("charging_sessions.csv")
decisions = pd.read_csv("scheduler_scenarios.csv")
vehicles = pd.read_json("vehicles.jsonl", lines=True)
```
