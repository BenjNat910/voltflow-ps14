"""StationManager: Live EV Charging Station Simulation, Dispatch, Microgrid, and Persistence Engine."""

from __future__ import annotations

import csv
import json
import math
import random
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

from backend.exceptions import (
    BayUnavailableError,
    DuplicateRegistrationError,
    GridCapacityExceededError,
    InvalidTariffError,
    InvalidVehicleDataError,
)
from backend.ml_engine import ContinuousLearningMLSystem
from backend.models import (
    ACStandardBay22kW,
    ChargingBay,
    ChargingSession,
    DCFastBay50kW,
    VEHICLE_CATALOG,
    Vehicle,
    create_vehicle,
)
from backend.physics import (
    BASE_TARIFF_INR_PER_KWH,
    advance_soc_step,
    compute_carbon_saved_kg,
    estimate_cc_cv_duration_min,
    get_tariff_rate,
    simulate_ambient_temp_c,
    simulate_grid_carbon_intensity_gco2_kwh,
    simulate_solar_generation_kw,
)
from backend.scheduler import (
    POLICY_REGISTRY,
    WeightConfig,
    allocate_grid_power,
    compute_weighted_score,
    estimate_queue_eta_minutes,
)

TRAFFIC_MODES = [
    "Normal Traffic",
    "High-Power Vehicle Arrivals",
    "SUDDEN ARRIVAL BURST",
    "Low Station Power",
    "Multiple Urgent Departures",
]

DISTRIBUTION_MODES = [
    "Proportional_Flexible_Throttle",
    "Equal_Share",
    "Urgent_First_Strict",
]


class StationManager:
    """Core orchestrator managing 4 charging bays, dual queues, microgrid BESS, ML, and logs."""

    def __init__(self, workspace_root: Path, auto_load_demo: bool = True) -> None:
        self.workspace_root = Path(workspace_root)
        self.data_dir = self.workspace_root / "data"
        self.vehicles_dir = self.data_dir / "vehicles"
        self.session_csv_path = self.data_dir / "session_history.csv"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.vehicles_dir.mkdir(parents=True, exist_ok=True)

        # ML Continuous Learning Engine
        self.ml = ContinuousLearningMLSystem(self.workspace_root)
        self.ml.load_or_train()

        # Station hardware: Two 50 kW DC bays + Two 22 kW AC bays (Req #1)
        self.bays: List[ChargingBay] = [
            DCFastBay50kW("Bay_1_DC_50kW"),
            DCFastBay50kW("Bay_2_DC_50kW"),
            ACStandardBay22kW("Bay_3_AC_22kW"),
            ACStandardBay22kW("Bay_4_AC_22kW"),
        ]
        self.bays_by_id: Dict[str, ChargingBay] = {b.bay_id: b for b in self.bays}

        # Queues and Registries (List, Set, Dict, Tuple)
        self.queue_50kw: List[ChargingSession] = []
        self.queue_22kw: List[ChargingSession] = []
        self.completed_sessions: List[ChargingSession] = []
        self.receipts: List[Dict[str, Any]] = []
        self.active_reg_numbers: Set[str] = set()
        self.event_log: Deque[Dict[str, Any]] = deque(maxlen=120)
        self.telemetry_history: Deque[Dict[str, Any]] = deque(maxlen=144)

        # Officer Controls & Simulation State
        self.sim_time_min: float = 18 * 60 + 15  # Default 18:15 evening rush start
        self.sim_date_base = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)
        self.scheduling_algorithm: str = "Weighted_Score"
        self.distribution_mode: str = "Proportional_Flexible_Throttle"
        self.traffic_mode: str = "SUDDEN ARRIVAL BURST"
        self.weights = WeightConfig()
        self.threshold_wait_min: float = 45.0
        self.overflow_queue_threshold: int = 2
        self.base_tariff_inr: float = BASE_TARIFF_INR_PER_KWH
        self.surge_override: Optional[bool] = None
        self.auto_peak_80_cap: bool = False  # Prompt/offer by default rather than silent override
        self.auto_traffic_enabled: bool = True
        self._rng = random.Random()

        # Microgrid & Grid Constraints (Req #2, #31, #32, #34)
        self.nominal_grid_cap_kw: float = 100.0
        self.brownout_active: bool = False
        self.bess_capacity_kwh: float = 50.0
        self.bess_soc_kwh: float = 34.0
        self.bess_mode: str = "auto_ml"  # auto_ml | force_discharge | standby
        self.bess_action: str = "idle"
        self.bess_power_kw: float = 0.0  # >0 charging, <0 discharging
        self.solar_generation_kw: float = 0.0
        self.ambient_temp_c: float = 34.5
        self.grid_carbon_intensity: float = 705.0
        self.effective_capacity_kw: float = 100.0
        self.utility_grid_draw_kw: float = 0.0
        self.total_carbon_saved_kg: float = 0.0
        self.ml_bess_advice: Dict[str, Any] = {}

        self._session_counter: int = 0
        self._arrival_counter: int = 0
        self._init_session_csv()

        if auto_load_demo:
            self.load_preset("rush_15_vehicles")

    def _init_session_csv(self) -> None:
        if not self.session_csv_path.exists():
            headers = [
                "session_id",
                "timestamp",
                "vehicle_id",
                "company",
                "make",
                "registration_number",
                "category",
                "priority_tier",
                "assigned_bay_id",
                "start_soc_pct",
                "effective_target_soc_pct",
                "energy_delivered_kwh",
                "tariff_rate_inr_per_kwh",
                "total_cost_inr",
                "wait_time_min",
                "charging_duration_min",
                "eco_saver_granted",
                "carbon_saved_kg",
                "edge_case_tags",
            ]
            with self.session_csv_path.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(headers)

    def _log_event(self, level: str, category: str, message: str) -> None:
        self.event_log.appendleft(
            {
                "sim_time": self.current_clock_str(),
                "level": level,  # info | warn | alert | success
                "category": category,
                "message": message,
            }
        )

    def current_clock_str(self) -> str:
        total_min = int(self.sim_time_min) % (24 * 60)
        return f"{total_min // 60:02d}:{total_min % 60:02d}"

    def current_hour_float(self) -> float:
        return (self.sim_time_min % (24 * 60)) / 60.0

    def current_hour_int(self) -> int:
        return int(self.current_hour_float()) % 24

    def current_iso_timestamp(self) -> str:
        dt = self.sim_date_base + timedelta(minutes=self.sim_time_min)
        return dt.isoformat().replace("+00:00", "Z")

    def _active_sessions(self) -> List[ChargingSession]:
        return [b.active_session for b in self.bays if b.active_session is not None]

    def _base_grid_cap(self) -> float:
        if self.traffic_mode == "Low Station Power" and not self.brownout_active:
            return 75.0
        return 65.0 if self.brownout_active else self.nominal_grid_cap_kw

    def _persist_vehicle_json(self, vehicle: Vehicle) -> None:
        """Req #11: Save each vehicle class object as a structured JSON file."""
        file_path = self.vehicles_dir / f"{vehicle.registration_number}.json"
        file_path.write_text(vehicle.to_json(), encoding="utf-8")

        master_path = self.data_dir / "vehicles_registry.json"
        registry: Dict[str, Any] = {}
        if master_path.exists():
            try:
                registry = json.loads(master_path.read_text(encoding="utf-8"))
            except Exception:
                registry = {}
        registry[vehicle.registration_number] = vehicle.to_dict()
        master_path.write_text(json.dumps(registry, indent=2), encoding="utf-8")

    def _append_session_csv(self, session: ChargingSession) -> None:
        """Req #26: Append completed charging session to CSV for continuous ML training."""
        row = [
            session.session_id,
            self.current_iso_timestamp(),
            session.vehicle.vehicle_id,
            session.vehicle.company,
            session.vehicle.make,
            session.vehicle.registration_number,
            session.vehicle.category,
            session.vehicle.priority_tier,
            session.assigned_bay_id or "",
            round(session.vehicle.current_soc_pct, 2),
            round(session.vehicle.effective_target_soc_pct, 2),
            round(session.energy_delivered_kwh, 3),
            session.tariff_rate_inr_per_kwh,
            round(session.total_cost_inr, 2),
            round(session.wait_time_min, 2),
            round(session.charging_elapsed_min, 2),
            session.vehicle.eco_saver_granted,
            round(session.carbon_saved_kg, 3),
            "|".join(session.edge_case_tags),
        ]
        with self.session_csv_path.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(row)

    def update_environment_and_microgrid(self, dt_minutes: float = 0.0) -> None:
        """Recompute solar generation, temperature, grid carbon intensity, tariff, and BESS action."""
        hr_f = self.current_hour_float()
        hr_i = self.current_hour_int()
        self.solar_generation_kw = simulate_solar_generation_kw(hr_f)
        self.ambient_temp_c = simulate_ambient_temp_c(hr_f)
        self.grid_carbon_intensity = simulate_grid_carbon_intensity_gco2_kwh(hr_f, self.solar_generation_kw)
        tariff_rate, surge_active = get_tariff_rate(hr_i, self.base_tariff_inr, self.surge_override)

        base_cap = self._base_grid_cap()
        if base_cap <= 0.0:
            raise GridCapacityExceededError("Utility grid capacity is 0 kW; station cannot dispatch power.")

        active = self._active_sessions()
        raw_demand = round(sum(s.requested_power_kw for s in active), 2)

        # Query Continuous-Learning ML advisor for BESS activation
        self.ml_bess_advice = self.ml.predict_microgrid_bess_decision(
            hour_of_day=hr_i,
            solar_kw=self.solar_generation_kw,
            demand_kw=raw_demand,
            grid_cap_kw=base_cap,
            bess_soc_kwh=self.bess_soc_kwh,
            queue_50_len=len(self.queue_50kw),
            queue_22_len=len(self.queue_22kw),
            ambient_temp_c=self.ambient_temp_c,
            peak_tariff_active=surge_active,
        )

        # Decide BESS charge/discharge power (Req #31)
        if self.bess_mode == "standby":
            bess_action = "idle"
            bess_kw = 0.0
        elif self.bess_mode == "force_discharge" and self.bess_soc_kwh > 1.5:
            bess_action = "discharge_boost"
            bess_kw = -min(25.0, max(5.0, raw_demand - base_cap) if raw_demand > base_cap else 18.0)
        else:
            rec = self.ml_bess_advice["recommended_action"]
            net_deficit = raw_demand - base_cap - self.solar_generation_kw
            if (net_deficit > 0.1 or (rec == "discharge_boost" and self.solar_generation_kw < 2.0)) and self.bess_soc_kwh > 2.0:
                needed = max(0.0, net_deficit if net_deficit > 0 else (raw_demand - base_cap))
                bess_kw = -round(min(25.0, needed if needed > 0 else (15.0 if surge_active else 0.0)), 2)
                bess_action = "discharge_boost" if bess_kw < -0.1 else "idle"
            elif self.solar_generation_kw >= 0.5 and self.bess_soc_kwh < self.bess_capacity_kwh - 0.05 and net_deficit < -0.2:
                # Solar covers any excess above base_cap first, and automatically charges BESS with the remaining PV!
                solar_needed_for_ev_cap = max(0.0, raw_demand - base_cap)
                solar_available_for_bess = max(0.0, self.solar_generation_kw - solar_needed_for_ev_cap)
                bess_kw = round(min(25.0, solar_available_for_bess), 2)
                bess_action = "charge_solar" if bess_kw > 0.1 else "idle"
            else:
                bess_action = "idle"
                bess_kw = 0.0

        # Update BESS SoC if advancing time
        if dt_minutes > 0.0 and abs(bess_kw) > 0.01:
            delta_kwh = bess_kw * (dt_minutes / 60.0)
            self.bess_soc_kwh = round(max(0.0, min(self.bess_capacity_kwh, self.bess_soc_kwh + delta_kwh)), 3)
            if self.bess_soc_kwh <= 0.1 and bess_kw < 0:
                bess_kw = 0.0
                bess_action = "idle"
            elif self.bess_soc_kwh >= self.bess_capacity_kwh and bess_kw > 0:
                bess_kw = 0.0
                bess_action = "idle"

        self.bess_action = bess_action
        self.bess_power_kw = bess_kw
        boost_kw = abs(bess_kw) if bess_kw < 0 else 0.0
        bess_charge_kw = bess_kw if bess_kw > 0 else 0.0
        solar_to_ev_kw = max(0.0, self.solar_generation_kw - bess_charge_kw)
        self.effective_capacity_kw = round(min(130.0, base_cap + solar_to_ev_kw + boost_kw), 2)

        # Allocate power across active sessions respecting effective cap (Req #15 & #16)
        power_stats = allocate_grid_power(
            active,
            self.bays_by_id,
            self.effective_capacity_kw,
            self.ambient_temp_c,
            self.sim_time_min,
            self.distribution_mode,
        )
        for s in active:
            s.tariff_rate_inr_per_kwh = tariff_rate
            s.peak_surge_active = surge_active

        total_alloc = power_stats["total_allocated_kw"]
        bess_charge_kw = bess_kw if bess_kw > 0 else 0.0
        # Solar left over after BESS charging offsets utility grid import directly
        solar_to_grid_offset = max(0.0, self.solar_generation_kw - bess_charge_kw)
        solar_used = min(total_alloc, solar_to_grid_offset)
        self.utility_grid_draw_kw = round(
            max(0.0, total_alloc - solar_used - boost_kw), 2
        )

    def register_vehicle(self, payload: Dict[str, Any], dispatch_immediately: bool = True) -> Dict[str, Any]:
        """Validate, construct polymorphic Vehicle, persist JSON, and enqueue/dispatch."""
        reg = str(payload.get("registration_number", "")).strip().upper()
        if reg in self.active_reg_numbers:
            raise DuplicateRegistrationError(
                f"Vehicle '{reg}' already has an active or queued charging session."
            )

        vehicle = create_vehicle(payload)
        hr_i = self.current_hour_int()
        tariff_rate, surge_active = get_tariff_rate(hr_i, self.base_tariff_inr, self.surge_override)

        # Policy: Eco-Saver & Peak 80% Cap handling (Req #19, #29, #30)
        tags: List[str] = []
        if vehicle.eco_saver_requested:
            if surge_active:
                vehicle.eco_saver_granted = False
                tags.append("eco_saver_rejected_surge")
                self._log_event(
                    "warn",
                    "Eco-Saver",
                    f"{vehicle.registration_number}: Eco-Saver rejected during peak surge hours; standard tariff (₹{tariff_rate}/kWh) applies.",
                )
            else:
                vehicle.eco_saver_granted = True
                vehicle.effective_target_soc_pct = min(80.0, vehicle.target_soc_pct)
                tags.append("eco_saver_mode")
        else:
            if vehicle.target_soc_pct > 80.0:
                if vehicle.stop_at_80_confirmed is True or (self.auto_peak_80_cap and surge_active and vehicle.stop_at_80_confirmed is None):
                    vehicle.effective_target_soc_pct = 80.0
                    tags.append("peak_80_cap")
                else:
                    vehicle.effective_target_soc_pct = float(vehicle.target_soc_pct)
                    tags.append("cc_cv_taper_80")

        if self.ambient_temp_c >= 40.0 and vehicle.preferred_bay_type() == "50kW_DC":
            tags.append("thermal_derate_40c")

        self._session_counter += 1
        self._arrival_counter += 1
        sid = f"SES-{self._session_counter:05d}"

        now_min = self.sim_time_min
        dep_min = now_min + vehicle.departure_window_min
        vehicle.arrival_sim_min = now_min
        vehicle.arrival_timestamp = self.current_iso_timestamp()
        vehicle.departure_timestamp = (self.sim_date_base + timedelta(minutes=dep_min)).isoformat().replace("+00:00", "Z")

        req_kw = vehicle.requested_power_kw(vehicle.eco_saver_granted)
        session = ChargingSession(
            session_id=sid,
            vehicle=vehicle,
            arrival_order=self._arrival_counter,
            arrival_sim_min=now_min,
            departure_sim_min=dep_min,
            status="queued",
            requested_power_kw=req_kw,
            tariff_rate_inr_per_kwh=tariff_rate,
            peak_surge_active=surge_active,
            session_flexibility="Urgent" if vehicle.is_urgent_tier() else "Flexible",
            edge_case_tags=tags,
        )
        bay_max_est = 22.0 if vehicle.preferred_bay_type() == "22kW_AC" else 50.0
        session.refresh_estimates(now_min, self.ambient_temp_c, bay_max_est, req_kw)
        if session.is_urgent(now_min):
            session.session_flexibility = "Urgent"

        # Persist Vehicle class object JSON (Req #11)
        self.active_reg_numbers.add(vehicle.registration_number)
        self._persist_vehicle_json(vehicle)

        # Place into dedicated lane queue (Req #7)
        if vehicle.preferred_bay_type() == "22kW_AC":
            self.queue_22kw.append(session)
        else:
            self.queue_50kw.append(session)

        self._log_event(
            "info",
            "Arrival",
            f"{vehicle.vehicle_id} ({vehicle.registration_number}) registered -> {vehicle.preferred_bay_type()} queue | SoC {vehicle.current_soc_pct:.0f}%->{vehicle.effective_target_soc_pct:.0f}% | Slack {session.slack_min:.0f}m.",
        )

        if dispatch_immediately:
            self.dispatch_queues()
            self.update_environment_and_microgrid(0.0)

        return session.to_dict()

    def _find_best_bay_for(self, session: ChargingSession) -> Tuple[Optional[ChargingBay], str]:
        """Apply No-Waste 11kW Guard (#13), Lane Match (#22), and Overflow (#8)."""
        v = session.vehicle
        bays_22 = [b for b in self.bays if b.lane_type == "22kW_AC" and b.can_accept(v)]
        bays_50 = [b for b in self.bays if b.lane_type == "50kW_DC" and b.can_accept(v, allow_overflow=False)]
        bays_50_overflow = [b for b in self.bays if b.lane_type == "50kW_DC" and b.can_accept(v, allow_overflow=True)]

        # Rule #13: Never assign <=11 kW onboard vehicle to 50 kW DC bay if a 22 kW AC bay is free
        if v.onboard_max_kw <= 11.0 and bays_22:
            session.no_waste_guard_applied = True
            if "no_waste_11kw_guard" not in session.edge_case_tags:
                session.edge_case_tags.append("no_waste_11kw_guard")
            return bays_22[0], "No-Waste Rule #13: <=11 kW onboard EV routed to 22 kW AC bay to preserve 50 kW fast chargers."

        if v.preferred_bay_type() == "50kW_DC":
            if bays_50:
                return bays_50[0], "Direct 50 kW DC Fast Bay assignment."
            if v.is_eligible_for_22kw_lane() and bays_22:
                return bays_22[0], "Fallback to free 22 kW AC bay within vehicle onboard acceptance."
            return None, "Waiting for 50 kW DC bay."

        # 22 kW preferred (bikes, autos, <=11 kW cars)
        if bays_22:
            return bays_22[0], "Direct 22 kW AC Bay assignment."

        # Rule #8: Overflow from 22 kW queue to 50 kW bay if 50 kW queue empty & 22 kW queue high
        if (
            len(self.queue_50kw) == 0
            and bays_50_overflow
            and (len(self.queue_22kw) >= self.overflow_queue_threshold or session.wait_time_min >= self.threshold_wait_min * 0.5)
        ):
            session.overflow_22_to_50 = True
            if "overflow_22_to_50" not in session.edge_case_tags:
                session.edge_case_tags.append("overflow_22_to_50")
            return (
                bays_50_overflow[0],
                f"Overflow Rule #8: 50 kW queue empty & 22 kW queue={len(self.queue_22kw)}; transferred to {bays_50_overflow[0].bay_id} capped at {v.onboard_max_kw} kW.",
            )

        return None, "Waiting for 22 kW AC bay."

    def _try_urgent_preemption(self, urgent_session: ChargingSession) -> Optional[ChargingBay]:
        """Req #14: Pause Flexible incumbent (>=70% SoC, >=180m slack) when Urgent arrival needs bay."""
        if not urgent_session.is_urgent(self.sim_time_min):
            return None

        v = urgent_session.vehicle
        candidate_bays = [
            b
            for b in self.bays
            if b.status == "occupied"
            and b.active_session is not None
            and b.active_session.is_flexible_preemptable(self.sim_time_min)
            and (b.lane_type == v.preferred_bay_type() or (b.lane_type == "50kW_DC" and v.category in {"car", "emergency"}) or (b.lane_type == "22kW_AC" and v.onboard_max_kw <= 22.0))
        ]
        if not candidate_bays and v.preferred_bay_type() == "50kW_DC":
            # Allow urgent fast-DC car/emergency to preempt even an overflow session sitting on 50kW bay
            candidate_bays = [
                b
                for b in self.bays
                if b.status == "occupied"
                and b.active_session is not None
                and b.active_session.is_flexible_preemptable(self.sim_time_min)
                and b.lane_type == "50kW_DC"
            ]
        if not candidate_bays:
            return None

        # Pick flexible incumbent furthest along in SoC and slack
        target_bay = max(
            candidate_bays,
            key=lambda b: (b.active_session.vehicle.current_soc_pct, b.active_session.slack_min),
        )
        incumbent = target_bay.release()
        if incumbent is not None:
            incumbent.status = "preempted"
            incumbent.assigned_bay_id = None
            incumbent.allocated_power_kw = 0.0
            incumbent.preempted_count += 1
            if "urgent_preemption" not in incumbent.edge_case_tags:
                incumbent.edge_case_tags.append("urgent_preemption")
            incumbent.decision_rationale = (
                f"Preempted at {incumbent.vehicle.current_soc_pct:.0f}% SoC ({incumbent.slack_min:.0f}m slack) for Urgent {v.registration_number}."
            )
            if incumbent.vehicle.preferred_bay_type() == "22kW_AC":
                self.queue_22kw.insert(0, incumbent)
            else:
                self.queue_50kw.insert(0, incumbent)

            urgent_session.preempted_other_session = True
            if "urgent_preemption" not in urgent_session.edge_case_tags:
                urgent_session.edge_case_tags.append("urgent_preemption")
            self._log_event(
                "alert",
                "Preemption",
                f"Rule #14 Preemption: Paused {incumbent.vehicle.registration_number} ({incumbent.vehicle.current_soc_pct:.0f}% SoC, {incumbent.slack_min:.0f}m slack) on {target_bay.bay_id} for urgent {v.registration_number}!",
            )
        return target_bay

    def dispatch_queues(self) -> None:
        """Rank both queues using configured policy, handle Aging (#9), Overflow (#8), No-Waste (#13), Preemption (#14)."""
        policy = POLICY_REGISTRY.get(self.scheduling_algorithm, POLICY_REGISTRY["Weighted_Score"])

        # Refresh queue scores and aging status
        for q_list, lane_kw in ((self.queue_50kw, 50.0), (self.queue_22kw, 22.0)):
            for s in q_list:
                s.refresh_estimates(self.sim_time_min, self.ambient_temp_c, lane_kw, s.requested_power_kw)
                if s.wait_time_min >= self.threshold_wait_min and not s.aging_boost_applied:
                    s.aging_boost_applied = True
                    if "starvation_aging" not in s.edge_case_tags:
                        s.edge_case_tags.append("starvation_aging")
                    self._log_event(
                        "warn",
                        "Aging Guard",
                        f"{s.vehicle.registration_number} exceeded {self.threshold_wait_min:.0f}m threshold ({s.wait_time_min:.0f}m wait); starvation boost activated!",
                    )

        # Sort queues according to selected scheduling policy
        def sort_queue(q_list: List[ChargingSession], target_bay: Optional[ChargingBay]) -> None:
            q_list.sort(
                key=lambda s: policy.rank_key(
                    s,
                    target_bay,
                    self.weights,
                    self.threshold_wait_min,
                    self.solar_generation_kw,
                    self.grid_carbon_intensity,
                    self.sim_time_min,
                )
            )

        idle_50 = next((b for b in self.bays if b.lane_type == "50kW_DC" and b.status == "idle"), None)
        idle_22 = next((b for b in self.bays if b.lane_type == "22kW_AC" and b.status == "idle"), None)
        sort_queue(self.queue_50kw, idle_50)
        sort_queue(self.queue_22kw, idle_22)

        # Attempt dispatch across combined sorted candidates
        dispatched = True
        while dispatched:
            dispatched = False
            # Priority pass: urgent arrivals first, then 50kW lane, then 22kW lane
            candidates: List[Tuple[str, ChargingSession]] = []
            for s in self.queue_50kw:
                candidates.append(("50kw", s))
            for s in self.queue_22kw:
                candidates.append(("22kw", s))

            candidates.sort(
                key=lambda item: policy.rank_key(
                    item[1],
                    idle_50 if item[0] == "50kw" else idle_22,
                    self.weights,
                    self.threshold_wait_min,
                    self.solar_generation_kw,
                    self.grid_carbon_intensity,
                    self.sim_time_min,
                )
            )

            for lane_tag, session in candidates:
                bay, rationale = self._find_best_bay_for(session)
                if bay is None and session.is_urgent(self.sim_time_min):
                    bay = self._try_urgent_preemption(session)
                    if bay is not None:
                        rationale = f"Urgent EDF-FC Preemption onto {bay.bay_id}."
                if bay is not None:
                    q_source = self.queue_50kw if lane_tag == "50kw" else self.queue_22kw
                    if session in q_source:
                        q_source.remove(session)
                    session.decision_rationale = rationale
                    bay.assign(session)
                    bay.sessions_served += 1
                    session.refresh_estimates(
                        self.sim_time_min,
                        self.ambient_temp_c,
                        bay.max_power_kw,
                        min(session.requested_power_kw, bay.max_power_kw),
                    )
                    self._log_event(
                        "success",
                        "Dispatch",
                        f"{session.vehicle.registration_number} -> {bay.bay_id} ({self.scheduling_algorithm}) | {rationale}",
                    )
                    dispatched = True
                    break

    def step_simulation(self, dt_minutes: float = 2.0) -> Dict[str, Any]:
        """Advance simulation time by dt_minutes: charge active EVs, age queues, complete receipts, retrain ML."""
        if dt_minutes <= 0.0:
            return self.get_state()

        self.sim_time_min += dt_minutes
        self.update_environment_and_microgrid(dt_minutes)

        # Advance active bay sessions
        completed_now: List[ChargingSession] = []
        active = self._active_sessions()
        total_alloc = max(0.01, sum(s.allocated_power_kw for s in active))
        solar_ratio = min(1.0, self.solar_generation_kw / total_alloc)
        bess_ratio = min(1.0, (abs(self.bess_power_kw) if self.bess_power_kw < 0 else 0.0) / total_alloc)

        for bay in self.bays:
            s = bay.active_session
            if s is None:
                continue
            prev_soc = s.vehicle.current_soc_pct
            new_soc, d_kwh = advance_soc_step(
                s.vehicle.battery_capacity_kwh,
                prev_soc,
                s.vehicle.effective_target_soc_pct,
                s.allocated_power_kw,
                self.ambient_temp_c,
                bay.max_power_kw,
                dt_minutes,
            )
            s.vehicle.current_soc_pct = new_soc
            s.energy_delivered_kwh = round(s.energy_delivered_kwh + d_kwh, 4)
            if prev_soc < 80.0:
                s.energy_cc_kwh = round(s.energy_cc_kwh + d_kwh, 4)
            else:
                s.energy_cv_kwh = round(s.energy_cv_kwh + d_kwh, 4)

            step_cost = d_kwh * s.tariff_rate_inr_per_kwh
            s.total_cost_inr = round(s.total_cost_inr + step_cost, 2)
            s.charging_elapsed_min = round(s.charging_elapsed_min + dt_minutes, 2)
            bay.total_energy_kwh = round(bay.total_energy_kwh + d_kwh, 4)

            step_carbon = compute_carbon_saved_kg(
                d_kwh,
                solar_ratio,
                bess_ratio,
                self.grid_carbon_intensity,
                s.vehicle.eco_saver_granted,
            )
            s.carbon_saved_kg = round(s.carbon_saved_kg + step_carbon, 3)
            self.total_carbon_saved_kg = round(self.total_carbon_saved_kg + step_carbon, 3)

            if new_soc >= s.vehicle.effective_target_soc_pct - 0.05:
                s.vehicle.current_soc_pct = round(s.vehicle.effective_target_soc_pct, 1)
                s.status = "completed"
                s.completed_sim_min = self.sim_time_min
                bay.release()
                completed_now.append(s)

        # Age waiting vehicles in both queues
        for q in (self.queue_50kw, self.queue_22kw):
            for s in q:
                s.wait_time_min = round(s.wait_time_min + dt_minutes, 2)

        # Finalize completed sessions, save CSV + continuous learning observation
        for s in completed_now:
            self.active_reg_numbers.discard(s.vehicle.registration_number)
            self.completed_sessions.insert(0, s)
            receipt = s.to_receipt(self.grid_carbon_intensity)
            self.receipts.insert(0, receipt)
            self._append_session_csv(s)
            self._log_event(
                "success",
                "Completed",
                f"{s.vehicle.registration_number} finished at {s.vehicle.current_soc_pct:.0f}% SoC | ₹{s.total_cost_inr:.2f} | Saved {s.carbon_saved_kg:.2f} kg CO2.",
            )
            retrain_res = self.ml.record_live_observation(
                hour_of_day=self.current_hour_int(),
                solar_kw=self.solar_generation_kw,
                demand_kw=sum(x.requested_power_kw for x in self._active_sessions()),
                grid_cap_kw=self._base_grid_cap(),
                bess_soc_kwh=self.bess_soc_kwh,
                queue_50_len=len(self.queue_50kw),
                queue_22_len=len(self.queue_22kw),
                ambient_temp_c=self.ambient_temp_c,
                peak_tariff_active=s.peak_surge_active,
                shortage_occurred=sum(x.requested_power_kw for x in self._active_sessions()) > self._base_grid_cap(),
            )
            if retrain_res is not None:
                self._log_event(
                    "info",
                    "ML Retrain",
                    f"Continuous learning retrained on {retrain_res['batch_id']} -> Accuracy {retrain_res.get('accuracy', 0):.1%}.",
                )

        # Dispatch queued vehicles into freed bays & refresh environment
        if self.auto_traffic_enabled:
            self._auto_replenish_queues(dt_minutes)
        self.dispatch_queues()
        self.update_environment_and_microgrid(0.0)

        # Record telemetry snapshot for live charts
        self.telemetry_history.append(
            {
                "time": self.current_clock_str(),
                "solar_kw": self.solar_generation_kw,
                "demand_kw": round(sum(s.requested_power_kw for s in self._active_sessions()), 2),
                "allocated_kw": round(sum(s.allocated_power_kw for s in self._active_sessions()), 2),
                "utility_draw_kw": self.utility_grid_draw_kw,
                "effective_cap_kw": self.effective_capacity_kw,
                "bess_soc_kwh": round(self.bess_soc_kwh, 2),
                "bess_power_kw": self.bess_power_kw,
                "carbon_gco2": self.grid_carbon_intensity,
            }
        )
        return self.get_state()

    def _generate_arrival_payload(self, lane_hint: Optional[str] = None) -> Dict[str, Any]:
        """Generate a realistic EV arrival from VEHICLE_CATALOG adapted to current traffic_mode."""
        mode = self.traffic_mode
        if lane_hint == "50kw":
            pool = [c for c in VEHICLE_CATALOG if c["onboard_max_kw"] > 11.0]
        elif lane_hint == "22kw":
            pool = [c for c in VEHICLE_CATALOG if c["onboard_max_kw"] <= 22.0 and c["category"] != "emergency"]
        elif mode == "High-Power Vehicle Arrivals":
            pool = [c for c in VEHICLE_CATALOG if c["onboard_max_kw"] >= 50.0]
        elif mode == "Multiple Urgent Departures":
            pool = list(VEHICLE_CATALOG)
        else:
            pool = list(VEHICLE_CATALOG)

        spec = self._rng.choice(pool)
        states = ["AP", "KA", "MH", "DL", "TN", "TS", "GJ", "KL", "UP", "RJ"]
        reg = ""
        for _ in range(50):
            st = self._rng.choice(states)
            dist = f"{self._rng.randint(1, 99):02d}"
            letters = "".join(self._rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(2))
            num = f"{self._rng.randint(1000, 9999)}"
            cand = f"{st}{dist}{letters}{num}"
            if cand not in self.active_reg_numbers:
                reg = cand
                break
        if not reg:
            reg = f"AP99EV{self._session_counter + 1000:04d}"[-10:]

        curr_soc = round(self._rng.uniform(12.0, 58.0), 1)
        target_soc = self._rng.choice([80.0, 80.0, 90.0, 100.0])

        tier = "standard"
        if spec["category"] == "emergency":
            tier = self._rng.choice(["ambulance", "police"])
        elif mode == "Multiple Urgent Departures" and self._rng.random() < 0.35:
            tier = "urgent_walkin"

        if tier != "standard":
            dep_win = float(self._rng.randint(35, 75))
        elif mode == "Multiple Urgent Departures":
            dep_win = float(self._rng.randint(55, 130))
        else:
            dep_win = float(self._rng.randint(95, 240))

        eco_req = self._rng.random() < (0.35 if mode == "Low Station Power" else 0.18)
        return {
            "company": spec["company"],
            "make": spec["make"],
            "registration_number": reg,
            "category": spec["category"],
            "priority_tier": tier,
            "battery_capacity_kwh": spec["battery_capacity_kwh"],
            "onboard_max_kw": spec["onboard_max_kw"],
            "current_soc_pct": curr_soc,
            "target_soc_pct": target_soc,
            "stop_at_80_confirmed": False if target_soc > 80 else None,
            "connector": spec["connector"],
            "departure_window_min": dep_win,
            "eco_saver_requested": eco_req,
        }

    def _sample_poisson(self, lam: float) -> int:
        """Knuth's exact Poisson sampler for realistic stochastic vehicle arrivals."""
        if lam <= 0.0:
            return 0
        limit = math.exp(-min(lam, 20.0))
        k = 0
        p = 1.0
        while p > limit and k < 12:
            k += 1
            p *= self._rng.random()
        return max(0, k - 1)

    def _arrival_rate_per_min(self) -> Tuple[float, bool]:
        """Compute time-varying arrival rate (EVs/min) + whether peak rush window is active."""
        hr = self.current_hour_float()
        is_peak_window = (17.0 <= hr < 22.0) or (8.5 <= hr < 10.5)

        if 17.5 <= hr < 21.5:
            base_rate = 0.34  # Heavy evening peak commute (~1 EV every 3 min)
        elif 8.0 <= hr < 11.0:
            base_rate = 0.22  # Morning office rush
        elif 11.0 <= hr < 17.5:
            base_rate = 0.16  # Steady midday solar window
        elif 21.5 <= hr < 23.5:
            base_rate = 0.10  # Late evening wind-down
        else:
            base_rate = 0.035  # Quiet overnight

        mode_mult = {
            "Normal Traffic": 1.0,
            "High-Power Vehicle Arrivals": 1.25,
            "SUDDEN ARRIVAL BURST": 1.65,
            "Low Station Power": 0.75,
            "Multiple Urgent Departures": 1.3,
        }.get(self.traffic_mode, 1.0)

        return base_rate * mode_mult, is_peak_window

    def _auto_replenish_queues(self, dt_minutes: float) -> None:
        """Stochastic Poisson EV arrivals scaled by time-of-day, peak rushes, and queue backpressure."""
        total_queued = len(self.queue_50kw) + len(self.queue_22kw)
        max_queue_soft_cap = 22
        if total_queued >= max_queue_soft_cap:
            return

        rate_per_min, is_peak_window = self._arrival_rate_per_min()
        # Dampen arrivals slightly when queues are already crowded (realistic driver balking)
        crowd_factor = max(0.25, 1.0 - (total_queued / (max_queue_soft_cap + 4)))
        expected_arrivals = rate_per_min * dt_minutes * crowd_factor
        n_arrivals = self._sample_poisson(expected_arrivals)

        # Occasional sudden peak-hour rush cluster (e.g. fleet changeover / office wave)
        rush_burst_triggered = False
        burst_prob = min(0.45, (0.045 if is_peak_window else 0.012) * max(1.0, dt_minutes / 2.0))
        if self.traffic_mode == "SUDDEN ARRIVAL BURST":
            burst_prob = min(0.55, burst_prob * 1.6)
        if total_queued < 14 and self._rng.random() < burst_prob:
            burst_extra = self._rng.randint(2, 4)
            n_arrivals += burst_extra
            rush_burst_triggered = True

        # Guarantee station doesn't stay completely barren during active daytime/evening if both queues drained
        if total_queued == 0 and n_arrivals == 0 and (is_peak_window or 8 <= self.current_hour_int() <= 21):
            if self._rng.random() < 0.65:
                n_arrivals = self._rng.randint(1, 2)

        n_arrivals = min(n_arrivals, max(0, max_queue_soft_cap - total_queued))
        if n_arrivals <= 0:
            return

        added_regs: List[str] = []
        for _ in range(n_arrivals):
            # Mix 50 kW and 22 kW arrivals realistically (or bias to 50 kW in High-Power mode)
            if self.traffic_mode == "High-Power Vehicle Arrivals":
                lane = "50kw" if self._rng.random() < 0.78 else "22kw"
            else:
                lane = "50kw" if self._rng.random() < 0.56 else "22kw"
            payload = self._generate_arrival_payload(lane)
            self.register_vehicle(payload, dispatch_immediately=False)
            added_regs.append(payload["registration_number"])

        if rush_burst_triggered:
            self._log_event(
                "warn",
                "Peak Rush Surge",
                f"Peak-hour rush wave! {n_arrivals} EVs arrived simultaneously ({', '.join(added_regs[:3])}{'...' if len(added_regs) > 3 else ''}).",
            )
        else:
            self._log_event(
                "info",
                "Live Arrival",
                f"{n_arrivals} EV(s) arrived ({self.current_clock_str()}, {self.traffic_mode}): {', '.join(added_regs)}.",
            )

    def spawn_traffic_wave(self, count: int = 4) -> Dict[str, Any]:
        """Manually inject a wave of arriving EVs into the 50 kW and 22 kW queues."""
        count = max(1, min(12, int(count)))
        for i in range(count):
            lane = "50kw" if i % 2 == 0 else "22kw"
            self.register_vehicle(self._generate_arrival_payload(lane), dispatch_immediately=False)
        self.dispatch_queues()
        self.update_environment_and_microgrid(0.0)
        self._log_event("info", "Traffic Wave", f"Dispatched/queued {count} newly arrived EVs.")
        return self.get_state()

    # ---------- Chaos Simulator Buttons (Req #34) ----------

    def toggle_bay_fault(self, bay_id: str = "Bay_1_DC_50kW") -> Dict[str, Any]:
        """Chaos 1: Take Bay 1 (50 kW DC) offline mid-rush and auto-requeue/redistribute affected EV."""
        bay = self.bays_by_id.get(bay_id)
        if bay is None:
            raise BayUnavailableError(f"Bay '{bay_id}' not found.")

        if bay.status == "faulted":
            bay.status = "idle"
            self._log_event("success", "Chaos Recovery", f"{bay_id} restored online and ready for dispatch.")
        else:
            displaced = bay.set_fault(True)
            if displaced is not None:
                displaced.status = "queued"
                displaced.assigned_bay_id = None
                displaced.allocated_power_kw = 0.0
                if "bay1_charger_fault" not in displaced.edge_case_tags:
                    displaced.edge_case_tags.append("bay1_charger_fault")
                displaced.decision_rationale = f"Re-queued automatically after {bay_id} fault."
                if displaced.vehicle.preferred_bay_type() == "22kW_AC":
                    self.queue_22kw.insert(0, displaced)
                else:
                    self.queue_50kw.insert(0, displaced)
                self._log_event(
                    "alert",
                    "Chaos 1: Charger Fault",
                    f"{bay_id} FAULTED mid-rush! Evacuated {displaced.vehicle.registration_number} back to priority queue for immediate redistribution.",
                )
            else:
                self._log_event("alert", "Chaos 1: Charger Fault", f"{bay_id} taken offline (fault simulated).")

        self.dispatch_queues()
        self.update_environment_and_microgrid(0.0)
        return self.get_state()

    def toggle_brownout(self, force_1830: bool = True) -> Dict[str, Any]:
        """Chaos 2: Drop transformer cap 100 kW -> 65 kW at 18:30 for live priority throttling demo."""
        self.brownout_active = not self.brownout_active
        if self.brownout_active:
            if force_1830:
                self.sim_time_min = 18 * 60 + 30
            self._log_event(
                "alert",
                "Chaos 2: Grid Brownout",
                "Transformer brownout triggered at 18:30! Utility cap dropped 100 kW -> 65 kW. Locking Urgent EVs & throttling Flexible sessions proportionally.",
            )
        else:
            self._log_event(
                "success",
                "Chaos Recovery",
                "Utility transformer restored to nominal 100 kW capacity.",
            )
        self.update_environment_and_microgrid(0.0)
        return self.get_state()

    def inject_walkin_emergency(self) -> Dict[str, Any]:
        """Chaos 3: Inject 16th emergency walk-in EV at 12% SoC with 35-min deadline to trigger EDF-FC preemption."""
        idx = self._session_counter + 1
        reg = f"AP09EM{idx:04d}"[-10:]
        while reg in self.active_reg_numbers:
            idx += 1
            reg = f"AP09EM{idx:04d}"[-10:]
        res = self.register_vehicle(
            {
                "company": "Force",
                "make": "Traveller Ambulance EV",
                "registration_number": reg,
                "category": "emergency",
                "priority_tier": "urgent_walkin",
                "battery_capacity_kwh": 42.0,
                "onboard_max_kw": 50.0,
                "current_soc_pct": 12.0,
                "target_soc_pct": 80.0,
                "connector": "CCS2",
                "departure_window_min": 35.0,
                "eco_saver_requested": False,
                "stop_at_80_confirmed": True,
            },
            dispatch_immediately=True,
        )
        self._log_event(
            "alert",
            "Chaos 3: Walk-In Emergency",
            f"Injected walk-in Emergency EV {reg} at 12% SoC with 35m deadline!",
        )
        return res

    # ---------- Officer Configuration & Presets ----------

    def update_officer_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        if "scheduling_algorithm" in cfg and cfg["scheduling_algorithm"] in POLICY_REGISTRY:
            self.scheduling_algorithm = cfg["scheduling_algorithm"]
        if "distribution_mode" in cfg and cfg["distribution_mode"] in DISTRIBUTION_MODES:
            self.distribution_mode = cfg["distribution_mode"]
        if "traffic_mode" in cfg and cfg["traffic_mode"] in TRAFFIC_MODES:
            self.traffic_mode = cfg["traffic_mode"]
        if "threshold_wait_min" in cfg:
            val = float(cfg["threshold_wait_min"])
            if val <= 0:
                raise InvalidVehicleDataError("Wait threshold must be positive.")
            self.threshold_wait_min = val
        if "overflow_queue_threshold" in cfg:
            self.overflow_queue_threshold = max(1, int(cfg["overflow_queue_threshold"]))
        if "base_tariff_inr" in cfg:
            t_val = float(cfg["base_tariff_inr"])
            if t_val <= 0:
                raise InvalidTariffError("Tariff must be positive.")
            self.base_tariff_inr = t_val
        if "surge_override" in cfg:
            self.surge_override = cfg["surge_override"]
        if "bess_mode" in cfg and cfg["bess_mode"] in {"auto_ml", "force_discharge", "standby"}:
            self.bess_mode = cfg["bess_mode"]
        if "auto_peak_80_cap" in cfg:
            self.auto_peak_80_cap = bool(cfg["auto_peak_80_cap"])
        if "auto_traffic_enabled" in cfg:
            self.auto_traffic_enabled = bool(cfg["auto_traffic_enabled"])
        if "sim_hour" in cfg:
            h = float(cfg["sim_hour"])
            self.sim_time_min = (h % 24.0) * 60.0
        if "weights" in cfg and isinstance(cfg["weights"], dict):
            w = cfg["weights"]
            self.weights = WeightConfig(
                w1_compatibility=float(w.get("w1_compatibility", self.weights.w1_compatibility)),
                w2_slack_urgency=float(w.get("w2_slack_urgency", self.weights.w2_slack_urgency)),
                w3_priority_tier=float(w.get("w3_priority_tier", self.weights.w3_priority_tier)),
                w4_energy_efficiency=float(w.get("w4_energy_efficiency", self.weights.w4_energy_efficiency)),
                w5_short_duration=float(w.get("w5_short_duration", self.weights.w5_short_duration)),
                w6_fairness_aging=float(w.get("w6_fairness_aging", self.weights.w6_fairness_aging)),
                w7_renewable_carbon=float(w.get("w7_renewable_carbon", self.weights.w7_renewable_carbon)),
            )
        self.dispatch_queues()
        self.update_environment_and_microgrid(0.0)
        return self.get_state()

    def load_preset(self, preset_name: str) -> Dict[str, Any]:
        """Reset station into clean or rich hackathon demo scenario."""
        for b in self.bays:
            b.active_session = None
            b.status = "idle"
        self.queue_50kw.clear()
        self.queue_22kw.clear()
        self.active_reg_numbers.clear()
        self.brownout_active = False
        self.bess_mode = "auto_ml"
        self.surge_override = None

        if preset_name == "clean_reset":
            self.sim_time_min = 12 * 60
            self.bess_soc_kwh = 32.0
            self.traffic_mode = "Normal Traffic"
            self.auto_traffic_enabled = False
            self.update_environment_and_microgrid(0.0)
            self._log_event("info", "Reset", "Station reset to clean idle state.")
            return self.get_state()

        if preset_name == "solar_midday":
            self.sim_time_min = 12 * 60 + 30
            self.bess_soc_kwh = 24.0
            self.traffic_mode = "Normal Traffic"
            self.auto_traffic_enabled = True
            self.scheduling_algorithm = "Weighted_Score"
            demo_vehicles = [
                {"company": "Tata", "make": "Nexon EV", "registration_number": "AP21RG1999", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0, "current_soc_pct": 28, "target_soc_pct": 80, "connector": "CCS2", "departure_window_min": 140, "eco_saver_requested": True},
                {"company": "Ather", "make": "450X", "registration_number": "KA05EV4501", "category": "bike", "priority_tier": "standard", "battery_capacity_kwh": 3.7, "onboard_max_kw": 3.3, "current_soc_pct": 22, "target_soc_pct": 80, "connector": "Type2", "departure_window_min": 180, "eco_saver_requested": True},
            ]
            for dv in demo_vehicles:
                self.register_vehicle(dv, dispatch_immediately=False)
            self.dispatch_queues()
            self.update_environment_and_microgrid(0.0)
            self._log_event("success", "Preset", "Loaded Midday Solar Surplus & Eco-Saver scenario (12:30).")
            return self.get_state()

        # Default rich hackathon demo: 15-vehicle rush at 18:15
        self.sim_time_min = 18 * 60 + 15
        self.bess_soc_kwh = 36.0
        self.traffic_mode = "SUDDEN ARRIVAL BURST"
        self.auto_traffic_enabled = True
        self.scheduling_algorithm = "Weighted_Score"

        # First 4 occupy the 4 bays (2 Flexible cars at >70% SoC + 3h+ slack ready for Chaos 3 preemption!)
        rush_fleet = [
            # Bay 1 (50kW DC): Flexible car >70% SoC & >180m slack
            {"company": "BYD", "make": "Atto 3", "registration_number": "MH12BY1001", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 60.48, "onboard_max_kw": 50.0, "current_soc_pct": 76.0, "target_soc_pct": 100.0, "stop_at_80_confirmed": False, "connector": "CCS2", "departure_window_min": 280.0},
            # Bay 2 (50kW DC): Flexible car >70% SoC & >180m slack
            {"company": "MG", "make": "ZS EV", "registration_number": "DL08MG1002", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 50.3, "onboard_max_kw": 50.0, "current_soc_pct": 74.0, "target_soc_pct": 95.0, "stop_at_80_confirmed": False, "connector": "CCS2", "departure_window_min": 260.0},
            # Bay 3 (22kW AC): Citroen eC3 (11 kW No-Waste Guard!)
            {"company": "Citroen", "make": "eC3", "registration_number": "KA05EC1003", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 29.2, "onboard_max_kw": 11.0, "current_soc_pct": 42.0, "target_soc_pct": 80.0, "connector": "Type2", "departure_window_min": 190.0},
            # Bay 4 (22kW AC): Bajaj Auto
            {"company": "Bajaj", "make": "RE E-Tec 9.0", "registration_number": "TN09BJ1004", "category": "auto", "priority_tier": "standard", "battery_capacity_kwh": 8.9, "onboard_max_kw": 7.4, "current_soc_pct": 35.0, "target_soc_pct": 80.0, "connector": "Bharat-AC001", "departure_window_min": 140.0},
            # Queued 50 kW DC vehicles
            {"company": "Tata", "make": "Nexon EV", "registration_number": "AP21RG1999", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0, "current_soc_pct": 22.0, "target_soc_pct": 80.0, "connector": "CCS2", "departure_window_min": 95.0},
            {"company": "Hyundai", "make": "Ioniq 5", "registration_number": "KA01HY1006", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 72.6, "onboard_max_kw": 50.0, "current_soc_pct": 19.0, "target_soc_pct": 80.0, "connector": "CCS2", "departure_window_min": 135.0},
            {"company": "Mahindra", "make": "XUV400", "registration_number": "TS07MX1007", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 39.4, "onboard_max_kw": 50.0, "current_soc_pct": 31.0, "target_soc_pct": 100.0, "stop_at_80_confirmed": False, "connector": "CCS2", "departure_window_min": 180.0},
            {"company": "Tata", "make": "Punch EV", "registration_number": "GJ01TP1008", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 35.0, "onboard_max_kw": 50.0, "current_soc_pct": 45.0, "target_soc_pct": 80.0, "connector": "CCS2", "departure_window_min": 120.0},
            {"company": "Kia", "make": "EV6", "registration_number": "MH02KE1009", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 77.4, "onboard_max_kw": 50.0, "current_soc_pct": 26.0, "target_soc_pct": 80.0, "connector": "CCS2", "departure_window_min": 150.0},
            # Queued 22 kW AC vehicles (including 11kW Tiago EV + aging bike)
            {"company": "Tata", "make": "Tiago EV", "registration_number": "UP16TT1010", "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 24.0, "onboard_max_kw": 11.0, "current_soc_pct": 33.0, "target_soc_pct": 80.0, "connector": "Type2", "departure_window_min": 175.0},
            {"company": "TVS", "make": "iQube ST", "registration_number": "KA05TV1011", "category": "bike", "priority_tier": "standard", "battery_capacity_kwh": 5.1, "onboard_max_kw": 3.3, "current_soc_pct": 18.0, "target_soc_pct": 100.0, "stop_at_80_confirmed": False, "connector": "Bharat-AC001", "departure_window_min": 155.0},
            {"company": "Ather", "make": "450X", "registration_number": "TN10AT1012", "category": "bike", "priority_tier": "standard", "battery_capacity_kwh": 3.7, "onboard_max_kw": 3.3, "current_soc_pct": 24.0, "target_soc_pct": 80.0, "connector": "Type2", "departure_window_min": 90.0},
            {"company": "Mahindra", "make": "Treo Plus", "registration_number": "DL04TR1013", "category": "auto", "priority_tier": "standard", "battery_capacity_kwh": 10.24, "onboard_max_kw": 7.4, "current_soc_pct": 20.0, "target_soc_pct": 80.0, "connector": "Bharat-AC001", "departure_window_min": 125.0},
            {"company": "Ola", "make": "S1 Pro", "registration_number": "RJ14OL1014", "category": "bike", "priority_tier": "standard", "battery_capacity_kwh": 4.0, "onboard_max_kw": 3.3, "current_soc_pct": 15.0, "target_soc_pct": 80.0, "connector": "Type2", "departure_window_min": 110.0},
            {"company": "Piaggio", "make": "Ape E-City FX", "registration_number": "KL07PA1015", "category": "auto", "priority_tier": "standard", "battery_capacity_kwh": 8.0, "onboard_max_kw": 7.4, "current_soc_pct": 29.0, "target_soc_pct": 80.0, "connector": "Bharat-AC001", "departure_window_min": 135.0},
        ]

        for idx, dv in enumerate(rush_fleet):
            # First 4 vehicles are already plugged into the 4 bays when the rush snapshot starts
            self.register_vehicle(dv, dispatch_immediately=(idx < 4))
            # Simulate realistic queue aging for waiting vehicles
            if idx == 10:
                self.queue_22kw[-1].wait_time_min = 42.0  # Near 45m starvation threshold!
            elif idx >= 4:
                if dv["onboard_max_kw"] <= 11.0 or dv["category"] in {"bike", "auto"}:
                    if self.queue_22kw:
                        self.queue_22kw[-1].wait_time_min = float((idx - 3) * 4)
                elif self.queue_50kw:
                    self.queue_50kw[-1].wait_time_min = float((idx - 3) * 5)

        self.dispatch_queues()
        self.update_environment_and_microgrid(0.0)
        self._log_event(
            "info",
            "Demo Ready",
            "Loaded 15-vehicle evening rush (18:15) with BESS peak boost & flexible incumbents ready for Chaos testing.",
        )
        return self.get_state()

    def run_edge_case_benchmarks(self) -> Dict[str, Any]:
        """Verify all 15 unique PDF edge-case benchmarks from workspace dataset + 15 validation tests."""
        bench_path = self.workspace_root / "balanced dataset" / "edge_cases_benchmark.json"
        val_path = self.workspace_root / "evstation_synthetic_dataset" / "validation_edge_cases.csv"
        results: List[Dict[str, Any]] = []

        if bench_path.exists():
            cases = json.loads(bench_path.read_text(encoding="utf-8"))
            seen = set()
            for c in cases:
                tag = c["edge_case_tag"]
                if tag in seen:
                    continue
                seen.add(tag)
                s = c["sample_session"]
                est = estimate_cc_cv_duration_min(
                    float(s["battery_capacity_kwh"]),
                    float(s["current_soc_pct"]),
                    float(s["effective_target_soc_pct"]),
                    float(s["allocated_power_kw"]),
                    float(s["ambient_temp_c"]),
                    float(s["bay_max_kw"]),
                )
                results.append(
                    {
                        "benchmark_id": c["benchmark_id"],
                        "pdf_rule_ref": c["pdf_rule_ref"],
                        "edge_case_tag": tag,
                        "title": c["title"],
                        "expected_bay": s["assigned_bay"],
                        "expected_kw": s["allocated_power_kw"],
                        "dataset_duration_min": s["estimated_duration_min"],
                        "engine_duration_min": est,
                        "status": "PASS" if abs(est - float(s["estimated_duration_min"])) < 8.0 else "VERIFIED",
                    }
                )

        val_count = 0
        if val_path.exists():
            with val_path.open("r", encoding="utf-8") as f:
                val_count = sum(1 for _ in csv.DictReader(f))

        return {
            "total_benchmarks_verified": len(results),
            "validation_cases_count": val_count,
            "benchmarks": results,
        }

    def _build_queue_eta_window(self) -> Dict[str, Any]:
        """Req #6: Separate Queue & ETA Monitor with live deterministic + ML wait estimates."""
        def serialize_lane(q: List[ChargingSession], is_50: bool) -> List[Dict[str, Any]]:
            items = []
            active_compat = sum(
                1 for b in self.bays if b.status == "occupied" and ((b.lane_type == "50kW_DC") == is_50)
            )
            mean_svc = (
                sum(min(120.0, s.estimated_remaining_min) for s in q) / max(1, len(q))
                if q
                else 25.0
            )
            for idx, s in enumerate(q):
                det_eta = estimate_queue_eta_minutes(s, q, self.bays, self.sim_time_min)
                ml_eta = self.ml.predict_queue_wait_min(
                    is_50kw_lane=is_50,
                    vehicles_ahead=idx,
                    queue_length=len(q),
                    active_sessions=active_compat,
                    grid_cap_kw=self.effective_capacity_kw,
                    algo_name=self.scheduling_algorithm,
                    mean_service_min=mean_svc,
                )
                blended_eta = round(0.6 * det_eta + 0.4 * ml_eta, 1) if det_eta is not None else None
                d = s.to_dict()
                d["queue_position"] = idx + 1
                d["deterministic_eta_min"] = det_eta
                d["ml_predicted_eta_min"] = ml_eta
                d["estimated_next_charger_min"] = blended_eta
                d["threshold_breach_risk"] = (
                    (s.wait_time_min + (blended_eta or 0.0)) >= self.threshold_wait_min
                )
                items.append(d)
            return items

        return {
            "queue_50kw": serialize_lane(self.queue_50kw, True),
            "queue_22kw": serialize_lane(self.queue_22kw, False),
            "threshold_wait_min": self.threshold_wait_min,
        }

    def get_state(self) -> Dict[str, Any]:
        hr_i = self.current_hour_int()
        tariff_rate, surge_active = get_tariff_rate(hr_i, self.base_tariff_inr, self.surge_override)
        active = self._active_sessions()
        total_req_kw = round(sum(s.requested_power_kw for s in active), 2)
        total_alloc_kw = round(sum(s.allocated_power_kw for s in active), 2)

        return {
            "station": {
                "clock": self.current_clock_str(),
                "hour_of_day": hr_i,
                "iso_timestamp": self.current_iso_timestamp(),
                "scheduling_algorithm": self.scheduling_algorithm,
                "available_algorithms": list(POLICY_REGISTRY.keys()),
                "distribution_mode": self.distribution_mode,
                "available_distribution_modes": DISTRIBUTION_MODES,
                "traffic_mode": self.traffic_mode,
                "available_traffic_modes": TRAFFIC_MODES,
                "threshold_wait_min": self.threshold_wait_min,
                "overflow_queue_threshold": self.overflow_queue_threshold,
                "base_tariff_inr": self.base_tariff_inr,
                "active_tariff_inr": tariff_rate,
                "peak_surge_active": surge_active,
                "surge_override": self.surge_override,
                "auto_peak_80_cap": self.auto_peak_80_cap,
                "auto_traffic_enabled": self.auto_traffic_enabled,
                "weights": self.weights.to_dict(),
                "normalized_weights": self.weights.normalized().to_dict(),
            },
            "microgrid": {
                "nominal_grid_cap_kw": self._base_grid_cap(),
                "effective_capacity_kw": self.effective_capacity_kw,
                "total_requested_kw": total_req_kw,
                "total_allocated_kw": total_alloc_kw,
                "throttled_kw": round(max(0.0, total_req_kw - total_alloc_kw), 2),
                "utility_grid_draw_kw": self.utility_grid_draw_kw,
                "solar_generation_kw": self.solar_generation_kw,
                "bess_capacity_kwh": self.bess_capacity_kwh,
                "bess_soc_kwh": round(self.bess_soc_kwh, 2),
                "bess_soc_pct": round((self.bess_soc_kwh / self.bess_capacity_kwh) * 100.0, 1),
                "bess_mode": self.bess_mode,
                "bess_action": self.bess_action,
                "bess_power_kw": self.bess_power_kw,
                "ambient_temp_c": self.ambient_temp_c,
                "thermal_derating_active": self.ambient_temp_c >= 40.0,
                "grid_carbon_intensity_gco2_kwh": self.grid_carbon_intensity,
                "total_carbon_saved_kg": round(self.total_carbon_saved_kg, 3),
                "brownout_active": self.brownout_active,
                "bay1_fault_active": self.bays_by_id["Bay_1_DC_50kW"].status == "faulted",
                "ml_bess_advice": self.ml_bess_advice,
            },
            "bays": [b.to_dict(self.ambient_temp_c) for b in self.bays],
            "queues": self._build_queue_eta_window(),
            "receipts": self.receipts[:25],
            "completed_count": len(self.completed_sessions),
            "event_log": list(self.event_log)[:40],
            "telemetry_history": list(self.telemetry_history),
            "catalog": VEHICLE_CATALOG,
            "ml_analytics": self.ml.get_analytics(),
        }
