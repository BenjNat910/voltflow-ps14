"""OOP Domain Models for PS14 EV Charging Station Management using Inheritance & Polymorphism."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
import json
import re
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from backend.exceptions import IncompatibleConnectorError, InvalidVehicleDataError
from backend.physics import compute_cc_cv_energy_split, compute_thermal_factor, estimate_cc_cv_duration_min, validate_soc_pair

VALID_CONNECTORS: FrozenSet[str] = frozenset({"CCS2", "Type2", "Bharat-AC001"})
PRIORITY_TIERS: FrozenSet[str] = frozenset({"standard", "police", "ambulance", "urgent_walkin"})
REG_NUMBER_PATTERN = re.compile(r"^[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{1,4}$")

# Catalog extracted from workspace training datasets
VEHICLE_CATALOG: List[Dict[str, Any]] = [
    {"category": "car", "vehicle_id": "Tata Nexon EV", "company": "Tata", "make": "Nexon EV", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "car", "vehicle_id": "Tata Punch EV", "company": "Tata", "make": "Punch EV", "battery_capacity_kwh": 35.0, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "car", "vehicle_id": "Tata Tiago EV", "company": "Tata", "make": "Tiago EV", "battery_capacity_kwh": 24.0, "onboard_max_kw": 11.0, "connector": "Type2"},
    {"category": "car", "vehicle_id": "Mahindra XUV400", "company": "Mahindra", "make": "XUV400", "battery_capacity_kwh": 39.4, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "car", "vehicle_id": "MG ZS EV", "company": "MG", "make": "ZS EV", "battery_capacity_kwh": 50.3, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "car", "vehicle_id": "MG Comet EV", "company": "MG", "make": "Comet EV", "battery_capacity_kwh": 17.3, "onboard_max_kw": 7.4, "connector": "Type2"},
    {"category": "car", "vehicle_id": "Citroen eC3", "company": "Citroen", "make": "eC3", "battery_capacity_kwh": 29.2, "onboard_max_kw": 11.0, "connector": "Type2"},
    {"category": "car", "vehicle_id": "BYD Atto 3", "company": "BYD", "make": "Atto 3", "battery_capacity_kwh": 60.48, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "car", "vehicle_id": "Hyundai Ioniq 5", "company": "Hyundai", "make": "Ioniq 5", "battery_capacity_kwh": 72.6, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "car", "vehicle_id": "Kia EV6", "company": "Kia", "make": "EV6", "battery_capacity_kwh": 77.4, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "bike", "vehicle_id": "Ather 450X", "company": "Ather", "make": "450X", "battery_capacity_kwh": 3.7, "onboard_max_kw": 3.3, "connector": "Type2"},
    {"category": "bike", "vehicle_id": "Ola S1 Pro", "company": "Ola", "make": "S1 Pro", "battery_capacity_kwh": 4.0, "onboard_max_kw": 3.3, "connector": "Type2"},
    {"category": "bike", "vehicle_id": "Bajaj Chetak Premium", "company": "Bajaj", "make": "Chetak Premium", "battery_capacity_kwh": 3.2, "onboard_max_kw": 3.3, "connector": "Bharat-AC001"},
    {"category": "bike", "vehicle_id": "TVS iQube ST", "company": "TVS", "make": "iQube ST", "battery_capacity_kwh": 5.1, "onboard_max_kw": 3.3, "connector": "Bharat-AC001"},
    {"category": "bike", "vehicle_id": "Ultraviolette F77 Mach 2", "company": "Ultraviolette", "make": "F77 Mach 2", "battery_capacity_kwh": 10.3, "onboard_max_kw": 7.4, "connector": "Type2"},
    {"category": "auto", "vehicle_id": "Mahindra Treo Plus", "company": "Mahindra", "make": "Treo Plus", "battery_capacity_kwh": 10.24, "onboard_max_kw": 7.4, "connector": "Bharat-AC001"},
    {"category": "auto", "vehicle_id": "Bajaj RE E-Tec 9.0", "company": "Bajaj", "make": "RE E-Tec 9.0", "battery_capacity_kwh": 8.9, "onboard_max_kw": 7.4, "connector": "Bharat-AC001"},
    {"category": "auto", "vehicle_id": "Piaggio Ape E-City FX", "company": "Piaggio", "make": "Ape E-City FX", "battery_capacity_kwh": 8.0, "onboard_max_kw": 7.4, "connector": "Bharat-AC001"},
    {"category": "emergency", "vehicle_id": "Force Traveller Ambulance EV", "company": "Force", "make": "Traveller Ambulance EV", "battery_capacity_kwh": 66.0, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "emergency", "vehicle_id": "Mahindra XUV400 Patrol", "company": "Mahindra", "make": "XUV400 Patrol", "battery_capacity_kwh": 39.4, "onboard_max_kw": 50.0, "connector": "CCS2"},
    {"category": "emergency", "vehicle_id": "Tata Tigor EV Interceptor", "company": "Tata", "make": "Tigor EV Interceptor", "battery_capacity_kwh": 26.0, "onboard_max_kw": 50.0, "connector": "CCS2"},
]


@dataclass
class Vehicle(ABC):
    """Abstract base EV class demonstrating inheritance, polymorphism, and JSON persistence (Req #11)."""

    company: str
    make: str
    registration_number: str
    battery_capacity_kwh: float
    onboard_max_kw: float
    current_soc_pct: float
    target_soc_pct: float
    connector: str = "CCS2"
    priority_tier: str = "standard"
    departure_window_min: float = 120.0
    arrival_sim_min: float = 0.0
    eco_saver_requested: bool = False
    eco_saver_granted: bool = False
    stop_at_80_confirmed: Optional[bool] = None
    vehicle_id: str = ""
    category: str = "car"
    effective_target_soc_pct: float = 0.0
    arrival_timestamp: str = ""
    departure_timestamp: str = ""

    def __post_init__(self) -> None:
        self.company = str(self.company).strip()
        self.make = str(self.make).strip()
        self.registration_number = str(self.registration_number).strip().upper()
        if not self.vehicle_id:
            self.vehicle_id = f"{self.company} {self.make}".strip()
        if not self.company or not self.make:
            raise InvalidVehicleDataError("Both company and make must be provided.")
        if not self.registration_number or len(self.registration_number) < 5:
            raise InvalidVehicleDataError("Registration number is invalid or too short (e.g. AP21RG1999).")
        if self.battery_capacity_kwh <= 0.0:
            raise InvalidVehicleDataError("Battery capacity must be > 0 kWh.")
        if self.onboard_max_kw <= 0.0:
            raise InvalidVehicleDataError("Onboard max power must be > 0 kW.")
        if self.connector not in VALID_CONNECTORS:
            raise IncompatibleConnectorError(
                f"Unsupported connector '{self.connector}'. Supported: {sorted(VALID_CONNECTORS)}."
            )
        if self.priority_tier not in PRIORITY_TIERS:
            raise InvalidVehicleDataError(f"Invalid priority tier '{self.priority_tier}'.")
        if self.departure_window_min <= 0.0:
            raise InvalidVehicleDataError("Departure deadline must be after arrival time (> 0 min).")
        validate_soc_pair(self.current_soc_pct, self.target_soc_pct)
        if self.effective_target_soc_pct <= 0.0:
            self.effective_target_soc_pct = float(self.target_soc_pct)

    @abstractmethod
    def preferred_bay_type(self) -> str:
        """Return preferred lane ('50kW_DC' or '22kW_AC')."""

    @abstractmethod
    def priority_weight(self) -> float:
        """Return polymorphic priority weight multiplier."""

    @abstractmethod
    def is_eligible_for_22kw_lane(self) -> bool:
        """Return True if this vehicle class normally belongs to 22 kW AC bays."""

    def supports_fast_dc_overflow(self) -> bool:
        """Return True if vehicle can use a 50 kW bay (either primary or overflow capped at onboard_max_kw)."""
        return self.connector in {"CCS2", "Type2", "Bharat-AC001"}

    def energy_required_kwh(self) -> float:
        cc_kwh, cv_kwh = compute_cc_cv_energy_split(
            self.battery_capacity_kwh, self.current_soc_pct, self.effective_target_soc_pct
        )
        return round(cc_kwh + cv_kwh, 3)

    def requested_power_kw(self, eco_active: bool = False) -> float:
        """Return desired charging draw in kW; Eco-Saver minimizes draw to preserve battery health (Req #29)."""
        base = float(self.onboard_max_kw)
        if eco_active:
            # Lowest feasible rate: min(E_req / 2h, max(1.0, 10% capacity))
            eco_floor = max(1.5, round(self.battery_capacity_kwh * 0.12, 2))
            return round(min(base, eco_floor), 2)
        return round(base, 2)

    def is_urgent_tier(self) -> bool:
        return self.priority_tier in {"ambulance", "police", "urgent_walkin"}

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["class_name"] = self.__class__.__name__
        data["preferred_bay_type"] = self.preferred_bay_type()
        data["energy_required_kwh"] = self.energy_required_kwh()
        return data

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)


@dataclass
class ElectricCar(Vehicle):
    """4-wheeler EV car: prefers 50 kW DC fast bay unless onboard <= 11 kW (No-Waste Rule #13)."""

    category: str = "car"

    def preferred_bay_type(self) -> str:
        if self.onboard_max_kw <= 11.0:
            return "22kW_AC"
        return "50kW_DC"

    def priority_weight(self) -> float:
        if self.priority_tier == "urgent_walkin":
            return 0.90
        return 0.25

    def is_eligible_for_22kw_lane(self) -> bool:
        return self.onboard_max_kw <= 22.0


@dataclass
class ElectricBike(Vehicle):
    """2-wheeler EV scooter/motorcycle: belongs to 22 kW AC lane."""

    category: str = "bike"

    def preferred_bay_type(self) -> str:
        return "22kW_AC"

    def priority_weight(self) -> float:
        return 0.75 if self.priority_tier == "urgent_walkin" else 0.22

    def is_eligible_for_22kw_lane(self) -> bool:
        return True


@dataclass
class ElectricAuto(Vehicle):
    """3-wheeler e-rickshaw / EV auto: belongs to 22 kW AC lane."""

    category: str = "auto"

    def preferred_bay_type(self) -> str:
        return "22kW_AC"

    def priority_weight(self) -> float:
        return 0.78 if self.priority_tier == "urgent_walkin" else 0.28

    def is_eligible_for_22kw_lane(self) -> bool:
        return True


@dataclass
class EmergencyVehicle(Vehicle):
    """Ambulance / Police interceptor EV: highest priority & urgent grid power lock (Req #14, #16, #17)."""

    category: str = "emergency"

    def __post_init__(self) -> None:
        if self.priority_tier == "standard":
            self.priority_tier = "police"
        super().__post_init__()

    def preferred_bay_type(self) -> str:
        return "50kW_DC"

    def priority_weight(self) -> float:
        if self.priority_tier == "ambulance":
            return 1.00
        if self.priority_tier == "police":
            return 0.95
        return 0.90

    def is_eligible_for_22kw_lane(self) -> bool:
        return self.onboard_max_kw <= 22.0


def create_vehicle(payload: Dict[str, Any]) -> Vehicle:
    """Polymorphic factory returning the proper Vehicle subclass based on category and priority_tier."""
    cat = str(payload.get("category", "car")).strip().lower()
    tier = str(payload.get("priority_tier", "standard")).strip().lower()
    if cat == "rikshaw":
        cat = "auto"

    cls_map = {
        "car": ElectricCar,
        "bike": ElectricBike,
        "auto": ElectricAuto,
        "emergency": EmergencyVehicle,
    }
    if tier in {"ambulance", "police"}:
        cls = EmergencyVehicle
        cat = "emergency"
    elif cat in cls_map:
        cls = cls_map[cat]
    else:
        raise InvalidVehicleDataError(f"Unknown vehicle category '{cat}'. Use car, bike, auto, or emergency.")

    return cls(
        vehicle_id=str(payload.get("vehicle_id") or "").strip(),
        company=payload.get("company", ""),
        make=payload.get("make", ""),
        registration_number=payload.get("registration_number", ""),
        category=cat,
        priority_tier=tier,
        battery_capacity_kwh=float(payload.get("battery_capacity_kwh", 0.0)),
        onboard_max_kw=float(payload.get("onboard_max_kw", 0.0)),
        current_soc_pct=float(payload.get("current_soc_pct", 0.0)),
        target_soc_pct=float(payload.get("target_soc_pct", 80.0)),
        effective_target_soc_pct=float(payload.get("effective_target_soc_pct") or payload.get("target_soc_pct", 80.0)),
        connector=str(payload.get("connector", "CCS2")).strip(),
        departure_window_min=float(payload.get("departure_window_min", 120.0)),
        arrival_sim_min=float(payload.get("arrival_sim_min", 0.0)),
        eco_saver_requested=bool(payload.get("eco_saver_requested", False)),
        eco_saver_granted=bool(payload.get("eco_saver_granted", False)),
        stop_at_80_confirmed=payload.get("stop_at_80_confirmed"),
        arrival_timestamp=str(payload.get("arrival_timestamp", "")),
        departure_timestamp=str(payload.get("departure_timestamp", "")),
    )


@dataclass
class ChargingSession:
    """Represents a live or queued charging request and its telemetry/billing state."""

    session_id: str
    vehicle: Vehicle
    arrival_order: int
    arrival_sim_min: float
    departure_sim_min: float
    status: str = "queued"  # queued | charging | preempted | completed | rejected
    assigned_bay_id: Optional[str] = None
    requested_power_kw: float = 0.0
    allocated_power_kw: float = 0.0
    effective_power_kw: float = 0.0
    energy_delivered_kwh: float = 0.0
    energy_cc_kwh: float = 0.0
    energy_cv_kwh: float = 0.0
    total_cost_inr: float = 0.0
    tariff_rate_inr_per_kwh: float = 12.0
    peak_surge_active: bool = False
    wait_time_min: float = 0.0
    charging_elapsed_min: float = 0.0
    estimated_remaining_min: float = 0.0
    slack_min: float = 0.0
    session_flexibility: str = "Flexible"  # Urgent | Flexible
    aging_boost_applied: bool = False
    no_waste_guard_applied: bool = False
    overflow_22_to_50: bool = False
    preempted_count: int = 0
    preempted_other_session: bool = False
    thermal_derated: bool = False
    cc_cv_tapered: bool = False
    weighted_score_a_vc: float = 0.0
    score_breakdown: Dict[str, float] = field(default_factory=dict)
    solar_energy_kwh: float = 0.0
    bess_energy_kwh: float = 0.0
    carbon_saved_kg: float = 0.0
    decision_rationale: str = ""
    edge_case_tags: List[str] = field(default_factory=list)
    completed_sim_min: Optional[float] = None

    def departure_remaining_min(self, now_sim_min: float) -> float:
        return round(self.departure_sim_min - now_sim_min, 2)

    def refresh_estimates(
        self, now_sim_min: float, ambient_temp_c: float, bay_max_kw: float = 50.0, nominal_power_kw: Optional[float] = None
    ) -> None:
        p = nominal_power_kw if nominal_power_kw is not None else max(self.allocated_power_kw, self.requested_power_kw, 1.0)
        p = min(p, bay_max_kw, self.vehicle.onboard_max_kw)
        self.estimated_remaining_min = estimate_cc_cv_duration_min(
            self.vehicle.battery_capacity_kwh,
            self.vehicle.current_soc_pct,
            self.vehicle.effective_target_soc_pct,
            p,
            ambient_temp_c,
            bay_max_kw,
        )
        self.slack_min = round(self.departure_remaining_min(now_sim_min) - self.estimated_remaining_min, 2)
        self.thermal_derated = ambient_temp_c >= 35.0 and (bay_max_kw >= 50.0 or ambient_temp_c >= 35.0)
        self.cc_cv_tapered = self.vehicle.effective_target_soc_pct > 80.0

    def is_urgent(self, now_sim_min: float) -> bool:
        return (
            self.vehicle.is_urgent_tier()
            or self.slack_min <= 10.0
            or self.departure_remaining_min(now_sim_min) <= 40.0
        )

    def is_flexible_preemptable(self, now_sim_min: float) -> bool:
        """Req #14: Flexible session with >= 70% SoC and >= 180 min slack."""
        return (
            self.session_flexibility == "Flexible"
            and not self.vehicle.is_urgent_tier()
            and self.vehicle.current_soc_pct >= 70.0
            and self.slack_min >= 180.0
        )

    def to_receipt(self, grid_intensity_gco2_kwh: float) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "vehicle_id": self.vehicle.vehicle_id,
            "registration_number": self.vehicle.registration_number,
            "category": self.vehicle.category,
            "priority_tier": self.vehicle.priority_tier,
            "assigned_bay_id": self.assigned_bay_id,
            "start_soc_pct": round(self.vehicle.current_soc_pct, 1),
            "target_soc_pct": round(self.vehicle.effective_target_soc_pct, 1),
            "energy_delivered_kwh": round(self.energy_delivered_kwh, 3),
            "cc_kwh": round(self.energy_cc_kwh, 3),
            "cv_kwh": round(self.energy_cv_kwh, 3),
            "tariff_rate_inr_per_kwh": self.tariff_rate_inr_per_kwh,
            "peak_surge_active": self.peak_surge_active,
            "total_cost_inr": round(self.total_cost_inr, 2),
            "wait_time_min": round(self.wait_time_min, 1),
            "charging_duration_min": round(self.charging_elapsed_min, 1),
            "eco_saver_granted": self.vehicle.eco_saver_granted,
            "carbon_saved_kg": round(self.carbon_saved_kg, 3),
            "grid_intensity_gco2_kwh": grid_intensity_gco2_kwh,
            "badge_text": f"Carbon Saved: {round(self.carbon_saved_kg, 3)} kg CO2",
            "edge_case_tags": list(self.edge_case_tags),
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "vehicle": self.vehicle.to_dict(),
            "status": self.status,
            "assigned_bay_id": self.assigned_bay_id,
            "requested_power_kw": round(self.requested_power_kw, 2),
            "allocated_power_kw": round(self.allocated_power_kw, 2),
            "effective_power_kw": round(self.effective_power_kw, 2),
            "energy_delivered_kwh": round(self.energy_delivered_kwh, 3),
            "total_cost_inr": round(self.total_cost_inr, 2),
            "tariff_rate_inr_per_kwh": self.tariff_rate_inr_per_kwh,
            "peak_surge_active": self.peak_surge_active,
            "wait_time_min": round(self.wait_time_min, 2),
            "charging_elapsed_min": round(self.charging_elapsed_min, 2),
            "estimated_remaining_min": round(self.estimated_remaining_min, 2),
            "slack_min": round(self.slack_min, 2),
            "session_flexibility": self.session_flexibility,
            "aging_boost_applied": self.aging_boost_applied,
            "no_waste_guard_applied": self.no_waste_guard_applied,
            "overflow_22_to_50": self.overflow_22_to_50,
            "preempted_count": self.preempted_count,
            "preempted_other_session": self.preempted_other_session,
            "thermal_derated": self.thermal_derated,
            "cc_cv_tapered": self.cc_cv_tapered,
            "weighted_score_a_vc": round(self.weighted_score_a_vc, 4),
            "score_breakdown": self.score_breakdown,
            "carbon_saved_kg": round(self.carbon_saved_kg, 3),
            "decision_rationale": self.decision_rationale,
            "edge_case_tags": list(self.edge_case_tags),
        }


@dataclass
class ChargingBay(ABC):
    """Abstract charging bay demonstrating polymorphic capability & connector specs (Req #1)."""

    bay_id: str
    lane_type: str
    max_power_kw: float
    supported_connectors: Set[str]
    status: str = "idle"  # idle | occupied | faulted
    active_session: Optional[ChargingSession] = None
    total_energy_kwh: float = 0.0
    sessions_served: int = 0

    def specs_tuple(self) -> Tuple[str, str, float]:
        """Immutable tuple specification (bay_id, lane_type, max_power_kw)."""
        return (self.bay_id, self.lane_type, self.max_power_kw)

    @abstractmethod
    def can_accept(self, vehicle: Vehicle, allow_overflow: bool = False) -> bool:
        """Return True if this bay can physically and policy-wise serve the vehicle."""

    def effective_power_kw(self, allocated_kw: float, ambient_temp_c: float) -> float:
        factor = compute_thermal_factor(ambient_temp_c, self.max_power_kw)
        return round(min(allocated_kw, self.max_power_kw) * factor, 2)

    def assign(self, session: ChargingSession) -> None:
        self.active_session = session
        self.status = "occupied"
        session.assigned_bay_id = self.bay_id
        session.status = "charging"

    def release(self) -> Optional[ChargingSession]:
        sess = self.active_session
        self.active_session = None
        if self.status != "faulted":
            self.status = "idle"
        return sess

    def set_fault(self, faulted: bool) -> Optional[ChargingSession]:
        displaced = self.active_session
        self.active_session = None
        self.status = "faulted" if faulted else "idle"
        return displaced

    def to_dict(self, ambient_temp_c: float = 30.0) -> Dict[str, Any]:
        return {
            "bay_id": self.bay_id,
            "bay_class": self.__class__.__name__,
            "lane_type": self.lane_type,
            "max_power_kw": self.max_power_kw,
            "supported_connectors": sorted(self.supported_connectors),
            "status": self.status,
            "thermal_derate_factor": compute_thermal_factor(ambient_temp_c, self.max_power_kw),
            "total_energy_kwh": round(self.total_energy_kwh, 3),
            "sessions_served": self.sessions_served,
            "active_session": self.active_session.to_dict() if self.active_session else None,
        }


@dataclass
class DCFastBay50kW(ChargingBay):
    """50 kW DC Fast Bay primarily for EV cars and emergency EVs (supports 22kW overflow)."""

    def __init__(self, bay_id: str) -> None:
        super().__init__(
            bay_id=bay_id,
            lane_type="50kW_DC",
            max_power_kw=50.0,
            supported_connectors={"CCS2", "Type2", "Bharat-AC001"},
        )

    def can_accept(self, vehicle: Vehicle, allow_overflow: bool = False) -> bool:
        if self.status != "idle":
            return False
        if vehicle.connector not in self.supported_connectors:
            return False
        if vehicle.category in {"car", "emergency"}:
            return True
        return allow_overflow


@dataclass
class ACStandardBay22kW(ChargingBay):
    """22 kW AC Bay for bikes, autos, and <=11 kW onboard EVs (No-Waste Guard Rule #13)."""

    def __init__(self, bay_id: str) -> None:
        super().__init__(
            bay_id=bay_id,
            lane_type="22kW_AC",
            max_power_kw=22.0,
            supported_connectors={"Type2", "Bharat-AC001", "CCS2"},
        )

    def can_accept(self, vehicle: Vehicle, allow_overflow: bool = False) -> bool:
        if self.status != "idle":
            return False
        if vehicle.connector not in self.supported_connectors:
            return False
        return vehicle.is_eligible_for_22kw_lane() or vehicle.onboard_max_kw <= 22.0
