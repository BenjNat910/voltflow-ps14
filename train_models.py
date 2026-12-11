#!/usr/bin/env python3
"""Train all PS14 ML models incrementally across all 4 workspace datasets."""

from pathlib import Path
import time
import json

from backend.ml_engine import ContinuousLearningMLSystem


def main() -> None:
    t0 = time.time()
    root = Path(__file__).resolve().parent
    ml = ContinuousLearningMLSystem(root)
    analytics = ml.train_all_datasets()
    elapsed = round(time.time() - t0, 2)
    print(f"Training completed in {elapsed}s")
    print(json.dumps(analytics["dataset_summary"], indent=2))
    print("Shortage batches:", len(analytics["shortage_model"]["batch_history"]))
    print("Shortage latest:", analytics["shortage_model"]["latest_metrics"])
    print("Queue ETA latest:", analytics["queue_eta_model"]["latest_metrics"])
    print("Policy CoPilot latest:", analytics["policy_model"]["latest_metrics"])


if __name__ == "__main__":
    main()
