"""Scheduling policies, weighted scoring A(v,c), preemption, overflow, and grid throttling."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from backend.models import ChargingBay, ChargingSession
from backend.physics import compute_thermal_factor


@dataclass
class WeightConfig:
    """Weights w1..w7 for A(v,c) = w1*C + w2*S + w3*U + w4*E + w5*T + w6*F + w7*R (Req #24)."""

    w1_compatibility: float = 0.16
    w2_slack_urgency: float = 0.20
    w3_priority_tier: float = 0.22
    w4_energy_efficiency: float = 0.10
    w5_short_duration: float = 0.12
    w6_fairness_aging: float = 0.14
    w7_renewable_carbon: float = 0.06

    def normalized(self) -> "WeightConfig":
        total = (
            self.w1_compatibility
            + self.w2_slack_urgency
            + self.w3_priority_tier
            + self.w4_energy_efficiency
            + self.w5_short_duration
            + self.w6_fairness_aging
            + self.w7_renewable_carbon
        )
        if total <= 1e-6:
            return WeightConfig()
        return WeightConfig(
            w1_compatibility=self.w1_compatibility / total,
            w2_slack_urgency=self.w2_slack_urgency / total,
            w3_priority_tier=self.w3_priority_tier / total,
            w4_energy_efficiency=self.w4_energy_efficiency / total,
            w5_short_duration=self.w5_short_duration / total,
            w6_fairness_aging=self.w6_fairness_aging / total,
            w7_renewable_carbon=self.w7_renewable_carbon / total,
        )

    def to_dict(self) -> Dict[str, float]:
        return {
            "w1_compatibility": round(self.w1_compatibility, 4),
            "w2_slack_urgency": round(self.w2_slack_urgency, 4),
            "w3_priority_tier": round(self.w3_priority_tier, 4),
            "w4_energy_efficiency": round(self.w4_energy_efficiency, 4),
            "w5_short_duration": round(self.w5_short_duration, 4),
            "w6_fairness_aging": round(self.w6_fairness_aging, 4),
            "w7_renewable_carbon": round(self.w7_renewable_carbon, 4),
        }


def compute_weighted_score(
    session: ChargingSession,
    bay: Optional[ChargingBay],
    weights: WeightConfig,
    threshold_wait_min: float,
    solar_kw: float,
    grid_intensity_gco2: float,
    now_sim_min: float,
) -> Tuple[float, Dict[str, float]]:
    """Compute A(v,c) = w1*C + w2*S + w3*U + w4*E + w5*T + w6*F + w7*R and breakdown."""
    w = weights.normalized()
    v = session.vehicle

    # C: Compatibility & No-Waste Fit [0..1]
    if bay is None:
        c_score = 0.8
    elif v.preferred_bay_type() == bay.lane_type:
        c_score = 1.0
    elif bay.lane_type == "50kW_DC" and v.onboard_max_kw <= 11.0:
        c_score = 0.35  # Penalize wasting fast bay on <=11 kW onboard
    else:
        c_score = 0.70

    # S: Slack Urgency [0..1] (lower or negative slack -> higher urgency)
    slack = session.slack_min
    if slack <= 0:
        s_score = 1.0
    elif slack <= 10:
        s_score = 0.95
    elif slack <= 30:
        s_score = 0.80
    else:
        s_score = max(0.05, 1.0 - min(slack, 360.0) / 360.0)

    # U: Priority & Emergency Tier [0..1]
    u_score = v.priority_weight()
    if session.is_urgent(now_sim_min):
        u_score = max(u_score, 0.88)

    # E: Energy Efficiency / CC-CV & Eco Fit [0..1]
    if v.eco_saver_granted:
        e_score = 0.95
    elif v.effective_target_soc_pct <= 80.0:
        e_score = 0.85
    else:
        e_score = 0.45  # Penalize >80% CV taper tie-up slightly during rush

    # T: Shortest Duration / Throughput [0..1]
    dur = max(5.0, session.estimated_remaining_min)
    t_score = max(0.05, min(1.0, 1.0 - (dur / 180.0)))

    # F: Fairness & Starvation Aging [0..1]
    wait_ratio = session.wait_time_min / max(1.0, threshold_wait_min)
    if wait_ratio >= 1.0:
        f_score = 1.0
    else:
        f_score = round(min(0.95, wait_ratio ** 1.3), 4)

    # R: Renewable / Carbon Alignment [0..1]
    solar_norm = min(1.0, solar_kw / 30.0)
    clean_grid = max(0.0, 1.0 - (grid_intensity_gco2 - 180.0) / 600.0)
    r_score = round(0.6 * solar_norm + 0.4 * clean_grid, 4)

    score = (
        w.w1_compatibility * c_score
        + w.w2_slack_urgency * s_score
        + w.w3_priority_tier * u_score
        + w.w4_energy_efficiency * e_score
        + w.w5_short_duration * t_score
        + w.w6_fairness_aging * f_score
        + w.w7_renewable_carbon * r_score
    )
    breakdown = {
        "C_compatibility": round(c_score, 3),
        "S_slack_urgency": round(s_score, 3),
        "U_priority": round(u_score, 3),
        "E_efficiency": round(e_score, 3),
        "T_short_duration": round(t_score, 3),
        "F_fairness_aging": round(f_score, 3),
        "R_renewable": round(r_score, 3),
    }
    return round(score, 4), breakdown


class SchedulingPolicy(ABC):
    """Polymorphic base class for station queue scheduling algorithms (Req #10, #17, #23)."""

    name: str = "Base"

    @abstractmethod
    def rank_key(
        self,
        session: ChargingSession,
        bay: Optional[ChargingBay],
        weights: WeightConfig,
        threshold_wait_min: float,
        solar_kw: float,
        grid_intensity_gco2: float,
        now_sim_min: float,
    ) -> Tuple:
        """Return sortable tuple key (smaller value = higher dispatch priority)."""


class FCFSPolicy(SchedulingPolicy):
    name = "FCFS"

    def rank_key(self, session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min):
        score, breakdown = compute_weighted_score(
            session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min
        )
        session.weighted_score_a_vc = score
        session.score_breakdown = breakdown
        # Pure FCFS arrival order (still mark aging flag for visibility)
        return (0, session.arrival_sim_min, session.arrival_order)


class PriorityPolicy(SchedulingPolicy):
    name = "Priority"

    def rank_key(self, session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min):
        score, breakdown = compute_weighted_score(
            session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min
        )
        session.weighted_score_a_vc = score
        session.score_breakdown = breakdown
        starving = 0 if session.wait_time_min >= threshold_wait_min else 1
        urgent = 0 if session.is_urgent(now_sim_min) else 1
        return (urgent, starving, -session.vehicle.priority_weight(), session.slack_min, session.arrival_order)


class DynamicSJFPolicy(SchedulingPolicy):
    """Shortest Job First with Starvation & Aging Threshold Guard (Req #9, #12, #17)."""

    name = "Dynamic_SJF"

    def rank_key(self, session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min):
        score, breakdown = compute_weighted_score(
            session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min
        )
        session.weighted_score_a_vc = score
        session.score_breakdown = breakdown
        starving = 0 if session.wait_time_min >= threshold_wait_min else 1
        urgent = 0 if session.vehicle.is_urgent_tier() else 1
        # Effective duration decreases as wait ages
        aged_duration = max(1.0, session.estimated_remaining_min - session.wait_time_min * 0.5)
        return (urgent, starving, aged_duration, session.arrival_order)


class EDFFCPolicy(SchedulingPolicy):
    """Earliest Deadline First + Feasibility Check (Req #14, #34 Chaos 3)."""

    name = "EDF_FC"

    def rank_key(self, session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min):
        score, breakdown = compute_weighted_score(
            session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min
        )
        session.weighted_score_a_vc = score
        session.score_breakdown = breakdown
        starving = 0 if session.wait_time_min >= threshold_wait_min else 1
        tier_rank = 0 if session.vehicle.is_urgent_tier() else (1 if session.slack_min <= 10.0 else 2)
        return (tier_rank, starving, session.slack_min, session.departure_sim_min, session.arrival_order)


class WeightedScorePolicy(SchedulingPolicy):
    """Unified multi-criteria A(v,c) operator-weighted policy (Req #23, #24)."""

    name = "Weighted_Score"

    def rank_key(self, session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min):
        score, breakdown = compute_weighted_score(
            session, bay, weights, threshold_wait_min, solar_kw, grid_intensity_gco2, now_sim_min
        )
        # Starvation guard bonus ensures no indefinite wait
        if session.wait_time_min >= threshold_wait_min:
            score = round(min(1.25, score + 0.30), 4)
            session.aging_boost_applied = True
        session.weighted_score_a_vc = score
        session.score_breakdown = breakdown
        urgent = 0 if session.vehicle.is_urgent_tier() else 1
        return (urgent, -score, session.arrival_order)


POLICY_REGISTRY: Dict[str, SchedulingPolicy] = {
    "FCFS": FCFSPolicy(),
    "Priority": PriorityPolicy(),
    "Dynamic_SJF": DynamicSJFPolicy(),
    "EDF_FC": EDFFCPolicy(),
    "Weighted_Score": WeightedScorePolicy(),
}


def allocate_grid_power(
    active_sessions: List[ChargingSession],
    bays_by_id: Dict[str, ChargingBay],
    effective_capacity_kw: float,
    ambient_temp_c: float,
    now_sim_min: float,
    distribution_mode: str = "Proportional_Flexible_Throttle",
) -> Dict[str, float]:
    """
    Req #15 & #16:
    - If P_demand <= P_cap: every charger delivers full requested power.
    - If P_demand > P_cap: lock 100% power for Urgent sessions (P_urgent) and distribute
      P_rem = max(0, P_cap - P_urgent) proportionally across Flexible sessions.
    """
    if not active_sessions:
        return {"total_requested_kw": 0.0, "total_allocated_kw": 0.0, "urgent_kw": 0.0, "flexible_kw": 0.0, "throttled": 0.0}

    cap = max(0.0, float(effective_capacity_kw))
    for s in active_sessions:
        bay = bays_by_id.get(s.assigned_bay_id or "")
        bay_max = bay.max_power_kw if bay else 50.0
        s.requested_power_kw = round(min(s.vehicle.requested_power_kw(s.vehicle.eco_saver_granted), bay_max), 2)

    total_req = round(sum(s.requested_power_kw for s in active_sessions), 2)

    if total_req <= cap + 1e-6:
        for s in active_sessions:
            bay = bays_by_id[s.assigned_bay_id]
            s.allocated_power_kw = s.requested_power_kw
            s.effective_power_kw = bay.effective_power_kw(s.allocated_power_kw, ambient_temp_c)
            s.refresh_estimates(now_sim_min, ambient_temp_c, bay.max_power_kw, s.allocated_power_kw)
        return {
            "total_requested_kw": total_req,
            "total_allocated_kw": total_req,
            "urgent_kw": round(sum(s.allocated_power_kw for s in active_sessions if s.session_flexibility == "Urgent"), 2),
            "flexible_kw": round(sum(s.allocated_power_kw for s in active_sessions if s.session_flexibility == "Flexible"), 2),
            "throttled": 0.0,
        }

    # Over-cap: apply configured power distribution mode
    urgent_sessions = [s for s in active_sessions if s.session_flexibility == "Urgent" or s.is_urgent(now_sim_min)]
    flex_sessions = [s for s in active_sessions if s not in urgent_sessions]

    if distribution_mode == "Equal_Share":
        share = round(cap / len(active_sessions), 2)
        for s in active_sessions:
            bay = bays_by_id[s.assigned_bay_id]
            s.allocated_power_kw = round(min(s.requested_power_kw, share), 2)
            s.effective_power_kw = bay.effective_power_kw(s.allocated_power_kw, ambient_temp_c)
            s.refresh_estimates(now_sim_min, ambient_temp_c, bay.max_power_kw, s.allocated_power_kw)
    else:
        urgent_req = sum(s.requested_power_kw for s in urgent_sessions)
        if urgent_req <= cap:
            for s in urgent_sessions:
                bay = bays_by_id[s.assigned_bay_id]
                s.allocated_power_kw = s.requested_power_kw
                s.effective_power_kw = bay.effective_power_kw(s.allocated_power_kw, ambient_temp_c)
                s.refresh_estimates(now_sim_min, ambient_temp_c, bay.max_power_kw, s.allocated_power_kw)
            p_rem = max(0.0, cap - urgent_req)
        else:
            # Extreme brownout: even urgent sessions must scale within hard cap
            scale_u = cap / max(1e-6, urgent_req)
            for s in urgent_sessions:
                bay = bays_by_id[s.assigned_bay_id]
                s.allocated_power_kw = round(s.requested_power_kw * scale_u, 2)
                s.effective_power_kw = bay.effective_power_kw(s.allocated_power_kw, ambient_temp_c)
                s.refresh_estimates(now_sim_min, ambient_temp_c, bay.max_power_kw, s.allocated_power_kw)
            p_rem = 0.0

        flex_req = sum(s.requested_power_kw for s in flex_sessions)
        if flex_sessions:
            if distribution_mode == "Urgent_First_Strict" and p_rem <= 0.0:
                ratio = 0.0
            else:
                ratio = min(1.0, p_rem / max(1e-6, flex_req))
            for s in flex_sessions:
                bay = bays_by_id[s.assigned_bay_id]
                s.allocated_power_kw = round(s.requested_power_kw * ratio, 2)
                if "grid_cap_throttle" not in s.edge_case_tags and s.allocated_power_kw < s.requested_power_kw:
                    s.edge_case_tags.append("grid_cap_throttle")
                s.effective_power_kw = bay.effective_power_kw(s.allocated_power_kw, ambient_temp_c)
                s.refresh_estimates(now_sim_min, ambient_temp_c, bay.max_power_kw, max(s.allocated_power_kw, 0.1))

    total_alloc = round(sum(s.allocated_power_kw for s in active_sessions), 2)
    return {
        "total_requested_kw": total_req,
        "total_allocated_kw": total_alloc,
        "urgent_kw": round(sum(s.allocated_power_kw for s in urgent_sessions), 2),
        "flexible_kw": round(sum(s.allocated_power_kw for s in flex_sessions), 2),
        "throttled": round(max(0.0, total_req - total_alloc), 2),
    }


def estimate_queue_eta_minutes(
    session: ChargingSession,
    queue_same_lane: List[ChargingSession],
    bays: List[ChargingBay],
    now_sim_min: float,
) -> Optional[float]:
    """Estimate live wait minutes until a compatible healthy bay becomes available (Req #5, #6)."""
    compatible_bays = [b for b in bays if b.status != "faulted"]
    if not compatible_bays:
        return None

    # Filter bays matching vehicle lane or overflow
    if session.vehicle.preferred_bay_type() == "22kW_AC":
        primary_bays = [b for b in compatible_bays if b.lane_type == "22kW_AC"]
        target_bays = primary_bays if primary_bays else compatible_bays
    else:
        primary_bays = [b for b in compatible_bays if b.lane_type == "50kW_DC"]
        target_bays = primary_bays if primary_bays else [b for b in compatible_bays if session.vehicle.onboard_max_kw <= 22.0]

    if not target_bays:
        return None

    # Available finish times of bays currently serving
    bay_free_times: List[float] = []
    for b in target_bays:
        if b.status == "idle":
            bay_free_times.append(0.0)
        elif b.active_session is not None:
            rem = b.active_session.estimated_remaining_min
            bay_free_times.append(max(1.0, rem if rem != float("inf") else 60.0))

    if not bay_free_times:
        return None

    bay_free_times.sort()
    # Simulate vehicles ahead in queue finishing on earliest free bay
    ahead_pos = 0
    for idx, q in enumerate(queue_same_lane):
        if q.session_id == session.session_id:
            ahead_pos = idx
            break

    sim_times = list(bay_free_times)
    for i in range(ahead_pos):
        earliest = sim_times.pop(0)
        svc = max(5.0, min(120.0, queue_same_lane[i].estimated_remaining_min))
        sim_times.append(earliest + svc)
        sim_times.sort()

    return round(sim_times[0], 1)
