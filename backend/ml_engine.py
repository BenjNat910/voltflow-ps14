"""Pure-Python Histogram Random Forest & Continuous Learning Engine across all PS14 datasets."""

from __future__ import annotations

import csv
import json
import math
import random
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


ALGO_CODE_MAP = {
    "FCFS": 0.0,
    "Priority": 1.0,
    "priority": 1.0,
    "Dynamic_SJF": 2.0,
    "dynamic": 2.0,
    "EDF_FC": 3.0,
    "Weighted_Score": 4.0,
}


def _compute_quantile_edges(X: List[List[float]], n_bins: int = 24) -> List[List[float]]:
    """Compute sorted split threshold edges for each feature using quantiles."""
    if not X:
        return []
    n_features = len(X[0])
    edges: List[List[float]] = []
    for f in range(n_features):
        vals = sorted({row[f] for row in X})
        if len(vals) <= 1:
            edges.append([])
            continue
        if len(vals) <= n_bins:
            edges.append([(vals[i] + vals[i + 1]) * 0.5 for i in range(len(vals) - 1)])
        else:
            step = len(vals) / n_bins
            thr = []
            for b in range(1, n_bins):
                idx = min(len(vals) - 1, int(b * step))
                cand = (vals[idx - 1] + vals[idx]) * 0.5
                if not thr or cand > thr[-1]:
                    thr.append(cand)
            edges.append(thr)
    return edges


def _bin_matrix(X: List[List[float]], edges: List[List[float]]) -> List[List[int]]:
    """Convert feature floats into bin indices for fast histogram split search."""
    binned: List[List[int]] = []
    for row in X:
        b_row: List[int] = []
        for f, val in enumerate(row):
            fe = edges[f]
            lo, hi = 0, len(fe)
            while lo < hi:
                mid = (lo + hi) // 2
                if val <= fe[mid]:
                    hi = mid
                else:
                    lo = mid + 1
            b_row.append(lo)
        binned.append(b_row)
    return binned


class HistogramDecisionTree:
    """Fast pure-Python histogram CART tree supporting classification and regression."""

    def __init__(
        self,
        task: str = "classification",
        max_depth: int = 7,
        min_samples_leaf: int = 8,
        max_features: Optional[int] = None,
        seed: int = 42,
    ) -> None:
        self.task = task
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.max_features = max_features
        self.seed = seed
        self.tree: Dict[str, Any] = {}
        self.feature_importances: List[float] = []
        self.n_classes: int = 2

    def fit(
        self,
        binned_X: List[List[int]],
        y: List[Any],
        edges: List[List[float]],
        sample_indices: List[int],
        n_classes: int = 2,
        class_weights: Optional[List[float]] = None,
    ) -> None:
        self.n_classes = n_classes
        n_features = len(edges)
        self.feature_importances = [0.0] * n_features
        rng = random.Random(self.seed)
        m_try = self.max_features or max(1, int(math.sqrt(n_features)))

        def build(indices: List[int], depth: int) -> Dict[str, Any]:
            n = len(indices)
            if self.task == "classification":
                counts = [0.0] * n_classes
                for idx in indices:
                    c = int(y[idx])
                    w = class_weights[c] if class_weights else 1.0
                    counts[c] += w
                total_w = sum(counts) or 1.0
                probs = [round(c / total_w, 5) for c in counts]
                pred = max(range(n_classes), key=lambda k: counts[k])
                gini_parent = 1.0 - sum((c / total_w) ** 2 for c in counts)
                if depth >= self.max_depth or n < 2 * self.min_samples_leaf or gini_parent <= 1e-7:
                    return {"leaf": True, "pred": pred, "probs": probs, "n": n}
            else:
                ys = [float(y[idx]) for idx in indices]
                mean_val = sum(ys) / max(1, n)
                if depth >= self.max_depth or n < 2 * self.min_samples_leaf:
                    return {"leaf": True, "pred": round(mean_val, 3), "n": n}
                sum_y = sum(ys)
                sum_y2 = sum(v * v for v in ys)
                var_parent = max(0.0, sum_y2 - (sum_y * sum_y) / n)
                if var_parent <= 1e-7:
                    return {"leaf": True, "pred": round(mean_val, 3), "n": n}

            feat_pool = list(range(n_features))
            if m_try < n_features:
                feat_pool = rng.sample(feat_pool, m_try)

            best_gain = 0.0
            best_feat = -1
            best_bin = -1
            best_thr = 0.0

            for f in feat_pool:
                fe = edges[f]
                n_bins = len(fe) + 1
                if n_bins <= 1:
                    continue

                if self.task == "classification":
                    bin_counts = [[0.0] * n_classes for _ in range(n_bins)]
                    bin_n = [0] * n_bins
                    for idx in indices:
                        b = binned_X[idx][f]
                        c = int(y[idx])
                        w = class_weights[c] if class_weights else 1.0
                        bin_counts[b][c] += w
                        bin_n[b] += 1

                    left_counts = [0.0] * n_classes
                    left_n = 0
                    for b in range(n_bins - 1):
                        left_n += bin_n[b]
                        right_n = n - left_n
                        for c in range(n_classes):
                            left_counts[c] += bin_counts[b][c]
                        if left_n < self.min_samples_leaf or right_n < self.min_samples_leaf:
                            continue
                        lw = sum(left_counts)
                        rw = total_w - lw
                        if lw <= 1e-9 or rw <= 1e-9:
                            continue
                        g_l = 1.0 - sum((lc / lw) ** 2 for lc in left_counts)
                        g_r = 1.0 - sum(((counts[c] - left_counts[c]) / rw) ** 2 for c in range(n_classes))
                        gain = total_w * gini_parent - (lw * g_l + rw * g_r)
                        if gain > best_gain:
                            best_gain = gain
                            best_feat = f
                            best_bin = b
                            best_thr = fe[b]
                else:
                    bin_sum = [0.0] * n_bins
                    bin_sum2 = [0.0] * n_bins
                    bin_n = [0] * n_bins
                    for idx in indices:
                        b = binned_X[idx][f]
                        val = float(y[idx])
                        bin_sum[b] += val
                        bin_sum2[b] += val * val
                        bin_n[b] += 1

                    left_sum = 0.0
                    left_sum2 = 0.0
                    left_n = 0
                    for b in range(n_bins - 1):
                        left_n += bin_n[b]
                        right_n = n - left_n
                        left_sum += bin_sum[b]
                        left_sum2 += bin_sum2[b]
                        if left_n < self.min_samples_leaf or right_n < self.min_samples_leaf:
                            continue
                        right_sum = sum_y - left_sum
                        right_sum2 = sum_y2 - left_sum2
                        sse_l = max(0.0, left_sum2 - (left_sum * left_sum) / left_n)
                        sse_r = max(0.0, right_sum2 - (right_sum * right_sum) / right_n)
                        gain = var_parent - (sse_l + sse_r)
                        if gain > best_gain:
                            best_gain = gain
                            best_feat = f
                            best_bin = b
                            best_thr = fe[b]

            if best_feat == -1 or best_gain <= 1e-6:
                if self.task == "classification":
                    return {"leaf": True, "pred": pred, "probs": probs, "n": n}
                return {"leaf": True, "pred": round(mean_val, 3), "n": n}

            self.feature_importances[best_feat] += best_gain
            left_idx = [idx for idx in indices if binned_X[idx][best_feat] <= best_bin]
            right_idx = [idx for idx in indices if binned_X[idx][best_feat] > best_bin]
            if not left_idx or not right_idx:
                if self.task == "classification":
                    return {"leaf": True, "pred": pred, "probs": probs, "n": n}
                return {"leaf": True, "pred": round(mean_val, 3), "n": n}

            return {
                "leaf": False,
                "feat": best_feat,
                "thr": round(best_thr, 5),
                "left": build(left_idx, depth + 1),
                "right": build(right_idx, depth + 1),
            }

        self.tree = build(sample_indices, 0)

    def predict_row(self, row: List[float]) -> Any:
        node = self.tree
        while not node.get("leaf", True):
            if row[node["feat"]] <= node["thr"]:
                node = node["left"]
            else:
                node = node["right"]
        return node["probs"] if self.task == "classification" else node["pred"]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task": self.task,
            "n_classes": self.n_classes,
            "tree": self.tree,
            "feature_importances": self.feature_importances,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HistogramDecisionTree":
        obj = cls(task=data["task"])
        obj.n_classes = data["n_classes"]
        obj.tree = data["tree"]
        obj.feature_importances = data.get("feature_importances", [])
        return obj


class WarmStartRandomForest:
    """Incremental warm-start Random Forest supporting continuous batch training."""

    def __init__(
        self,
        name: str,
        task: str,
        feature_names: List[str],
        class_labels: Optional[List[str]] = None,
        max_depth: int = 7,
        min_samples_leaf: int = 8,
        max_trees: int = 60,
        seed: int = 42,
    ) -> None:
        self.name = name
        self.task = task
        self.feature_names = feature_names
        self.class_labels = class_labels or ["0", "1"]
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.max_trees = max_trees
        self.seed = seed
        self.trees: List[HistogramDecisionTree] = []
        self.batch_history: List[Dict[str, Any]] = []
        self.total_samples_seen: int = 0

    def fit_batch(
        self,
        X: List[List[float]],
        y: List[Any],
        n_new_trees: int = 5,
        batch_id: str = "batch",
        eval_X: Optional[List[List[float]]] = None,
        eval_y: Optional[List[Any]] = None,
        balanced_weights: bool = True,
    ) -> Dict[str, Any]:
        if not X:
            return {}
        n = len(X)
        self.total_samples_seen += n
        edges = _compute_quantile_edges(X, n_bins=24)
        binned_X = _bin_matrix(X, edges)
        n_classes = len(self.class_labels)

        class_weights = None
        if self.task == "classification" and balanced_weights:
            cnt = Counter(int(v) for v in y)
            total = len(y)
            class_weights = [
                min(12.0, total / max(1, n_classes * cnt.get(c, 1))) for c in range(n_classes)
            ]

        rng = random.Random(self.seed + len(self.trees) * 17)
        for t in range(n_new_trees):
            sample_idx = [rng.randrange(n) for _ in range(n)]
            tree = HistogramDecisionTree(
                task=self.task,
                max_depth=self.max_depth,
                min_samples_leaf=self.min_samples_leaf,
                seed=self.seed + len(self.trees) + t,
            )
            tree.fit(binned_X, y, edges, sample_idx, n_classes=n_classes, class_weights=class_weights)
            self.trees.append(tree)

        if len(self.trees) > self.max_trees:
            # Retain diverse trees by keeping earliest anchor trees + most recent batches
            keep_head = self.trees[:10]
            keep_tail = self.trees[-(self.max_trees - 10):]
            self.trees = keep_head + keep_tail

        metrics = self.evaluate(eval_X or X, eval_y or y)
        metrics["batch_id"] = batch_id
        metrics["batch_samples"] = n
        metrics["total_samples_seen"] = self.total_samples_seen
        metrics["total_trees"] = len(self.trees)
        self.batch_history.append(metrics)
        return metrics

    def predict_proba(self, row: List[float]) -> List[float]:
        if not self.trees:
            return [1.0 / len(self.class_labels)] * len(self.class_labels)
        sums = [0.0] * len(self.class_labels)
        for t in self.trees:
            p = t.predict_row(row)
            for c in range(len(self.class_labels)):
                sums[c] += p[c]
        total = sum(sums) or 1.0
        return [round(s / total, 4) for s in sums]

    def predict(self, row: List[float]) -> Any:
        if self.task == "classification":
            probs = self.predict_proba(row)
            return max(range(len(probs)), key=lambda i: probs[i])
        if not self.trees:
            return 0.0
        preds = [float(t.predict_row(row)) for t in self.trees]
        return round(sum(preds) / len(preds), 2)

    def evaluate(self, X: List[List[float]], y: List[Any]) -> Dict[str, Any]:
        if not X:
            return {}
        if self.task == "classification":
            n_c = len(self.class_labels)
            preds = [self.predict(row) for row in X]
            truth = [int(v) for v in y]
            correct = sum(1 for p, t in zip(preds, truth) if p == t)
            acc = round(correct / len(truth), 4)
            if n_c == 2:
                tp = sum(1 for p, t in zip(preds, truth) if p == 1 and t == 1)
                fp = sum(1 for p, t in zip(preds, truth) if p == 1 and t == 0)
                fn = sum(1 for p, t in zip(preds, truth) if p == 0 and t == 1)
                tn = sum(1 for p, t in zip(preds, truth) if p == 0 and t == 0)
                prec = round(tp / max(1, tp + fp), 4)
                rec = round(tp / max(1, tp + fn), 4)
                f1 = round(2 * prec * rec / max(1e-6, prec + rec), 4)
                return {
                    "accuracy": acc,
                    "precision": prec,
                    "recall": rec,
                    "f1": f1,
                    "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
                }
            # Macro F1 for multiclass
            f1_sum = 0.0
            for c in range(n_c):
                tp = sum(1 for p, t in zip(preds, truth) if p == c and t == c)
                fp = sum(1 for p, t in zip(preds, truth) if p == c and t != c)
                fn = sum(1 for p, t in zip(preds, truth) if p != c and t == c)
                p_c = tp / max(1, tp + fp)
                r_c = tp / max(1, tp + fn)
                f1_sum += (2 * p_c * r_c / max(1e-6, p_c + r_c)) if (tp > 0) else 0.0
            return {"accuracy": acc, "macro_f1": round(f1_sum / n_c, 4)}

        preds = [float(self.predict(row)) for row in X]
        truth = [float(v) for v in y]
        n = len(truth)
        mae = sum(abs(p - t) for p, t in zip(preds, truth)) / max(1, n)
        rmse = math.sqrt(sum((p - t) ** 2 for p, t in zip(preds, truth)) / max(1, n))
        mean_y = sum(truth) / max(1, n)
        ss_tot = sum((t - mean_y) ** 2 for t in truth)
        ss_res = sum((t - p) ** 2 for p, t in zip(preds, truth))
        r2 = 1.0 - ss_res / max(1e-6, ss_tot)
        return {"mae": round(mae, 2), "rmse": round(rmse, 2), "r2": round(r2, 4)}

    def get_feature_importances(self) -> Dict[str, float]:
        sums = [0.0] * len(self.feature_names)
        for t in self.trees:
            for i, val in enumerate(t.feature_importances):
                if i < len(sums):
                    sums[i] += val
        tot = sum(sums) or 1.0
        return {name: round(s / tot, 4) for name, s in zip(self.feature_names, sums)}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "task": self.task,
            "feature_names": self.feature_names,
            "class_labels": self.class_labels,
            "max_depth": self.max_depth,
            "min_samples_leaf": self.min_samples_leaf,
            "max_trees": self.max_trees,
            "total_samples_seen": self.total_samples_seen,
            "batch_history": self.batch_history,
            "trees": [t.to_dict() for t in self.trees],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WarmStartRandomForest":
        rf = cls(
            name=data["name"],
            task=data["task"],
            feature_names=data["feature_names"],
            class_labels=data.get("class_labels", ["0", "1"]),
            max_depth=data.get("max_depth", 7),
            min_samples_leaf=data.get("min_samples_leaf", 8),
            max_trees=data.get("max_trees", 60),
        )
        rf.total_samples_seen = data.get("total_samples_seen", 0)
        rf.batch_history = data.get("batch_history", [])
        rf.trees = [HistogramDecisionTree.from_dict(td) for td in data.get("trees", [])]
        return rf


MICROGRID_FEATURES = [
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

QUEUE_ETA_FEATURES = [
    "is_50kw_lane",
    "vehicles_ahead",
    "queue_length",
    "active_sessions",
    "grid_cap_kw",
    "algo_code",
    "mean_service_min",
]

POLICY_FEATURES = [
    "grid_cap_kw",
    "demand_kw",
    "urgent_power_kw",
    "flexible_requested_kw",
    "occupied_bays",
    "queue_22kw_count",
    "queue_50kw_count",
    "bay_22kw_available",
    "bay_50kw_available",
    "vehicle_onboard_max_kw",
    "vehicle_soc_pct",
    "departure_slack_min",
    "waiting_min",
    "is_urgent",
    "solar_generation_kw",
]


class ContinuousLearningMLSystem:
    """Coordinates all ML models trained across the 4 workspace datasets + live session batches."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = Path(workspace_root)
        self.artifact_path = self.workspace_root / "data" / "trained_models.json"
        self.shortage_forest = WarmStartRandomForest(
            name="Shortage_BESS_Predictor",
            task="classification",
            feature_names=MICROGRID_FEATURES,
            class_labels=["normal_grid", "shortage_bess_needed"],
            max_depth=7,
            min_samples_leaf=8,
            max_trees=48,
        )
        self.bess_enable_forest = WarmStartRandomForest(
            name="BESS_Microgrid_Controller",
            task="classification",
            feature_names=MICROGRID_FEATURES,
            class_labels=["idle", "charge_solar", "discharge_boost"],
            max_depth=7,
            min_samples_leaf=6,
            max_trees=48,
        )
        self.queue_eta_forest = WarmStartRandomForest(
            name="Queue_ETA_Regressor",
            task="regression",
            feature_names=QUEUE_ETA_FEATURES,
            max_depth=9,
            min_samples_leaf=5,
            max_trees=36,
        )
        self.policy_forest = WarmStartRandomForest(
            name="Scheduler_Policy_CoPilot",
            task="classification",
            feature_names=POLICY_FEATURES,
            class_labels=[
                "wait_queue",
                "assign_compatible",
                "overflow_22_to_50",
                "preempt_flexible",
                "throttle_flexible",
                "charge_bess_solar",
                "escalate_or_reject",
            ],
            max_depth=10,
            min_samples_leaf=4,
            max_trees=36,
        )
        self.dataset_summary: Dict[str, Any] = {}
        self.live_retrain_batch_size: int = 5
        self.live_buffer: List[Tuple[List[float], int]] = []
        self.live_retrain_count: int = 0

    def _row_to_microgrid_x(self, row: Dict[str, Any]) -> List[float]:
        peak_raw = str(row.get("peak_tariff_active", "false")).strip().lower()
        peak = 1.0 if peak_raw in {"true", "1", "yes"} else 0.0
        return [
            float(row.get("hour_of_day", 12)),
            float(row.get("solar_generation_kw", 0.0)),
            float(row.get("station_demand_kw", 0.0)),
            float(row.get("utility_grid_cap_kw", 100.0)),
            float(row.get("bess_soc_kwh", 25.0)),
            float(row.get("queue_50kw_len", 0)),
            float(row.get("queue_22kw_len", 0)),
            float(row.get("ambient_temp_c", 32.0)),
            peak,
        ]

    @staticmethod
    def _map_policy_action(action: str) -> int:
        a = action.strip().lower()
        if "preempt" in a:
            return 3
        if "throttle" in a or "lock_urgent" in a:
            return 4
        if "transfer_to_50kw" in a:
            return 2
        if "charge_bess" in a:
            return 5
        if "reject" in a or "escalate" in a or "fault" in a or "zero_energy" in a:
            return 6
        if "assign" in a or "serve" in a or "fcfs" in a or "priority" in a or "shortest" in a or "eco" in a or "taper" in a or "cap_target" in a:
            return 1
        return 0

    def train_all_datasets(self) -> Dict[str, Any]:
        """Train incrementally across all 4 workspace datasets and save model artifact."""
        dataset_dirs = [
            ("balanced", self.workspace_root / "balanced dataset"),
            ("peak_burst", self.workspace_root / "peak burst heavy dataset"),
            ("grid_faults", self.workspace_root / "grid tests and faults dataset"),
        ]

        # 1. Gather microgrid batches from all 3 rich datasets + synthetic grid_telemetry.csv
        batch_buckets: Dict[str, Tuple[List[List[float]], List[int], List[int]]] = {}
        total_micro_rows = 0
        for ds_label, ds_path in dataset_dirs:
            csv_path = ds_path / "microgrid_bess_timeseries.csv"
            if not csv_path.exists():
                continue
            with csv_path.open("r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    total_micro_rows += 1
                    b_key = f"{ds_label}:{row['ml_batch_id']}"
                    if b_key not in batch_buckets:
                        batch_buckets[b_key] = ([], [], [])
                    x = self._row_to_microgrid_x(row)
                    y_short = int(row.get("shortage_risk_label", 0))
                    sol = float(row.get("solar_generation_kw", 0.0))
                    dem = float(row.get("station_demand_kw", 0.0))
                    cap = float(row.get("utility_grid_cap_kw", 100.0))
                    raw_bess = int(row.get("enable_bess_target", 0))
                    if y_short == 1 or raw_bess == 1 or row.get("bess_action") == "discharge_boost":
                        y_bess = 2  # discharge_boost
                    elif sol >= 10.0 and dem < cap * 0.78:
                        y_bess = 1  # charge_solar
                    else:
                        y_bess = 0  # idle
                    batch_buckets[b_key][0].append(x)
                    batch_buckets[b_key][1].append(y_short)
                    batch_buckets[b_key][2].append(y_bess)

        # Also incorporate evstation_synthetic_dataset/grid_telemetry.csv as extra batches
        synth_telemetry = self.workspace_root / "evstation_synthetic_dataset" / "grid_telemetry.csv"
        synth_rows_count = 0
        if synth_telemetry.exists():
            with synth_telemetry.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            synth_rows_count = len(rows)
            n_chunks = 3
            chunk = max(1, (len(rows) + n_chunks - 1) // n_chunks)
            for b_idx in range(n_chunks):
                sub_rows = rows[b_idx * chunk : (b_idx + 1) * chunk]
                if not sub_rows:
                    continue
                b_key = f"synthetic:batch_{b_idx + 1:02d}"
                xs, ys_s, ys_b = [], [], []
                for r in sub_rows:
                    ts = r.get("timestamp", "")
                    hr = int(ts[11:13]) if len(ts) >= 13 else 12
                    sol = float(r.get("solar_generation_kw", 0.0))
                    dem = float(r.get("requested_demand_kw", 0.0))
                    cap = float(r.get("grid_cap_kw", 100.0))
                    b_chg = float(r.get("bess_charge_kw", 0.0))
                    b_dis = float(r.get("bess_discharge_kw", 0.0))
                    peak = 1.0 if hr in {16, 17, 18, 19, 20, 21} else 0.0
                    xs.append([hr, sol, dem, cap, 25.0, 2.0 if dem > 80 else 0.0, 2.0 if dem > 60 else 0.0, 34.0, peak])
                    exceeded = 1 if (str(r.get("grid_cap_exceeded", "")).lower() == "true" or dem > cap) else 0
                    ys_s.append(exceeded)
                    if b_dis > 0 or exceeded == 1:
                        ys_b.append(2)
                    elif b_chg > 0 or (sol >= 10.0 and dem < cap * 0.78):
                        ys_b.append(1)
                    else:
                        ys_b.append(0)
                batch_buckets[b_key] = (xs, ys_s, ys_b)

        # Build deterministic held-out evaluation split (20% stratified across all batches)
        eval_X: List[List[float]] = []
        eval_y_short: List[int] = []
        eval_y_bess: List[int] = []
        train_batches: List[Tuple[str, List[List[float]], List[int], List[int]]] = []

        for b_key in sorted(batch_buckets.keys()):
            bx, bys, byb = batch_buckets[b_key]
            tr_x, tr_ys, tr_yb = [], [], []
            for i in range(len(bx)):
                if i % 5 == 0:
                    eval_X.append(bx[i])
                    eval_y_short.append(bys[i])
                    eval_y_bess.append(byb[i])
                else:
                    tr_x.append(bx[i])
                    tr_ys.append(bys[i])
                    tr_yb.append(byb[i])
            train_batches.append((b_key, tr_x, tr_ys, tr_yb))

        self.shortage_forest.trees.clear()
        self.shortage_forest.batch_history.clear()
        self.shortage_forest.total_samples_seen = 0
        self.bess_enable_forest.trees.clear()
        self.bess_enable_forest.batch_history.clear()
        self.bess_enable_forest.total_samples_seen = 0

        for b_key, tr_x, tr_ys, tr_yb in train_batches:
            self.shortage_forest.fit_batch(
                tr_x, tr_ys, n_new_trees=3, batch_id=b_key, eval_X=eval_X, eval_y=eval_y_short, balanced_weights=True
            )
            self.bess_enable_forest.fit_batch(
                tr_x, tr_yb, n_new_trees=2, batch_id=b_key, eval_X=eval_X, eval_y=eval_y_bess, balanced_weights=True
            )

        # 2. Train Queue ETA Regressor on queue_eta.csv
        q_csv = self.workspace_root / "evstation_synthetic_dataset" / "queue_eta.csv"
        q_rows_count = 0
        if q_csv.exists():
            qx, qy = [], []
            with q_csv.open("r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if not row.get("estimated_wait_min"):
                        continue
                    q_rows_count += 1
                    qx.append([
                        1.0 if row["bay_lane"] == "50kw" else 0.0,
                        float(row["vehicles_ahead_same_lane"]),
                        float(row["queue_length_same_lane"]),
                        float(row["active_compatible_sessions"]),
                        float(row["grid_cap_kw"]),
                        ALGO_CODE_MAP.get(row["scheduling_algorithm"], 1.0),
                        float(row["mean_service_time_ahead_min"]),
                    ])
                    qy.append(float(row["estimated_wait_min"]))
            paired_q = list(zip(qx, qy))
            random.Random(42).shuffle(paired_q)
            qx_s = [p[0] for p in paired_q]
            qy_s = [p[1] for p in paired_q]
            split = int(len(qx_s) * 0.8)
            self.queue_eta_forest.trees.clear()
            self.queue_eta_forest.batch_history.clear()
            self.queue_eta_forest.total_samples_seen = 0
            self.queue_eta_forest.fit_batch(
                qx_s[:split], qy_s[:split], n_new_trees=32, batch_id="queue_eta_5k", eval_X=qx_s[split:], eval_y=qy_s[split:], balanced_weights=False
            )

        # 3. Train Scheduler Policy CoPilot on scheduler_scenarios.csv
        scen_csv = self.workspace_root / "evstation_synthetic_dataset" / "scheduler_scenarios.csv"
        scen_rows_count = 0
        if scen_csv.exists():
            px, py = [], []
            with scen_csv.open("r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    scen_rows_count += 1
                    px.append([
                        float(row["grid_cap_kw"]),
                        float(row["demand_kw"]),
                        float(row["urgent_power_kw"]),
                        float(row["flexible_requested_kw"]),
                        float(row["occupied_bays"]),
                        float(row["queue_22kw_count"]),
                        float(row["queue_50kw_count"]),
                        1.0 if row["bay_22kw_available"].lower() == "true" else 0.0,
                        1.0 if row["bay_50kw_available"].lower() == "true" else 0.0,
                        float(row["vehicle_onboard_max_kw"]),
                        float(row["vehicle_soc_pct"]),
                        float(row["departure_slack_min"]),
                        float(row["waiting_min"]),
                        1.0 if row["is_urgent"].lower() == "true" else 0.0,
                        float(row["solar_generation_kw"]),
                    ])
                    py.append(self._map_policy_action(row["recommended_action"]))
            paired_p = list(zip(px, py))
            random.Random(42).shuffle(paired_p)
            px_s = [p[0] for p in paired_p]
            py_s = [p[1] for p in paired_p]
            split = int(len(px_s) * 0.8)
            self.policy_forest.trees.clear()
            self.policy_forest.batch_history.clear()
            self.policy_forest.total_samples_seen = 0
            self.policy_forest.fit_batch(
                px_s[:split], py_s[:split], n_new_trees=32, batch_id="scheduler_scenarios_12k", eval_X=px_s[split:], eval_y=py_s[split:], balanced_weights=True
            )

        # Summarize training data across all 4 folders (including session training CSVs)
        sessions_count = 0
        for _, ds_path in dataset_dirs:
            sc = ds_path / "ev_sessions_training.csv"
            if sc.exists():
                with sc.open("r", encoding="utf-8") as f:
                    sessions_count += sum(1 for _ in f) - 1
        cs = self.workspace_root / "evstation_synthetic_dataset" / "charging_sessions.csv"
        if cs.exists():
            with cs.open("r", encoding="utf-8") as f:
                sessions_count += sum(1 for _ in f) - 1

        self.dataset_summary = {
            "datasets_loaded": [
                "balanced dataset",
                "peak burst heavy dataset",
                "grid tests and faults dataset",
                "evstation_synthetic_dataset",
            ],
            "total_microgrid_intervals": total_micro_rows + synth_rows_count,
            "total_sessions_analyzed": sessions_count,
            "total_queue_snapshots": q_rows_count,
            "total_scheduler_scenarios": scen_rows_count,
            "shortage_eval": self.shortage_forest.batch_history[-1] if self.shortage_forest.batch_history else {},
            "bess_enable_eval": self.bess_enable_forest.batch_history[-1] if self.bess_enable_forest.batch_history else {},
            "queue_eta_eval": self.queue_eta_forest.batch_history[-1] if self.queue_eta_forest.batch_history else {},
            "policy_eval": self.policy_forest.batch_history[-1] if self.policy_forest.batch_history else {},
        }
        self.save()
        return self.get_analytics()

    def predict_microgrid_bess_decision(
        self,
        hour_of_day: int,
        solar_kw: float,
        demand_kw: float,
        grid_cap_kw: float,
        bess_soc_kwh: float,
        queue_50_len: int,
        queue_22_len: int,
        ambient_temp_c: float,
        peak_tariff_active: bool,
    ) -> Dict[str, Any]:
        """Predict shortage risk & automate BESS enablement / solar storage."""
        x = [
            float(hour_of_day),
            float(solar_kw),
            float(demand_kw),
            float(grid_cap_kw),
            float(bess_soc_kwh),
            float(queue_50_len),
            float(queue_22_len),
            float(ambient_temp_c),
            1.0 if peak_tariff_active else 0.0,
        ]
        shortage_probs = self.shortage_forest.predict_proba(x)
        shortage_prob = shortage_probs[1] if len(shortage_probs) > 1 else 0.0
        bess_probs = self.bess_enable_forest.predict_proba(x)
        bess_charge_prob = bess_probs[1] if len(bess_probs) > 1 else 0.0
        bess_discharge_prob = bess_probs[2] if len(bess_probs) > 2 else 0.0
        bess_prob = round(bess_discharge_prob, 3)

        # Operational BESS automation decision combining ML forecast + physical microgrid guardrails
        # During daytime solar hours (solar_kw >= 0.5), prioritize solar charging unless station load
        # exceeds utility grid cap + live solar generation, or evening peak surge needs shaving.
        over_cap = demand_kw > (grid_cap_kw + solar_kw)
        peak_stress = peak_tariff_active and (demand_kw > grid_cap_kw * 0.85 or (shortage_prob >= 0.55 and solar_kw < 2.0))
        should_discharge = (over_cap or peak_stress or (bess_discharge_prob >= 0.65 and solar_kw < 2.0)) and bess_soc_kwh > 2.0
        should_charge_solar = (not should_discharge) and solar_kw >= 0.5 and bess_soc_kwh < 49.9 and (demand_kw < grid_cap_kw + solar_kw - 0.5)

        if should_discharge:
            action = "discharge_boost"
            rationale = f"ML Shortage Prob {shortage_prob:.0%} (Demand {demand_kw:.1f}kW vs Cap {grid_cap_kw:.0f}kW): BESS boosting up to +25 kW."
        elif should_charge_solar:
            action = "charge_solar"
            rationale = f"Daytime Solar ({solar_kw:.1f} kW): automatically charging 50 kWh BESS ({bess_soc_kwh:.1f}/50 kWh)."
        else:
            action = "idle"
            rationale = f"Grid stable (ML Shortage Prob {shortage_prob:.0%}); holding BESS reserve at {bess_soc_kwh:.1f} kWh."

        return {
            "shortage_risk_prob": round(shortage_prob, 3),
            "bess_trigger_prob": round(bess_prob, 3),
            "recommended_action": action,
            "rationale": rationale,
        }

    def predict_queue_wait_min(
        self,
        is_50kw_lane: bool,
        vehicles_ahead: int,
        queue_length: int,
        active_sessions: int,
        grid_cap_kw: float,
        algo_name: str,
        mean_service_min: float,
    ) -> float:
        x = [
            1.0 if is_50kw_lane else 0.0,
            float(vehicles_ahead),
            float(queue_length),
            float(active_sessions),
            float(grid_cap_kw),
            ALGO_CODE_MAP.get(algo_name, 1.0),
            float(mean_service_min),
        ]
        return float(self.queue_eta_forest.predict(x))

    def predict_policy_recommendation(self, state_vec: List[float]) -> Dict[str, Any]:
        probs = self.policy_forest.predict_proba(state_vec)
        best_idx = max(range(len(probs)), key=lambda i: probs[i])
        return {
            "predicted_action": self.policy_forest.class_labels[best_idx],
            "confidence": probs[best_idx],
        }

    def record_live_observation(
        self,
        hour_of_day: int,
        solar_kw: float,
        demand_kw: float,
        grid_cap_kw: float,
        bess_soc_kwh: float,
        queue_50_len: int,
        queue_22_len: int,
        ambient_temp_c: float,
        peak_tariff_active: bool,
        shortage_occurred: bool,
    ) -> Optional[Dict[str, Any]]:
        """Buffer live observation and trigger incremental warm-start retraining every N sessions (Req #27)."""
        x = [
            float(hour_of_day),
            float(solar_kw),
            float(demand_kw),
            float(grid_cap_kw),
            float(bess_soc_kwh),
            float(queue_50_len),
            float(queue_22_len),
            float(ambient_temp_c),
            1.0 if peak_tariff_active else 0.0,
        ]
        self.live_buffer.append((x, 1 if shortage_occurred else 0))
        if len(self.live_buffer) >= self.live_retrain_batch_size:
            return self.retrain_on_live_buffer()
        return None

    def retrain_on_live_buffer(self) -> Optional[Dict[str, Any]]:
        if not self.live_buffer:
            return None
        self.live_retrain_count += 1
        bx = [item[0] for item in self.live_buffer]
        by = [item[1] for item in self.live_buffer]
        # Pad tiny live buffers with recent replay samples if under min_samples_leaf
        if len(bx) < 16:
            bx = bx * (16 // len(bx) + 1)
            by = by * (16 // len(by) + 1)
        batch_id = f"live_batch_{self.live_retrain_count:03d}"
        metrics = self.shortage_forest.fit_batch(
            bx, by, n_new_trees=2, batch_id=batch_id, balanced_weights=True
        )
        self.live_buffer.clear()
        self.save()
        return metrics

    def get_analytics(self) -> Dict[str, Any]:
        return {
            "dataset_summary": self.dataset_summary,
            "shortage_model": {
                "name": self.shortage_forest.name,
                "total_trees": len(self.shortage_forest.trees),
                "total_samples_seen": self.shortage_forest.total_samples_seen,
                "latest_metrics": self.shortage_forest.batch_history[-1] if self.shortage_forest.batch_history else {},
                "batch_history": self.shortage_forest.batch_history,
                "feature_importances": self.shortage_forest.get_feature_importances(),
            },
            "bess_enable_model": {
                "name": self.bess_enable_forest.name,
                "total_trees": len(self.bess_enable_forest.trees),
                "total_samples_seen": self.bess_enable_forest.total_samples_seen,
                "latest_metrics": self.bess_enable_forest.batch_history[-1] if self.bess_enable_forest.batch_history else {},
                "feature_importances": self.bess_enable_forest.get_feature_importances(),
            },
            "queue_eta_model": {
                "name": self.queue_eta_forest.name,
                "total_trees": len(self.queue_eta_forest.trees),
                "total_samples_seen": self.queue_eta_forest.total_samples_seen,
                "latest_metrics": self.queue_eta_forest.batch_history[-1] if self.queue_eta_forest.batch_history else {},
                "feature_importances": self.queue_eta_forest.get_feature_importances(),
            },
            "policy_model": {
                "name": self.policy_forest.name,
                "total_trees": len(self.policy_forest.trees),
                "total_samples_seen": self.policy_forest.total_samples_seen,
                "latest_metrics": self.policy_forest.batch_history[-1] if self.policy_forest.batch_history else {},
                "feature_importances": self.policy_forest.get_feature_importances(),
            },
            "continuous_learning": {
                "batch_size_threshold": self.live_retrain_batch_size,
                "live_buffer_count": len(self.live_buffer),
                "live_retrain_count": self.live_retrain_count,
            },
        }

    def save(self) -> None:
        self.artifact_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "dataset_summary": self.dataset_summary,
            "shortage_forest": self.shortage_forest.to_dict(),
            "bess_enable_forest": self.bess_enable_forest.to_dict(),
            "queue_eta_forest": self.queue_eta_forest.to_dict(),
            "policy_forest": self.policy_forest.to_dict(),
            "live_retrain_count": self.live_retrain_count,
        }
        self.artifact_path.write_text(json.dumps(payload), encoding="utf-8")

    def load_or_train(self) -> Dict[str, Any]:
        if self.artifact_path.exists():
            try:
                data = json.loads(self.artifact_path.read_text(encoding="utf-8"))
                self.dataset_summary = data.get("dataset_summary", {})
                self.shortage_forest = WarmStartRandomForest.from_dict(data["shortage_forest"])
                self.bess_enable_forest = WarmStartRandomForest.from_dict(data["bess_enable_forest"])
                self.queue_eta_forest = WarmStartRandomForest.from_dict(data["queue_eta_forest"])
                self.policy_forest = WarmStartRandomForest.from_dict(data["policy_forest"])
                self.live_retrain_count = data.get("live_retrain_count", 0)
                return self.get_analytics()
            except Exception:
                pass
        return self.train_all_datasets()
