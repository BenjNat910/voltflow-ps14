"""Charging physics, CC-CV tapering, thermal derating, MoP tariff, solar/carbon curves, and slack math."""

from __future__ import annotations

import math
from typing import Tuple

from backend.exceptions import InvalidTariffError, InvalidVehicleDataError

BASE_TARIFF_INR_PER_KWH = 12.0
PEAK_SURGE_MULTIPLIER = 1.2  # Req #20: +20% surge during peak hours (no discount applied)
PEAK_SURGE_HOURS = frozenset({18, 19, 20, 21})  # 18:00 - 21:59 evening thermal peak
SOLAR_HOURS = frozenset(range(9, 17))          # 09:00 - 16:59 midday solar window
THERMAL_WARN_TEMP_C = 35.0
THERMAL_DERATE_TEMP_C = 40.0
DC_THERMAL_DERATE_FACTOR = 0.88   # Req #33: 12% DC cut at >=40C
WARM_DERATE_FACTOR = 0.95         # 5% warm-weather cut at 35-39.9C
CV_TAPER_THRESHOLD_SOC = 80.0
CV_TAPER_SPEED_FACTOR = 0.5       # Req #18 & #33: 50% speed above 80% SoC


def validate_soc_pair(current_soc: float, target_soc: float) -> Tuple[float, float]:
    """Validate SoC boundaries (0-100) and ensure target >= current."""
    if not (0.0 <= current_soc <= 100.0):
        raise InvalidVehicleDataError(f"Current SoC {current_soc}% must be between 0% and 100%.")
    if not (0.0 <= target_soc <= 100.0):
        raise InvalidVehicleDataError(f"Target SoC {target_soc}% must be between 0% and 100%.")
    if target_soc < current_soc:
        raise InvalidVehicleDataError(
            f"Target SoC ({target_soc}%) cannot be below current SoC ({current_soc}%)."
        )
    return float(current_soc), float(target_soc)


def compute_cc_cv_energy_split(
    battery_capacity_kwh: float, current_soc: float, target_soc: float
) -> Tuple[float, float]:
    """Return immutable tuple (cc_kwh, cv_kwh) splitting energy below and above 80% SoC."""
    if battery_capacity_kwh <= 0.0:
        raise InvalidVehicleDataError("Battery capacity (kWh) must be positive.")
    validate_soc_pair(current_soc, target_soc)
    cc_delta = max(0.0, min(CV_TAPER_THRESHOLD_SOC, target_soc) - current_soc)
    cv_delta = max(0.0, target_soc - max(CV_TAPER_THRESHOLD_SOC, current_soc))
    cc_kwh = (cc_delta / 100.0) * battery_capacity_kwh
    cv_kwh = (cv_delta / 100.0) * battery_capacity_kwh
    return round(cc_kwh, 4), round(cv_kwh, 4)


def compute_thermal_factor(ambient_temp_c: float, bay_max_kw: float) -> float:
    """Return power derating factor for ambient temperature (>=40C reduces DC 50kW by 12%)."""
    if ambient_temp_c >= THERMAL_DERATE_TEMP_C and bay_max_kw >= 50.0:
        return DC_THERMAL_DERATE_FACTOR
    if ambient_temp_c >= THERMAL_WARN_TEMP_C:
        return WARM_DERATE_FACTOR
    return 1.0


def estimate_cc_cv_duration_min(
    battery_capacity_kwh: float,
    current_soc: float,
    target_soc: float,
    power_kw: float,
    ambient_temp_c: float,
    bay_max_kw: float,
) -> float:
    """Estimate non-linear charging duration (minutes) with CC-CV taper and thermal derating."""
    cc_kwh, cv_kwh = compute_cc_cv_energy_split(battery_capacity_kwh, current_soc, target_soc)
    if cc_kwh + cv_kwh <= 0.0:
        return 0.0
    if power_kw <= 0.0:
        return float("inf")
    thermal_factor = compute_thermal_factor(ambient_temp_c, bay_max_kw)
    effective_kw = max(0.1, min(power_kw, bay_max_kw) * thermal_factor)
    cc_hours = cc_kwh / effective_kw
    cv_hours = cv_kwh / max(0.05, effective_kw * CV_TAPER_SPEED_FACTOR)
    return round((cc_hours + cv_hours) * 60.0, 2)


def advance_soc_step(
    battery_capacity_kwh: float,
    current_soc: float,
    target_soc: float,
    allocated_kw: float,
    ambient_temp_c: float,
    bay_max_kw: float,
    dt_minutes: float,
) -> Tuple[float, float]:
    """Advance SoC over dt_minutes using CC-CV rates; return (new_soc_pct, energy_delivered_kwh)."""
    if allocated_kw <= 0.0 or dt_minutes <= 0.0 or current_soc >= target_soc:
        return current_soc, 0.0

    thermal_factor = compute_thermal_factor(ambient_temp_c, bay_max_kw)
    effective_kw = max(0.0, min(allocated_kw, bay_max_kw) * thermal_factor)
    if effective_kw <= 0.0:
        return current_soc, 0.0

    remaining_hours = dt_minutes / 60.0
    delivered_kwh = 0.0
    soc = current_soc

    # Phase 1: Constant-Current up to 80% SoC
    if soc < CV_TAPER_THRESHOLD_SOC and target_soc > soc:
        cc_target = min(CV_TAPER_THRESHOLD_SOC, target_soc)
        max_cc_kwh = ((cc_target - soc) / 100.0) * battery_capacity_kwh
        possible_cc_kwh = effective_kw * remaining_hours
        if possible_cc_kwh >= max_cc_kwh:
            delivered_kwh += max_cc_kwh
            remaining_hours -= max_cc_kwh / effective_kw
            soc = cc_target
        else:
            delivered_kwh += possible_cc_kwh
            soc += (possible_cc_kwh / battery_capacity_kwh) * 100.0
            remaining_hours = 0.0

    # Phase 2: Constant-Voltage above 80% SoC (50% speed cut)
    if remaining_hours > 1e-6 and soc < target_soc:
        cv_kw = max(0.05, effective_kw * CV_TAPER_SPEED_FACTOR)
        max_cv_kwh = ((target_soc - soc) / 100.0) * battery_capacity_kwh
        possible_cv_kwh = cv_kw * remaining_hours
        actual_cv_kwh = min(max_cv_kwh, possible_cv_kwh)
        delivered_kwh += actual_cv_kwh
        soc += (actual_cv_kwh / battery_capacity_kwh) * 100.0

    soc = min(target_soc, round(soc, 4))
    return soc, round(delivered_kwh, 5)


def calculate_slack_minutes(departure_remaining_min: float, required_charge_min: float) -> float:
    """Slack(v) = (t_departure - t_now) - t_required(v)."""
    if required_charge_min == float("inf"):
        return round(-999.0, 2)
    return round(departure_remaining_min - required_charge_min, 2)


def is_peak_surge_hour(hour_of_day: int, surge_override: bool | None = None) -> bool:
    """Return True during configured evening peak surge hours (18:00-21:59) or explicit override."""
    if surge_override is not None:
        return surge_override
    return int(hour_of_day) % 24 in PEAK_SURGE_HOURS


def get_tariff_rate(
    hour_of_day: int, base_rate: float = BASE_TARIFF_INR_PER_KWH, surge_override: bool | None = None
) -> Tuple[float, bool]:
    """Return (tariff_inr_per_kwh, peak_surge_active). Req #20: +20% surge in peak hours, no discount."""
    if base_rate <= 0.0:
        raise InvalidTariffError(f"Tariff rate must be positive, got {base_rate}.")
    surge = is_peak_surge_hour(hour_of_day, surge_override)
    rate = round(base_rate * (PEAK_SURGE_MULTIPLIER if surge else 1.0), 2)
    return rate, surge


def simulate_solar_generation_kw(hour_of_day: float) -> float:
    """Simulated 30 kW rooftop solar generation curve peaking between 11:00 and 15:00 (Req #31)."""
    h = hour_of_day % 24.0
    if h < 6.0 or h > 18.5:
        return 0.0
    # Smooth bell centered around 13:00 (peaks at ~30 kW between 11:00 and 15:00)
    raw = 30.0 * math.sin(math.pi * (h - 6.0) / 12.5)
    return round(max(0.0, raw), 2)


def simulate_ambient_temp_c(hour_of_day: float) -> float:
    """Simulated Indian urban station ambient temperature curve peaking ~41.5C at 14:30."""
    h = hour_of_day % 24.0
    temp = 33.5 + 8.0 * math.sin(math.pi * (h - 8.5) / 12.0)
    return round(max(24.0, min(44.5, temp)), 1)


def simulate_grid_carbon_intensity_gco2_kwh(hour_of_day: float, solar_kw: float) -> float:
    """Real-time grid emission intensity (gCO2/kWh): lowest in midday solar, highest evening thermal peak."""
    h = hour_of_day % 24.0
    base = 640.0
    if 18.0 <= h < 22.0:
        base = 735.0
    elif 9.0 <= h <= 16.0:
        base = 560.0
    intensity = max(180.0, base - solar_kw * 9.5)
    return round(intensity, 1)


def compute_carbon_saved_kg(
    energy_delivered_kwh: float,
    solar_share_ratio: float,
    bess_share_ratio: float,
    grid_intensity_gco2_kwh: float,
    eco_saver_granted: bool = False,
) -> float:
    """Estimate kg CO2 saved compared to unshifted thermal-peak baseline (740 gCO2/kWh)."""
    baseline_intensity = 740.0
    effective_intensity = grid_intensity_gco2_kwh * max(0.0, 1.0 - 0.85 * solar_share_ratio - 0.55 * bess_share_ratio)
    saved_g = max(0.0, (baseline_intensity - effective_intensity) * energy_delivered_kwh)
    if eco_saver_granted:
        saved_g += energy_delivered_kwh * 35.0
    return round(saved_g / 1000.0, 3)
