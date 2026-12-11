# VoltFlow PS14 — EV Charging Station & Solar-BESS Microgrid Manager

Full-stack Python OOP + Pure-Python Warm-Start Random Forest + Interactive Web Command Center for **PS14: EV Charging Station Management**.

## Quick Start

1. **Train / refresh ML models across all 4 workspace datasets** (optional — pre-trained `data/trained_models.json` is already generated):
   ```bash
   python3 train_models.py
   ```
2. **Start the backend API + frontend dashboard** (uses only Python 3.12 standard library, zero `pip install` needed):
   ```bash
   python3 app.py --host 127.0.0.1 --port 8080
   ```
   Open [http://127.0.0.1:8080](http://127.0.0.1:8080) in your browser.
3. **Run automated test suite** (normal, boundary, and exceptional cases):
   ```bash
   python3 -m unittest discover -s tests -v
   ```

## Project Structure
- `app.py` — Single-command server launcher
- `train_models.py` — Multi-dataset ML training pipeline (`balanced dataset`, `peak burst heavy dataset`, `grid tests and faults dataset`, `evstation_synthetic_dataset`)
- `backend/`
  - `exceptions.py` — Custom domain exceptions
  - `physics.py` — CC-CV tapering (`>80%` SoC 50% speed), `>=40°C` thermal derating (`-12%`), MoP `+20%` surge tariff, 24h solar & grid carbon intensity
  - `models.py` — Inheritance & polymorphism (`Vehicle` -> `ElectricCar`, `ElectricBike`, `ElectricAuto`, `EmergencyVehicle`; `ChargingBay` -> `DCFastBay50kW`, `ACStandardBay22kW`)
  - `scheduler.py` — `FCFS`, `Priority`, `Dynamic_SJF`, `EDF_FC`, `Weighted_Score` $A(v,c) = \sum_{i=1}^7 w_i X_i$, 11 kW No-Waste Guard, 22→50 kW overflow, aging guard, urgent preemption, proportional flexible throttling
  - `ml_engine.py` — Pure-Python Warm-Start Histogram Random Forests for Shortage/BESS prediction, BESS microgrid control, Queue ETA regression, and Policy recommendation
  - `engine.py` — `StationManager` simulation engine, per-vehicle JSON persistence, CSV continuous-learning history, Chaos simulator buttons, and 15-benchmark verifier
  - `server.py` — Threaded HTTP REST API & static file server
- `frontend/` — `index.html`, `styles.css`, `app.js`
- `tests/test_ev_station.py` — 9 comprehensive unit & integration tests
- `PROBLEM_ANALYSIS.md` — Actors, use cases, inputs/outputs, assumptions, and constraints
