#!/usr/bin/env python3
"""VoltFlow PS14 — EV Charging Station & Solar-BESS Microgrid Manager Launcher."""

from __future__ import annotations

import argparse
from pathlib import Path

from backend.server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run PS14 EV Charging Station Manager")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="HTTP port (default 8080)")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    server, _ = create_server(root, host=args.host, port=args.port, auto_load_demo=True)
    print(f"VoltFlow PS14 EV Station Command Center running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down VoltFlow PS14 server...")
        server.server_close()


if __name__ == "__main__":
    main()
