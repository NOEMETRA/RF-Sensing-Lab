#!/usr/bin/env python3
"""Independent blind holdout runner & evaluator for DualTimescaleAdaptiveEngine.

Stores all holdout captures strictly under evidence/holdout/<holdout_id>/,
completely separate from development runs (run1..run3). Evaluates both the
original benchmark detectors and DualTimescaleAdaptiveEngine calibrated strictly
on run1/static_empty.json without modifying any parameters or thresholds.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from adaptive_engine import DualTimescaleAdaptiveEngine
from two_phase_experiment import CONDITION_META, DEFAULT_TRAIN_REF, acquire_phase, countdown, wait_confirmation
from validate_adaptive import eval_original_detectors, measure_adaptive_recovery

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOLDOUT_ROOT = os.path.join(REPO_ROOT, "evidence", "holdout")


def evaluate_holdout_dir(holdout_dir, train_ref=DEFAULT_TRAIN_REF, order="ABC"):
    cond_map = {}
    for cname, meta in CONDITION_META.items():
        p = os.path.join(holdout_dir, meta["filename"])
        if os.path.exists(p):
            cond_map[cname] = json.load(open(p))["samples"]
    if not cond_map:
        raise FileNotFoundError(f"No condition JSONs found in {holdout_dir}")

    train_samples = json.load(open(train_ref))["samples"]
    orig_res, _ = eval_original_detectors(train_samples, cond_map, mode="wifi_only")

    eng = DualTimescaleAdaptiveEngine(feature_mode="full").fit(train_samples)
    adapt_res = {
        cname: eng.run(samples, update_baseline=True)["summary"]
        for cname, samples in cond_map.items()
    }

    seq_names = ("STATIC_EMPTY", "DYNAMIC_MOVEMENT", "STATIC_OCCUPIED") if order == "ABC" else ("STATIC_OCCUPIED", "DYNAMIC_MOVEMENT", "STATIC_EMPTY")
    ordered = [(c, cond_map[c]) for c in seq_names if c in cond_map]
    recovery = measure_adaptive_recovery(eng, ordered)[0] if len(ordered) >= 2 else None

    out = {
        "evaluation_type": "INDEPENDENT_BLIND_HOLDOUT",
        "calibration_reference": train_ref,
        "holdout_dir": holdout_dir,
        "order": order,
        "original_wifi_only_benchmark": orig_res,
        "adaptive_engine_full": adapt_res,
        "adaptive_sequence_and_recovery": recovery,
    }
    out_path = os.path.join(holdout_dir, "holdout_evaluation.json")
    with open(out_path, "w", encoding="utf-8") as fp:
        json.dump(out, fp, indent=2)
    return out, out_path


def main():
    ap = argparse.ArgumentParser(description="Acquire and evaluate independent holdout campaigns.")
    ap.add_argument("--holdout-id", required=True, help="Holdout ID (e.g. holdout_abc_1)")
    ap.add_argument("--order", choices=("ABC", "CBA"), default="ABC")
    ap.add_argument("--rate-hz", type=float, default=5.0)
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--countdown", type=int, default=15)
    ap.add_argument("--source-ip", default="192.168.1.136")
    ap.add_argument("--train-ref", default=DEFAULT_TRAIN_REF)
    ap.add_argument("--evaluate-only", action="store_true")
    args = ap.parse_args()

    holdout_dir = os.path.join(HOLDOUT_ROOT, args.holdout_id)
    os.makedirs(holdout_dir, exist_ok=True)
    seq = ["STATIC_EMPTY", "DYNAMIC_MOVEMENT", "STATIC_OCCUPIED"] if args.order == "ABC" else ["STATIC_OCCUPIED", "DYNAMIC_MOVEMENT", "STATIC_EMPTY"]

    if not args.evaluate_only:
        for cname in seq:
            meta = CONDITION_META[cname]
            wait_confirmation(f"[HOLDOUT {args.holdout_id}] " + meta["prompt"])
            countdown(args.countdown, cname)
            data = acquire_phase(cname, args.duration, args.rate_hz, args.source_ip, f"{args.holdout_id}_{cname.lower()}")
            with open(os.path.join(holdout_dir, meta["filename"]), "w", encoding="utf-8") as fp:
                json.dump(data, fp, indent=2)

    out, out_path = evaluate_holdout_dir(holdout_dir, train_ref=args.train_ref, order=args.order)
    print(f"Saved holdout evaluation -> {out_path}")
    print(json.dumps(out["adaptive_engine_full"], indent=2))


if __name__ == "__main__":
    main()
