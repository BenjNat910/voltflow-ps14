"""Threaded HTTP REST API and Static File Server for PS14 EV Charging Station Manager."""

from __future__ import annotations

import csv
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import threading
from typing import Any, Dict, Tuple
from urllib.parse import urlparse

from backend.engine import StationManager
from backend.exceptions import (
    BayUnavailableError,
    DuplicateRegistrationError,
    GridCapacityExceededError,
    IncompatibleConnectorError,
    InvalidTariffError,
    InvalidVehicleDataError,
    StationError,
)


def make_handler(manager: StationManager, lock: threading.RLock, frontend_dir: Path):
    """Build HTTP request handler bound to a thread-safe StationManager instance."""

    class StationRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep stdout clean for status messages
            pass

        def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path) -> None:
            if not path.exists() or not path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"File not found: {path.name}"})
                return
            mime, _ = mimetypes.guess_type(str(path))
            content = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8")
            return json.loads(raw) if raw.strip() else {}

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/" or path == "/index.html":
                self._send_file(frontend_dir / "index.html")
                return
            if path in {"/styles.css", "/app.js"}:
                self._send_file(frontend_dir / path.lstrip("/"))
                return

            with lock:
                if path == "/api/state":
                    self._send_json(HTTPStatus.OK, manager.get_state())
                    return
                if path == "/api/benchmarks":
                    self._send_json(HTTPStatus.OK, manager.run_edge_case_benchmarks())
                    return
                if path == "/api/session_history":
                    rows = []
                    if manager.session_csv_path.exists():
                        with manager.session_csv_path.open("r", encoding="utf-8") as f:
                            rows = list(csv.DictReader(f))[-50:]
                    self._send_json(HTTPStatus.OK, {"rows": list(reversed(rows))})
                    return
                if path.startswith("/api/vehicles/json/"):
                    reg = path.split("/")[-1].strip().upper()
                    v_file = manager.vehicles_dir / f"{reg}.json"
                    if not v_file.exists():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Vehicle JSON for '{reg}' not found."})
                        return
                    self._send_json(HTTPStatus.OK, json.loads(v_file.read_text(encoding="utf-8")))
                    return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint {path}"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
                with lock:
                    if path == "/api/vehicles/register":
                        session = manager.register_vehicle(body, dispatch_immediately=True)
                        self._send_json(
                            HTTPStatus.CREATED,
                            {"session": session, "state": manager.get_state()},
                        )
                        return
                    if path == "/api/simulation/step":
                        dt = float(body.get("dt_minutes", 5.0))
                        self._send_json(HTTPStatus.OK, manager.step_simulation(dt))
                        return
                    if path == "/api/simulation/preset":
                        preset = str(body.get("preset", "rush_15_vehicles"))
                        self._send_json(HTTPStatus.OK, manager.load_preset(preset))
                        return
                    if path == "/api/simulation/spawn":
                        count = int(body.get("count", 4))
                        self._send_json(HTTPStatus.OK, manager.spawn_traffic_wave(count))
                        return
                    if path == "/api/officer/config":
                        self._send_json(HTTPStatus.OK, manager.update_officer_config(body))
                        return
                    if path == "/api/chaos/fault":
                        bay_id = str(body.get("bay_id", "Bay_1_DC_50kW"))
                        self._send_json(HTTPStatus.OK, manager.toggle_bay_fault(bay_id))
                        return
                    if path == "/api/chaos/brownout":
                        force_1830 = bool(body.get("force_1830", True))
                        self._send_json(HTTPStatus.OK, manager.toggle_brownout(force_1830=force_1830))
                        return
                    if path == "/api/chaos/emergency":
                        session = manager.inject_walkin_emergency()
                        self._send_json(HTTPStatus.OK, {"session": session, "state": manager.get_state()})
                        return
                    if path == "/api/ml/retrain":
                        mode = str(body.get("mode", "live_buffer"))
                        if mode == "full":
                            analytics = manager.ml.train_all_datasets()
                            manager._log_event("info", "ML Retrain", "Full multi-dataset ML retrain completed.")
                        else:
                            res = manager.ml.retrain_on_live_buffer()
                            analytics = manager.ml.get_analytics()
                            if res:
                                manager._log_event("info", "ML Retrain", f"Incremental live retrain: {res['batch_id']}")
                        self._send_json(HTTPStatus.OK, {"ml_analytics": analytics, "state": manager.get_state()})
                        return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint {path}"})
            except DuplicateRegistrationError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc), "error_type": type(exc).__name__})
            except (
                InvalidVehicleDataError,
                IncompatibleConnectorError,
                InvalidTariffError,
                BayUnavailableError,
                GridCapacityExceededError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "error_type": type(exc).__name__})
            except StationError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "error_type": type(exc).__name__})

    return StationRequestHandler


def create_server(
    workspace_root: Path, host: str = "127.0.0.1", port: int = 8080, auto_load_demo: bool = True
) -> Tuple[ThreadingHTTPServer, StationManager]:
    """Instantiate StationManager and ThreadingHTTPServer ready to serve."""
    manager = StationManager(workspace_root, auto_load_demo=auto_load_demo)
    lock = threading.RLock()
    frontend_dir = Path(workspace_root) / "frontend"
    handler_cls = make_handler(manager, lock, frontend_dir)
    server = ThreadingHTTPServer((host, port), handler_cls)
    return server, manager
