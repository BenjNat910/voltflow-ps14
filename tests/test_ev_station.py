"""Comprehensive tests covering normal, boundary, and exceptional cases for PS14 EV Station."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

from backend.engine import StationManager
from backend.exceptions import (
    DuplicateRegistrationError,
    IncompatibleConnectorError,
    InvalidTariffError,
    InvalidVehicleDataError,
)
from backend.models import EmergencyVehicle, ElectricBike, ElectricCar, create_vehicle
from backend.physics import estimate_cc_cv_duration_min, get_tariff_rate
from backend.server import create_server

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


class TestEVStationManagement(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="ev_test_"))
        # Point data/artifacts into isolated temp workspace while reusing trained models
        (self.tmp_dir / "data").mkdir(parents=True, exist_ok=True)
        trained = WORKSPACE_ROOT / "data" / "trained_models.json"
        if trained.exists():
            shutil.copy2(trained, self.tmp_dir / "data" / "trained_models.json")
        # Symlink dataset folders if needed for benchmark tests
        for folder in [
            "balanced dataset",
            "peak burst heavy dataset",
            "grid tests and faults dataset",
            "evstation_synthetic_dataset",
        ]:
            src = WORKSPACE_ROOT / folder
            dst = self.tmp_dir / folder
            if src.exists() and not dst.exists():
                dst.symlink_to(src)
        self.mgr = StationManager(self.tmp_dir, auto_load_demo=False)
        self.mgr.load_preset("clean_reset")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # 1. Normal Case: OOP Polymorphism + Standard Dispatch + JSON Persistence
    def test_01_normal_polymorphic_registration_and_json_persistence(self) -> None:
        car = create_vehicle({
            "company": "Tata",
            "make": "Nexon EV",
            "registration_number": "AP21RG1999",
            "category": "car",
            "battery_capacity_kwh": 40.5,
            "onboard_max_kw": 50.0,
            "current_soc_pct": 30.0,
            "target_soc_pct": 80.0,
            "connector": "CCS2",
            "departure_window_min": 120.0,
        })
        bike = create_vehicle({
            "company": "Ather",
            "make": "450X",
            "registration_number": "KA05AT4501",
            "category": "bike",
            "battery_capacity_kwh": 3.7,
            "onboard_max_kw": 3.3,
            "current_soc_pct": 20.0,
            "target_soc_pct": 80.0,
            "connector": "Type2",
            "departure_window_min": 120.0,
        })
        self.assertIsInstance(car, ElectricCar)
        self.assertIsInstance(bike, ElectricBike)
        self.assertEqual(car.preferred_bay_type(), "50kW_DC")
        self.assertEqual(bike.preferred_bay_type(), "22kW_AC")

        res = self.mgr.register_vehicle({
            "company": "Tata",
            "make": "Nexon EV",
            "registration_number": "AP21RG1999",
            "category": "car",
            "battery_capacity_kwh": 40.5,
            "onboard_max_kw": 50.0,
            "current_soc_pct": 30.0,
            "target_soc_pct": 80.0,
            "connector": "CCS2",
            "departure_window_min": 120.0,
        })
        self.assertEqual(res["status"], "charging")
        self.assertIn(res["assigned_bay_id"], {"Bay_1_DC_50kW", "Bay_2_DC_50kW"})
        json_file = self.tmp_dir / "data" / "vehicles" / "AP21RG1999.json"
        self.assertTrue(json_file.exists())
        saved = json.loads(json_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["class_name"], "ElectricCar")

    # 2. Normal/Policy Case: No-Waste 11 kW Guard (Req #13)
    def test_02_no_waste_11kw_guard_routes_to_22kw_bay(self) -> None:
        res = self.mgr.register_vehicle({
            "company": "Citroen",
            "make": "eC3",
            "registration_number": "KA05ZX6099",
            "category": "car",
            "battery_capacity_kwh": 29.2,
            "onboard_max_kw": 11.0,
            "current_soc_pct": 18.0,
            "target_soc_pct": 80.0,
            "connector": "Type2",
            "departure_window_min": 150.0,
        })
        self.assertEqual(res["assigned_bay_id"], "Bay_3_AC_22kW")
        self.assertTrue(res["no_waste_guard_applied"])
        self.assertEqual(res["allocated_power_kw"], 11.0)

    # 3. Normal/Policy Case: 22 kW -> 50 kW Overflow Transfer capped at onboard_max_kw (Req #8)
    def test_03_overflow_22_to_50_when_50kw_queue_empty(self) -> None:
        self.mgr.overflow_queue_threshold = 2
        # Occupy both 22kW bays + add 2 waiting bikes/autos
        for i in range(4):
            self.mgr.register_vehicle({
                "company": "Bajaj",
                "make": "RE E-Tec 9.0",
                "registration_number": f"KA01MN000{i+1}",
                "category": "auto",
                "battery_capacity_kwh": 8.9,
                "onboard_max_kw": 7.4,
                "current_soc_pct": 20.0,
                "target_soc_pct": 80.0,
                "connector": "Bharat-AC001",
                "departure_window_min": 140.0,
            })
        b1 = self.mgr.bays_by_id["Bay_1_DC_50kW"]
        self.assertIsNotNone(b1.active_session)
        self.assertTrue(b1.active_session.overflow_22_to_50)
        self.assertEqual(b1.active_session.allocated_power_kw, 7.4)

    # 4. Boundary Case: CC-CV Tapering >80% SoC & Thermal Derating >=40C (Req #18 & #33)
    def test_04_cc_cv_tapering_and_40c_thermal_derating(self) -> None:
        # Normal temperature CC-only (20 -> 80% on 40 kWh @ 50 kW) = 28.8 min
        t_cc = estimate_cc_cv_duration_min(40.0, 20.0, 80.0, 50.0, 28.0, 50.0)
        self.assertAlmostEqual(t_cc, 28.8, places=1)
        # With CV taper (80 -> 100% takes 50% speed = 2x time): 8 kWh / 25 kW = 19.2 min -> total 48.0 min
        t_full = estimate_cc_cv_duration_min(40.0, 20.0, 100.0, 50.0, 28.0, 50.0)
        self.assertAlmostEqual(t_full, 48.0, places=1)
        # At 42C on 50 kW DC bay: 12% derating (0.88x) -> duration increases by /0.88
        t_hot = estimate_cc_cv_duration_min(40.0, 20.0, 80.0, 50.0, 42.0, 50.0)
        self.assertAlmostEqual(t_hot, round(28.8 / 0.88, 2), places=1)

    # 5. Boundary Case: Grid Cap Throttling Urgent Lock + Proportional Flexible (Req #15 & #16)
    def test_05_grid_cap_brownout_proportional_flexible_throttling(self) -> None:
        self.mgr.sim_time_min = 18 * 60 + 30
        self.mgr.brownout_active = True  # 65 kW cap
        self.mgr.bess_mode = "standby"   # isolate utility grid throttling math
        # 1 Urgent car (50 kW) + 1 Flexible car (50 kW) = 100 kW demand > 65 kW cap
        self.mgr.register_vehicle({
            "company": "Force", "make": "Traveller Ambulance EV", "registration_number": "AP09AM0001",
            "category": "emergency", "priority_tier": "ambulance", "battery_capacity_kwh": 66.0,
            "onboard_max_kw": 50.0, "current_soc_pct": 25.0, "target_soc_pct": 80.0,
            "connector": "CCS2", "departure_window_min": 90.0,
        })
        self.mgr.register_vehicle({
            "company": "MG", "make": "ZS EV", "registration_number": "DL01MG0002",
            "category": "car", "priority_tier": "standard", "battery_capacity_kwh": 50.3,
            "onboard_max_kw": 50.0, "current_soc_pct": 30.0, "target_soc_pct": 80.0,
            "connector": "CCS2", "departure_window_min": 240.0,
        })
        b1 = self.mgr.bays_by_id["Bay_1_DC_50kW"].active_session
        b2 = self.mgr.bays_by_id["Bay_2_DC_50kW"].active_session
        self.assertEqual(b1.allocated_power_kw, 50.0)   # Urgent locked at 100%
        self.assertEqual(b2.allocated_power_kw, 15.0)   # Flexible gets P_rem = 65 - 50 = 15 kW

    # 6. Boundary Case: Urgent Preemption (>=70% SoC & >=180m Slack) + Chaos 3 (Req #14, #34)
    def test_06_urgent_preemption_and_chaos_buttons(self) -> None:
        self.mgr.load_preset("rush_15_vehicles")
        # Inject 16th walk-in emergency at 12% SoC, 35m deadline
        res = self.mgr.inject_walkin_emergency()
        self.assertEqual(res["status"], "charging")
        self.assertTrue(res["preempted_other_session"])
        self.assertIn(res["assigned_bay_id"], {"Bay_1_DC_50kW", "Bay_2_DC_50kW"})

        # Chaos 1: Bay 1 fault mid-rush evacuates active session
        state_after_fault = self.mgr.toggle_bay_fault("Bay_1_DC_50kW")
        self.assertTrue(state_after_fault["microgrid"]["bay1_fault_active"])
        self.assertEqual(state_after_fault["bays"][0]["status"], "faulted")

    # 7. Boundary Case: Eco-Saver Rejected in Peak Surge Hours, Granted Off-Peak + 20% MoP Surge (Req #20, #29)
    def test_07_eco_saver_and_mop_peak_surge_tariff(self) -> None:
        rate_peak, surge = get_tariff_rate(19)
        self.assertTrue(surge)
        self.assertEqual(rate_peak, 14.4)
        rate_day, surge_day = get_tariff_rate(12)
        self.assertFalse(surge_day)
        self.assertEqual(rate_day, 12.0)

        self.mgr.sim_time_min = 19 * 60  # Peak surge hour
        s_peak = self.mgr.register_vehicle({
            "company": "Tata", "make": "Nexon EV", "registration_number": "MH01EC0011",
            "category": "car", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0,
            "current_soc_pct": 25.0, "target_soc_pct": 100.0, "connector": "CCS2",
            "departure_window_min": 180.0, "eco_saver_requested": True,
        })
        self.assertFalse(s_peak["vehicle"]["eco_saver_granted"])
        self.assertIn("eco_saver_rejected_surge", s_peak["edge_case_tags"])

        self.mgr.sim_time_min = 12 * 60  # Solar midday off-peak
        s_mid = self.mgr.register_vehicle({
            "company": "MG", "make": "ZS EV", "registration_number": "MH01EC0012",
            "category": "car", "battery_capacity_kwh": 50.3, "onboard_max_kw": 50.0,
            "current_soc_pct": 25.0, "target_soc_pct": 100.0, "connector": "CCS2",
            "departure_window_min": 240.0, "eco_saver_requested": True,
        })
        self.assertTrue(s_mid["vehicle"]["eco_saver_granted"])
        self.assertEqual(s_mid["vehicle"]["effective_target_soc_pct"], 80.0)

    # 8. Exceptional Cases: Validation Errors (Invalid SoC, Duplicate Plate, Bad Connector, Negative Tariff)
    def test_08_exceptional_validation_and_error_handling(self) -> None:
        # Invalid SoC > 100
        with self.assertRaises(InvalidVehicleDataError):
            self.mgr.register_vehicle({
                "company": "Tata", "make": "Nexon EV", "registration_number": "AP01XX0001",
                "category": "car", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0,
                "current_soc_pct": 105.0, "target_soc_pct": 80.0, "connector": "CCS2",
            })
        # Target below current
        with self.assertRaises(InvalidVehicleDataError):
            self.mgr.register_vehicle({
                "company": "Tata", "make": "Nexon EV", "registration_number": "AP01XX0002",
                "category": "car", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0,
                "current_soc_pct": 70.0, "target_soc_pct": 50.0, "connector": "CCS2",
            })
        # Unknown connector
        with self.assertRaises(IncompatibleConnectorError):
            self.mgr.register_vehicle({
                "company": "Tata", "make": "Nexon EV", "registration_number": "AP01XX0003",
                "category": "car", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0,
                "current_soc_pct": 20.0, "target_soc_pct": 80.0, "connector": "UNKNOWN",
            })
        # Negative tariff
        with self.assertRaises(InvalidTariffError):
            self.mgr.update_officer_config({"base_tariff_inr": -5.0})

        # Duplicate registration
        self.mgr.register_vehicle({
            "company": "Tata", "make": "Nexon EV", "registration_number": "AP01DUP001",
            "category": "car", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0,
            "current_soc_pct": 20.0, "target_soc_pct": 80.0, "connector": "CCS2",
        })
        with self.assertRaises(DuplicateRegistrationError):
            self.mgr.register_vehicle({
                "company": "Tata", "make": "Nexon EV", "registration_number": "AP01DUP001",
                "category": "car", "battery_capacity_kwh": 40.5, "onboard_max_kw": 50.0,
                "current_soc_pct": 20.0, "target_soc_pct": 80.0, "connector": "CCS2",
            })

    # 9. End-to-End Receipt + CSV Logging + Benchmark Verifier + Live HTTP Server Smoke Test
    def test_09_simulation_completion_benchmarks_and_http_api(self) -> None:
        self.mgr.load_preset("rush_15_vehicles")
        # Step enough minutes for Bay 1/2 (started at 74-76% SoC) to complete and emit receipts
        for _ in range(8):
            self.mgr.step_simulation(5.0)
        self.assertGreaterEqual(len(self.mgr.receipts), 1)
        self.assertIn("Carbon Saved:", self.mgr.receipts[0]["badge_text"])
        self.assertTrue((self.tmp_dir / "data" / "session_history.csv").exists())

        bench = self.mgr.run_edge_case_benchmarks()
        self.assertEqual(bench["total_benchmarks_verified"], 15)
        self.assertEqual(bench["validation_cases_count"], 15)

        # Verify HTTP API Handler & Static Serving in-process (works cleanly without network/loopback bind)
        from io import BytesIO
        import threading as _th
        from backend.server import make_handler

        handler_cls = make_handler(self.mgr, _th.RLock(), WORKSPACE_ROOT / "frontend")

        class _DummySocket:
            def __init__(self, raw_req: bytes) -> None:
                self._rfile = BytesIO(raw_req)
                self._wfile = BytesIO()
            def makefile(self, mode: str, *args, **kwargs):
                return self._rfile if "r" in mode else self._wfile
            def sendall(self, data: bytes) -> None:
                self._wfile.write(data)
            def close(self) -> None:
                pass

        # GET /api/state
        sock1 = _DummySocket(b"GET /api/state HTTP/1.1\r\nHost: localhost\r\n\r\n")
        handler_cls(sock1, ("127.0.0.1", 50000), type("Srv", (), {})())
        raw_resp1 = sock1._wfile.getvalue().decode("utf-8")
        self.assertIn("200 OK", raw_resp1)
        body1 = json.loads(raw_resp1.split("\r\n\r\n", 1)[1])
        self.assertEqual(len(body1["bays"]), 4)

        # POST /api/chaos/brownout
        body_bytes = b'{"force_1830": true}'
        sock2 = _DummySocket(
            f"POST /api/chaos/brownout HTTP/1.1\r\nHost: localhost\r\nContent-Length: {len(body_bytes)}\r\n\r\n".encode()
            + body_bytes
        )
        handler_cls(sock2, ("127.0.0.1", 50001), type("Srv", (), {})())
        raw_resp2 = sock2._wfile.getvalue().decode("utf-8")
        self.assertIn("200 OK", raw_resp2)
        body2 = json.loads(raw_resp2.split("\r\n\r\n", 1)[1])
        self.assertTrue(body2["microgrid"]["brownout_active"])

    # 10. Stochastic Poisson arrivals, peak-hour rush waves, and manual spawn wave
    def test_10_auto_replenish_queues_and_spawn_wave(self) -> None:
        self.mgr._rng.seed(12345)
        self.mgr.load_preset("solar_midday")
        self.assertTrue(self.mgr.auto_traffic_enabled)

        # Peak hour (19:00) arrival rate must be significantly higher than overnight (03:00)
        self.mgr.sim_time_min = 19 * 60
        peak_rate, is_peak = self.mgr._arrival_rate_per_min()
        self.assertTrue(is_peak)
        self.mgr.sim_time_min = 3 * 60
        night_rate, is_night_peak = self.mgr._arrival_rate_per_min()
        self.assertFalse(is_night_peak)
        self.assertGreater(peak_rate, night_rate * 4.0)

        # Stepping in evening peak randomly adds vehicles even while queues aren't empty
        self.mgr.load_preset("solar_midday")
        self.mgr.sim_time_min = 18 * 60 + 20
        for _ in range(10):
            state = self.mgr.step_simulation(5.0)
        self.assertGreater(self.mgr._session_counter, 2)
        self.assertLessEqual(
            len(state["queues"]["queue_50kw"]) + len(state["queues"]["queue_22kw"]),
            22,
        )

        # Manual spawn wave adds requested arrivals cleanly
        before_q = len(state["queues"]["queue_50kw"]) + len(state["queues"]["queue_22kw"])
        after = self.mgr.spawn_traffic_wave(4)
        after_q = len(after["queues"]["queue_50kw"]) + len(after["queues"]["queue_22kw"])
        self.assertGreaterEqual(after_q, before_q)

    # 11. Morning-to-evening automatic solar BESS charging (even under normal EV load)
    def test_11_solar_automatically_charges_bess_morning_to_evening(self) -> None:
        self.mgr.load_preset("solar_midday")
        self.mgr.bess_soc_kwh = 20.0
        for hr in (8, 12, 16):
            self.mgr.sim_time_min = hr * 60
            self.mgr.bess_soc_kwh = 20.0
            before_soc = self.mgr.bess_soc_kwh
            state = self.mgr.step_simulation(15.0)
            mg = state["microgrid"]
            self.assertGreater(mg["solar_generation_kw"], 5.0)
            self.assertEqual(mg["bess_action"], "charge_solar")
            self.assertGreater(mg["bess_power_kw"], 0.0)
            self.assertGreater(mg["bess_soc_kwh"], before_soc)

        # Evening peak rush (>= 18:30) with over-cap load switches back to discharge_boost
        self.mgr.load_preset("rush_15_vehicles")
        self.mgr.sim_time_min = 19 * 60
        state_eve = self.mgr.step_simulation(2.0)
        self.assertEqual(state_eve["microgrid"]["bess_action"], "discharge_boost")
        self.assertLess(state_eve["microgrid"]["bess_power_kw"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
