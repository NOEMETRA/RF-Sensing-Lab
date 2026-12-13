#!/usr/bin/env python3
"""Blind cross-run RF sensing validator (no threshold recalibration on test data).

Calibrates scalers and existing detectors strictly on a reference STATIC_EMPTY
dataset (e.g. run1/static_empty.json) using fast Wi-Fi features ONLY
(wlan0_only, wlan1_only, wifi_only; cellular metrics excluded from detectors
but retained in descriptive dataset statistics).
"""

import argparse
import json
import math
import os
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from features import BaselineScaler, extract_features
from evaluate import build_detectors, count_episodes
from compare_ab import summarize_dataset

FAST_DETECTOR_MODES = ("wlan0_only", "wlan1_only", "wifi_only")


def analyze_chain_series(values, mad_k=3.5):
    """Per-chain missingness, dispersion, and MAD-based outlier statistics."""
    n_total = len(values)
    present = [float(v) for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    n_present = len(present)
    n_missing = n_total - n_present
    if n_present == 0:
        return {
            "n_total": n_total, "n_present": 0, "n_missing": n_missing,
            "missing_rate": 1.0 if n_total > 0 else 0.0,
            "mean": None, "var": None, "std": None, "median": None, "iqr": None,
            "min": None, "max": None, "outlier_count": 0, "outlier_rate": 0.0, "outlier_values": [],
        }
    arr = np.array(present, dtype=float)
    med = float(np.median(arr))
    q25, q75 = float(np.quantile(arr, 0.25)), float(np.quantile(arr, 0.75))
    iqr = q75 - q25
    mad = float(np.median(np.abs(arr - med)))
    scale = max(1.4826 * mad, 1.0)  # floor 1 dB integer quantization
    outlier_mask = np.abs(arr - med) > (mad_k * scale)
    outliers = [round(float(x), 2) for x in arr[outlier_mask]]
    return {
        "n_total": n_total,
        "n_present": n_present,
        "n_missing": n_missing,
        "missing_rate": round(n_missing / max(1, n_total), 4),
        "mean": round(float(np.mean(arr)), 4),
        "var": round(float(np.var(arr)), 4),
        "std": round(float(np.std(arr)), 4),
        "median": round(med, 4),
        "iqr": round(iqr, 4),
        "min": round(float(np.min(arr)), 4),
        "max": round(float(np.max(arr)), 4),
        "outlier_count": int(np.sum(outlier_mask)),
        "outlier_rate": round(float(np.sum(outlier_mask)) / n_present, 4),
        "outlier_values": outliers[:20],
    }


def analyze_all_chains(samples):
    def ch(iface, idx):
        return [s[iface]["chains_dbm"][idx] if len(s[iface].get("chains_dbm", [])) > idx else None for s in samples]

    return {
        "wlan0_chain0": analyze_chain_series(ch("wlan0", 0)),
        "wlan0_chain1": analyze_chain_series(ch("wlan0", 1)),
        "wlan1_chain0": analyze_chain_series(ch("wlan1", 0)),
        "wlan1_chain1": analyze_chain_series(ch("wlan1", 1)),
    }


def _episode_durations_s(preds, t_arr):
    durs = []
    start = None
    dt_med = float(np.median(np.diff(t_arr))) if len(t_arr) > 1 else 0.2
    for i, p in enumerate(preds):
        if p == 1 and start is None:
            start = i
        elif p == 0 and start is not None:
            durs.append(float(t_arr[i - 1] - t_arr[start] + dt_med))
            start = None
    if start is not None:
        durs.append(float(t_arr[-1] - t_arr[start] + dt_med))
    return durs


def evaluate_condition(samples, scaler, fitted_detectors, mode, window=10):
    X, _, t_arr, _ = extract_features(samples, window=window, ablation=mode)
    Z = scaler.transform(X)
    dur_s = float(t_arr[-1] - t_arr[0]) if len(t_arr) > 1 else (len(samples) * 0.2)
    dur_min = max(dur_s / 60.0, 1e-6)

    per_detector = {}
    for det_name, det in fitted_detectors:
        preds, scores = det.predict(Z)
        thr = max(float(det.threshold), 1e-9)
        norm = scores / thr
        ep_durs = _episode_durations_s(preds, t_arr)
        hits = np.where(preds == 1)[0]
        per_detector[det_name] = {
            "threshold": round(float(det.threshold), 4),
            "per_sample": {
                "n": int(len(preds)),
                "alarms": int(np.sum(preds)),
                "alarm_rate": round(float(np.mean(preds)), 4),
                "norm_mean": round(float(np.mean(norm)), 4),
                "norm_p95": round(float(np.quantile(norm, 0.95)), 4),
                "norm_max": round(float(np.max(norm)), 4),
            },
            "per_episode": {
                "episode_count": len(ep_durs),
                "episodes_per_min": round(len(ep_durs) / dur_min, 3),
                "episode_dur_mean_s": round(float(np.mean(ep_durs)), 3) if ep_durs else 0.0,
                "episode_dur_max_s": round(float(np.max(ep_durs)), 3) if ep_durs else 0.0,
                "first_trigger_s": round(float(t_arr[hits[0]]), 3) if len(hits) > 0 else None,
            },
            "per_session": {
                "any_alarm": bool(len(hits) > 0),
                "sustained_alarm_ge_5pct": bool(float(np.mean(preds)) >= 0.05),
                "sustained_alarm_ge_10pct": bool(float(np.mean(preds)) >= 0.10),
            },
        }
    return per_detector


def analyze_cusum_recovery(ordered_segments, scaler, cusum_det, mode, window=10):
    """Evaluate CUSUM persistence and post-movement recovery across an ordered sequence (e.g. A->B->C or C->B->A)."""
    if not ordered_segments:
        return {}
    concat = []
    seg_bounds = []
    offset_t = 0.0
    for cond_name, samples in ordered_segments:
        start_idx = len(concat)
        for i, s in enumerate(samples):
            sc = dict(s)
            sc["t_rel_s"] = round(offset_t + float(s.get("t_rel_s", i * 0.2)), 4)
            sc["label"] = cond_name
            concat.append(sc)
        end_idx = len(concat) - 1
        seg_bounds.append((cond_name, start_idx, end_idx))
        if len(samples) > 1:
            offset_t += float(samples[-1].get("t_rel_s", 0.0) - samples[0].get("t_rel_s", 0.0)) + 0.2

    X, _, t_arr, _ = extract_features(concat, window=window, ablation=mode)
    Z = scaler.transform(X)
    preds, scores = cusum_det.predict(Z)
    thr = max(float(cusum_det.threshold), 1e-9)
    norm = scores / thr

    post_b_recovery = None
    for idx, (cname, s_i, e_i) in enumerate(seg_bounds):
        if cname == "DYNAMIC_MOVEMENT" and idx + 1 < len(seg_bounds):
            next_name, ns_i, ne_i = seg_bounds[idx + 1]
            # Check how long after entering next static segment CUSUM stays > threshold
            post_preds = preds[ns_i : ne_i + 1]
            post_t = t_arr[ns_i : ne_i + 1]
            t_enter = float(t_arr[ns_i])
            if preds[ns_i] == 0:
                recovery_s = 0.0
            else:
                zeros = np.where(post_preds == 0)[0]
                recovery_s = round(float(post_t[zeros[0]] - t_enter), 3) if len(zeros) > 0 else None
            post_b_recovery = {
                "transition": f"DYNAMIC_MOVEMENT -> {next_name}",
                "entry_norm_score": round(float(norm[ns_i]), 4),
                "peak_norm_during_dynamic": round(float(np.max(norm[s_i : e_i + 1])), 4),
                "recovery_to_below_thr_s": recovery_s,
                "post_segment_tail_alarm_rate": round(float(np.mean(post_preds[len(post_preds)//2:])), 4),
            }
            break

    return {
        "order": " -> ".join(c for c, _, _ in seg_bounds),
        "post_dynamic_recovery": post_b_recovery,
        "segment_scores": {
            cname: {
                "alarm_rate": round(float(np.mean(preds[s_i : e_i + 1])), 4),
                "norm_mean": round(float(np.mean(norm[s_i : e_i + 1])), 4),
                "norm_max": round(float(np.max(norm[s_i : e_i + 1])), 4),
            }
            for cname, s_i, e_i in seg_bounds
        },
    }


def fit_reference_detectors(train_samples, window=10):
    """Fit scalers and fast Wi-Fi detectors strictly on reference STATIC_EMPTY."""
    models = {}
    for mode in FAST_DETECTOR_MODES:
        X_tr, _, _, _ = extract_features(train_samples, window=window, ablation=mode)
        scaler = BaselineScaler(min_std=0.25).fit(X_tr)
        Z_tr = scaler.transform(X_tr)
        fitted = []
        for det_name, det in build_detectors():
            det.fit(Z_tr, active_mask=scaler.active_mask)
            fitted.append((det_name, det))
        models[mode] = (scaler, fitted)
    return models


def plot_three_conditions(train_samples, cond_map, out_png, order=("STATIC_EMPTY", "DYNAMIC_MOVEMENT", "STATIC_OCCUPIED"), window=10, title_prefix="3-Condition Validation"):
    """Plot A, B, C side by side with identical Y-axis and X-axis scales (detectors calibrated on train_samples)."""
    models = fit_reference_detectors(train_samples, window=window)
    scaler_w1, dets_w1 = models["wlan1_only"]

    cols_by_cond = {}
    t_by_cond = {}
    dscores_by_cond = {}
    max_t = 60.0

    for cname in order:
        if cname not in cond_map:
            continue
        samples = cond_map[cname]
        X_all, fnames, t_arr, _ = extract_features(samples, window=window, ablation="wifi_plus_webcube")
        cols_by_cond[cname] = {n: X_all[:, i] for i, n in enumerate(fnames)}
        t_by_cond[cname] = t_arr
        if len(t_arr) > 0:
            max_t = max(max_t, float(t_arr[-1]))

        Xw1, _, _, _ = extract_features(samples, window=window, ablation="wlan1_only")
        Zw1 = scaler_w1.transform(Xw1)
        dscores = {}
        for dname, det in dets_w1:
            if dname in ("EWMA", "CUSUM", "PCA", "IsolationForest"):
                _, s = det.predict(Zw1)
                dscores[dname] = np.maximum(s / max(float(det.threshold), 1e-6), 1e-2)
        dscores_by_cond[cname] = dscores

    active_order = [c for c in order if c in cond_map]
    ncols = len(active_order)
    fig, axes = plt.subplots(5, ncols, figsize=(5.2 * ncols, 13), sharex="col", sharey="row")
    if ncols == 1:
        axes = axes[:, np.newaxis]
    fig.suptitle(f"{title_prefix} ({' -> '.join(active_order)}) — Scale identiche, calibrato su run1/STATIC_EMPTY", fontsize=12, fontweight="bold")

    for col_idx, cname in enumerate(active_order):
        t_arr = t_by_cond[cname]
        cols = cols_by_cond[cname]
        dscores = dscores_by_cond[cname]

        ax = axes[0, col_idx]
        ax.set_title(cname, fontsize=10, fontweight="bold")
        ax.plot(t_arr, cols["w1_c0"], label="w1 c0", lw=1.0)
        ax.plot(t_arr, cols["w1_c1"], label="w1 c1", lw=1.0)
        ax.plot(t_arr, cols["w1_ack_sig"], label="w1 ACK", ls="--", lw=0.8, alpha=0.8)
        if col_idx == 0:
            ax.set_ylabel("wlan1 RSSI (dBm)")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=3, fontsize=7)

        ax = axes[1, col_idx]
        ax.plot(t_arr, cols["w0_c0"], label="w0 c0", lw=1.0)
        ax.plot(t_arr, cols["w0_c1"], label="w0 c1", lw=1.0)
        if col_idx == 0:
            ax.set_ylabel("wlan0 RSSI (dBm)")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=2, fontsize=7)

        ax = axes[2, col_idx]
        ax.plot(t_arr, cols["w1_c_diff"], label="w1 (c0-c1)", lw=1.0)
        ax.plot(t_arr, cols["w0_c_diff"], label="w0 (c0-c1)", lw=0.9, alpha=0.8)
        ax.plot(t_arr, cols["w1_sig_var"], label="w1 sig var", ls=":", lw=1.1)
        if col_idx == 0:
            ax.set_ylabel("Diff (dB) / Var")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=3, fontsize=7)

        ax = axes[3, col_idx]
        ax.plot(t_arr, cols["zte_rssi"], label="MF17A RSSI", lw=1.1)
        ax.plot(t_arr, cols["zte_rscp"], label="MF17A RSCP", lw=1.1)
        if col_idx == 0:
            ax.set_ylabel("MF17A (dBm) [no det]")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=2, fontsize=7)

        ax = axes[4, col_idx]
        for dname, vals in dscores.items():
            ax.plot(t_arr, vals, label=dname, lw=1.0)
        ax.axhline(1.0, color="red", ls="--", lw=1.0, label="Thr (1.0)")
        ax.set_yscale("log")
        if col_idx == 0:
            ax.set_ylabel("Det Score / Thr (log)")
        ax.set_xlabel("Elapsed Time (s)")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=3, fontsize=7)

    for r in range(5):
        for c in range(ncols):
            axes[r, c].set_xlim(0.0, max_t)

    plt.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def validate_campaign(train_samples, cond_map, order, extra_static_baselines=None, window=10):
    models = fit_reference_detectors(train_samples, window=window)

    chain_analysis = {cname: analyze_all_chains(s) for cname, s in cond_map.items()}
    summaries = {cname: summarize_dataset(s) for cname, s in cond_map.items()}

    # Variance repeatability ratios (B/A, C/A, B/C) per chain
    variance_ratios = {}
    if "STATIC_EMPTY" in chain_analysis:
        for other in ("DYNAMIC_MOVEMENT", "STATIC_OCCUPIED"):
            if other in chain_analysis:
                ratios = {}
                for ch_name in ("wlan0_chain0", "wlan0_chain1", "wlan1_chain0", "wlan1_chain1"):
                    va = chain_analysis["STATIC_EMPTY"][ch_name]["var"]
                    vo = chain_analysis[other][ch_name]["var"]
                    if va is not None and vo is not None:
                        ratios[ch_name] = round(vo / max(va, 1e-6), 3)
                variance_ratios[f"{other}_over_STATIC_EMPTY"] = ratios
    if "DYNAMIC_MOVEMENT" in chain_analysis and "STATIC_OCCUPIED" in chain_analysis:
        ratios = {}
        for ch_name in ("wlan0_chain0", "wlan0_chain1", "wlan1_chain0", "wlan1_chain1"):
            vc = chain_analysis["STATIC_OCCUPIED"][ch_name]["var"]
            vb = chain_analysis["DYNAMIC_MOVEMENT"][ch_name]["var"]
            if vc is not None and vb is not None:
                ratios[ch_name] = round(vb / max(vc, 1e-6), 3)
        variance_ratios["DYNAMIC_MOVEMENT_over_STATIC_OCCUPIED"] = ratios

    detector_eval = {}
    cusum_recovery = {}
    ordered_segs = [(c, cond_map[c]) for c in order if c in cond_map]
    for mode in FAST_DETECTOR_MODES:
        scaler, fitted = models[mode]
        detector_eval[mode] = {
            cname: evaluate_condition(samples, scaler, fitted, mode, window=window)
            for cname, samples in cond_map.items()
        }
        cusum_det = dict(fitted)["CUSUM"]
        cusum_recovery[mode] = analyze_cusum_recovery(ordered_segs, scaler, cusum_det, mode, window=window)

    static_baseline_fp = {}
    if extra_static_baselines:
        for bname, bsamples in extra_static_baselines.items():
            static_baseline_fp[bname] = {
                mode: evaluate_condition(bsamples, *models[mode], mode, window=window)
                for mode in FAST_DETECTOR_MODES
            }

    return {
        "calibration_source": "reference_STATIC_EMPTY_no_recalibration",
        "detector_feature_modes": list(FAST_DETECTOR_MODES),
        "excluded_from_fast_detector": ["zte_cellular_metrics", "iw_survey_dump"],
        "acquisition_order": list(order),
        "dataset_summaries": summaries,
        "per_chain_mimo_analysis": chain_analysis,
        "variance_ratios": variance_ratios,
        "detector_evaluation": detector_eval,
        "cusum_persistence_and_recovery": cusum_recovery,
        "independent_static_baseline_fpr": static_baseline_fp,
    }


def main():
    ap = argparse.ArgumentParser(description="Blind cross-run RF sensing validator.")
    ap.add_argument("--train-static", required=True, help="Reference STATIC_EMPTY JSON used ONLY for calibration (e.g. run1/static_empty.json)")
    ap.add_argument("--campaign-dir", required=True, help="Directory with static_empty.json, dynamic_movement.json, static_occupied.json")
    ap.add_argument("--order", choices=("ABC", "CBA"), default="ABC")
    ap.add_argument("--extra-static", nargs="*", default=[], help="Independent static baseline JSON files for blind FPR check")
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--out-plot", required=True)
    ap.add_argument("--window", type=int, default=10)
    ap.add_argument("--title", default="Blind Cross-Run Validation")
    args = ap.parse_args()

    train_samples = json.load(open(args.train_static))["samples"]
    cond_files = {
        "STATIC_EMPTY": os.path.join(args.campaign_dir, "static_empty.json"),
        "DYNAMIC_MOVEMENT": os.path.join(args.campaign_dir, "dynamic_movement.json"),
        "STATIC_OCCUPIED": os.path.join(args.campaign_dir, "static_occupied.json"),
    }
    cond_map = {k: json.load(open(p))["samples"] for k, p in cond_files.items() if os.path.exists(p)}
    order_seq = ("STATIC_EMPTY", "DYNAMIC_MOVEMENT", "STATIC_OCCUPIED") if args.order == "ABC" else ("STATIC_OCCUPIED", "DYNAMIC_MOVEMENT", "STATIC_EMPTY")

    extra = {}
    for p in args.extra_static:
        d = json.load(open(p))
        name = d.get("summary", {}).get("campaign") or os.path.basename(p)
        extra[name] = d["samples"]

    report = validate_campaign(train_samples, cond_map, order_seq, extra_static_baselines=extra, window=args.window)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as fp:
        json.dump(report, fp, indent=2)

    plot_three_conditions(train_samples, cond_map, args.out_plot, order=order_seq, window=args.window, title_prefix=args.title)
    print(f"Saved blind validation JSON -> {args.out_json}")
    print(f"Saved 3-condition comparative plot -> {args.out_plot}")


if __name__ == "__main__":
    main()
