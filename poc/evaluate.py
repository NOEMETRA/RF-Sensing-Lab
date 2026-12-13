#!/usr/bin/env python3
"""Evaluation, repeatability, and sensor ablation pipeline for RF sensing."""

import argparse
import json
import os
import sys
import numpy as np
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from features import ABLATION_MODES, BaselineScaler, extract_features
from detectors import (
    AdaptiveZDetector,
    CUSUMDetector,
    EWMADetector,
    IsolationForestDetector,
    PCADetector,
)


def build_detectors():
    return [
        ("AdaptiveZ_static", AdaptiveZDetector(quantile=0.99, margin=1.05, adaptive_alpha=0.0)),
        ("AdaptiveZ_rolling", AdaptiveZDetector(quantile=0.99, margin=1.05, adaptive_alpha=0.05)),
        ("EWMA", EWMADetector(lam=0.25, quantile=0.99, margin=1.05)),
        ("CUSUM", CUSUMDetector(slack_k_sigma=0.75, decay=0.92, quantile=0.99, margin=1.10)),
        ("PCA", PCADetector(variance_ratio=0.90, quantile=0.99, margin=1.05)),
        ("IsolationForest", IsolationForestDetector(n_trees=100, max_samples=256, seed=42, quantile=0.99, margin=1.02)),
    ]


def count_episodes(preds):
    episodes = 0
    in_ep = False
    for p in preds:
        if p == 1 and not in_ep:
            episodes += 1
            in_ep = True
        elif p == 0:
            in_ep = False
    return episodes


def find_event_intervals(labels, t_arr, negative_labels=("static_baseline", "unperturbed")):
    intervals = []
    start_idx = None
    cur_label = None
    for i, lbl in enumerate(labels):
        is_pos = lbl not in negative_labels
        if is_pos and start_idx is None:
            start_idx = i
            cur_label = lbl
        elif is_pos and lbl != cur_label:
            intervals.append((start_idx, i - 1, cur_label, float(t_arr[start_idx]), float(t_arr[i - 1])))
            start_idx = i
            cur_label = lbl
        elif not is_pos and start_idx is not None:
            intervals.append((start_idx, i - 1, cur_label, float(t_arr[start_idx]), float(t_arr[i - 1])))
            start_idx = None
            cur_label = None
    if start_idx is not None:
        intervals.append((start_idx, len(labels) - 1, cur_label, float(t_arr[start_idx]), float(t_arr[-1])))
    return intervals


def score_predictions(preds, labels, t_arr, negative_labels=("static_baseline", "unperturbed")):
    y_true = np.array([0 if lbl in negative_labels else 1 for lbl in labels], dtype=int)
    preds = np.asarray(preds, dtype=int)
    neg_mask = y_true == 0
    pos_mask = y_true == 1

    fp = int(np.sum(preds[neg_mask] == 1))
    tn = int(np.sum(preds[neg_mask] == 0))
    fpr = float(fp / max(1, fp + tn))

    dur_neg_min = max(1e-6, float(np.sum(neg_mask)) * (float(np.median(np.diff(t_arr))) if len(t_arr) > 1 else 0.2) / 60.0)
    neg_episodes = count_episodes(preds[neg_mask]) if np.any(neg_mask) else 0

    metrics = {
        "samples_neg": int(np.sum(neg_mask)),
        "samples_pos": int(np.sum(pos_mask)),
        "fp": fp,
        "tn": tn,
        "fpr": round(fpr, 4),
        "false_alarm_episodes": neg_episodes,
        "false_alarms_per_min": round(neg_episodes / dur_neg_min, 3),
    }

    if np.any(pos_mask):
        tp = int(np.sum(preds[pos_mask] == 1))
        fn = int(np.sum(preds[pos_mask] == 0))
        sample_tpr = tp / max(1, tp + fn)
        sample_prec = tp / max(1, tp + fp)
        f1 = (2 * sample_prec * sample_tpr / (sample_prec + sample_tpr)) if (sample_prec + sample_tpr) > 0 else 0.0

        intervals = find_event_intervals(labels, t_arr, negative_labels)
        detected_events = 0
        latencies = []
        for s_i, e_i, lbl, t_s, t_e in intervals:
            seg = preds[s_i : e_i + 1]
            hits = np.where(seg == 1)[0]
            if len(hits) > 0:
                detected_events += 1
                first_idx = s_i + int(hits[0])
                latencies.append(float(t_arr[first_idx] - t_s))
        metrics.update({
            "tp": tp,
            "fn": fn,
            "sample_tpr": round(float(sample_tpr), 4),
            "sample_precision": round(float(sample_prec), 4),
            "sample_f1": round(float(f1), 4),
            "events_total": len(intervals),
            "events_detected": detected_events,
            "event_recall": round(detected_events / max(1, len(intervals)), 4),
            "detection_latency_s_median": round(float(np.median(latencies)), 3) if latencies else None,
            "detection_latency_s_mean": round(float(np.mean(latencies)), 3) if latencies else None,
        })
    return metrics


def baseline_repeatability(train_samples, val_samples, window=10):
    X_tr, names, _, _ = extract_features(train_samples, window=window, ablation="wifi_plus_webcube")
    X_va, _, _, _ = extract_features(val_samples, window=window, ablation="wifi_plus_webcube")
    key_feats = [
        "w0_sig", "w0_c0", "w0_c1", "w0_c_diff",
        "w1_sig", "w1_c0", "w1_c1", "w1_c_diff", "w1_ack_sig",
        "zte_rssi", "zte_rscp", "zte_ecio", "temp_iwlwifi", "temp_mt7925",
    ]
    report = {}
    for kf in key_feats:
        if kf not in names:
            continue
        j = names.index(kf)
        a = X_tr[:, j][~np.isnan(X_tr[:, j])]
        b = X_va[:, j][~np.isnan(X_va[:, j])]
        if len(a) < 3 or len(b) < 3:
            continue
        ks_stat, ks_p = stats.ks_2samp(a, b)
        report[kf] = {
            "train_mean": round(float(np.mean(a)), 3),
            "train_std": round(float(np.std(a)), 3),
            "val_mean": round(float(np.mean(b)), 3),
            "val_std": round(float(np.std(b)), 3),
            "mean_shift": round(float(np.mean(b) - np.mean(a)), 3),
            "ks_stat": round(float(ks_stat), 4),
            "ks_pvalue": round(float(ks_p), 4),
        }
    return report


def run_evaluation(train_samples, val_samples, labeled_campaigns=None, window=10):
    repeatability = baseline_repeatability(train_samples, val_samples, window=window)
    ablation_results = {}

    for mode in ABLATION_MODES:
        X_tr, fnames, _, _ = extract_features(train_samples, window=window, ablation=mode)
        X_va, _, t_va, lbl_va = extract_features(val_samples, window=window, ablation=mode)

        scaler = BaselineScaler(min_std=0.25).fit(X_tr)
        Z_tr = scaler.transform(X_tr)
        Z_va = scaler.transform(X_va)

        mode_entry = {
            "feature_count": len(fnames),
            "active_feature_count": int(np.sum(scaler.active_mask)),
            "static_validation": {},
            "campaigns": {},
        }

        fitted = []
        for det_name, det in build_detectors():
            det.fit(Z_tr, active_mask=scaler.active_mask)
            fitted.append((det_name, det))
            preds_tr, scores_tr = det.predict(Z_tr)
            preds_va, scores_va = det.predict(Z_va)
            m_va = score_predictions(preds_va, lbl_va, t_va)
            m_va["train_fpr"] = round(float(np.mean(preds_tr)), 4)
            m_va["threshold"] = round(float(det.threshold), 4)
            m_va["val_score_mean"] = round(float(np.mean(scores_va)), 4)
            m_va["val_score_p95"] = round(float(np.quantile(scores_va, 0.95)), 4)
            mode_entry["static_validation"][det_name] = m_va

        if labeled_campaigns:
            for camp_name, camp_samples in labeled_campaigns.items():
                X_c, _, t_c, lbl_c = extract_features(camp_samples, window=window, ablation=mode)
                Z_c = scaler.transform(X_c)
                camp_res = {}
                for det_name, det in fitted:
                    preds_c, _ = det.predict(Z_c)
                    camp_res[det_name] = score_predictions(preds_c, lbl_c, t_c)
                mode_entry["campaigns"][camp_name] = camp_res

        ablation_results[mode] = mode_entry

    return {
        "window_samples": window,
        "train_samples": len(train_samples),
        "val_samples": len(val_samples),
        "baseline_repeatability": repeatability,
        "ablation": ablation_results,
    }


def main():
    ap = argparse.ArgumentParser(description="Evaluate RF sensing baselines and ablations.")
    ap.add_argument("--train-baseline", required=True)
    ap.add_argument("--val-baseline", required=True)
    ap.add_argument("--campaigns", nargs="*", default=[], help="Optional labeled campaign JSON files")
    ap.add_argument("--window", type=int, default=10)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    train_samples = json.load(open(args.train_baseline))["samples"]
    val_samples = json.load(open(args.val_baseline))["samples"]
    labeled = {}
    for path in args.campaigns:
        data = json.load(open(path))
        name = data.get("summary", {}).get("campaign") or os.path.basename(path)
        labeled[name] = data["samples"]

    report = run_evaluation(train_samples, val_samples, labeled_campaigns=labeled, window=args.window)
    with open(args.output, "w", encoding="utf-8") as fp:
        json.dump(report, fp, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
