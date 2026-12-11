"""
PS14 — EV Charging Station Manager & BESS Continuous Learning Starter Kit
Compatible with datasets exported from GridPulse PS14:
  - ev_sessions_training.csv
  - microgrid_bess_timeseries.csv
  - vehicles_class_registry.json
  - edge_cases_benchmark.json
"""

from dataclasses import dataclass, asdict
import json
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report
from sklearn.model_selection import train_test_split


@dataclass
class Vehicle:
    vehicle_id: str          # e.g. "Tata Nexon EV"
    company: str
    make: str
    registration_number: str # e.g. "AP21RG1999"
    category: str            # "car" | "bike" | "auto" | "emergency"
    priority_tier: str       # "standard" | "police" | "ambulance" | "urgent_walkin"
    battery_capacity_kwh: float
    onboard_max_kw: float
    current_soc_pct: float
    target_soc_pct: float
    arrival_timestamp: str
    departure_timestamp: str
    eco_saver_requested: bool = False
    eco_saver_granted: bool = False

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def calculate_slack_minutes(departure_remaining_min: float, required_charge_min: float) -> float:
    """Slack(v) = (t_departure - t_now) - t_required(v)"""
    return round(departure_remaining_min - required_charge_min, 2)


def estimate_cc_cv_duration_min(
    battery_kwh: float,
    current_soc: float,
    target_soc: float,
    power_kw: float,
    ambient_temp_c: float,
    bay_max_kw: float,
) -> float:
    """Non-linear CC-CV (>80% SoC 50% taper) + Thermal Derating (>=40C 12% DC cut)."""
    effective_kw = power_kw * (0.88 if ambient_temp_c >= 40.0 and bay_max_kw >= 50 else 1.0)
    cc_kwh = max(0.0, (min(80.0, target_soc) - current_soc) / 100.0 * battery_kwh)
    cv_kwh = max(0.0, (target_soc - max(80.0, current_soc)) / 100.0 * battery_kwh)
    return round((cc_kwh / effective_kw + cv_kwh / (effective_kw * 0.5)) * 60.0, 2)


def train_bess_continuous_learning(telemetry_csv: str = "microgrid_bess_timeseries.csv"):
    """Trains rooftop solar + BESS activation model incrementally across ml_batch_id batches."""
    df = pd.read_csv(telemetry_csv)
    feature_cols = [
        "hour_of_day",
        "solar_generation_kw",
        "station_demand_kw",
        "utility_grid_cap_kw",
        "bess_soc_kwh",
        "queue_50kw_len",
        "queue_22kw_len",
        "ambient_temp_c",
        "peak_tariff_active",
    ]
    df["peak_tariff_active"] = df["peak_tariff_active"].astype(int)

    model = RandomForestClassifier(n_estimators=120, warm_start=True, random_state=42)
    for batch_id, batch_df in df.groupby("ml_batch_id"):
        X = batch_df[feature_cols]
        y = batch_df["enable_bess_target"]
        X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
        model.fit(X_train, y_train)
        preds = model.predict(X_test)
        print(f"=== Retrained on {batch_id} ({len(batch_df)} intervals) ===")
        print(classification_report(y_test, preds, zero_division=0))
    return model


def validate_edge_cases(benchmark_json: str = "edge_cases_benchmark.json"):
    with open(benchmark_json, "r", encoding="utf-8") as f:
        cases = json.load(f)
    print(f"Loaded {len(cases)} edge-case benchmarks across all PDF rules.")
    for case in cases[:5]:
        s = case["sample_session"]
        print(f"[{case['benchmark_id']}] {case['title']} -> Bay={s['assigned_bay']}, Alloc={s['allocated_power_kw']}kW")


if __name__ == "__main__":
    validate_edge_cases()
    train_bess_continuous_learning()
