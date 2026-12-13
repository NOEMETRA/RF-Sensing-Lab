#!/usr/bin/env python3
"""Comparative analyzer and identical-scale plotter for A (STATIC_EMPTY) vs B (DYNAMIC_MOVEMENT).

Calibrates all scalers and detector thresholds strictly on STATIC_EMPTY.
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
from scipy import stats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from features import ABLATION_MODES, BaselineScaler, extract_features
from evaluate import build_detectors, count_episodes


def _series_stats(vals):
    clean = [float(v) for v in vals if v is not None and not (isinstance(v, float) and math.isnan(v))]
    if not clean:
        return {"n": 0, "mean": None, "var": None, "std": None, "min": None, "max": None}
    arr = np.array(clean, dtype=float)
    return {
        "n": int(len(arr)),
        "mean": round(float(np.mean(arr)), 4),
        "var": round(float(np.var(arr)), 4),
        "std": round(float(np.std(arr)), 4),
        "min": round(float(np.min(arr)), 4),
        "max": round(float(np.max(arr)), 4),
    }


def _pearson(xs, ys):
    pairs = [(float(x), float(y)) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(pairs) < 3:
        return None
    a = np.array([p[0] for p in pairs])
    b = np.array([p[1] for p in pairs])
    if np.var(a) < 1e-12 or np.var(b) < 1e-12:
        return None
    return round(float(np.corrcoef(a, b)[0, 1]), 4)


def _counter_summary(samples, group, key, scale=1.0):
    vals = [s.get(group, {}).get(key) for s in samples]
    clean = [float(v) for v in vals if v is not None]
    dur = float(samples[-1].get("t_rel_s", 0.0) - samples[0].get("t_rel_s", 0.0)) if len(samples) > 1 else 0.0
    if len(clean) < 2 or dur <= 0:
        return {"delta": None, "rate_per_s": None}
    delta = (clean[-1] - clean[0]) * scale
    return {"delta": round(delta, 6), "rate_per_s": round(delta / dur, 6)}


def _abs_dt_stats(vals, samples):
    dts = []
    for i in range(1, len(samples)):
        a, b = vals[i - 1], vals[i]
        dt = float(samples[i].get("t_rel_s", 0.0)) - float(samples[i - 1].get("t_rel_s", 0.0))
        if a is not None and b is not None and dt > 0:
            dts.append(abs(float(b) - float(a)) / dt)
    return _series_stats(dts)


def summarize_dataset(samples):
    w0_sig = [s["wlan0"].get("signal_dbm") for s in samples]
    w0_c0 = [s["wlan0"]["chains_dbm"][0] if len(s["wlan0"].get("chains_dbm", [])) > 0 else None for s in samples]
    w0_c1 = [s["wlan0"]["chains_dbm"][1] if len(s["wlan0"].get("chains_dbm", [])) > 1 else None for s in samples]
    w0_diff = [(a - b) if (a is not None and b is not None) else None for a, b in zip(w0_c0, w0_c1)]

    w1_sig = [s["wlan1"].get("signal_dbm") for s in samples]
    w1_c0 = [s["wlan1"]["chains_dbm"][0] if len(s["wlan1"].get("chains_dbm", [])) > 0 else None for s in samples]
    w1_c1 = [s["wlan1"]["chains_dbm"][1] if len(s["wlan1"].get("chains_dbm", [])) > 1 else None for s in samples]
    w1_diff = [(a - b) if (a is not None and b is not None) else None for a, b in zip(w1_c0, w1_c1)]
    w1_ack = [s["wlan1"].get("last_ack_signal_dbm") for s in samples]

    return {
        "samples": len(samples),
        "duration_s": round(float(samples[-1]["t_rel_s"] - samples[0]["t_rel_s"]), 3) if len(samples) > 1 else 0.0,
        "wlan0_signal_dbm": _series_stats(w0_sig),
        "wlan0_chain0_dbm": _series_stats(w0_c0),
        "wlan0_chain1_dbm": _series_stats(w0_c1),
        "wlan0_chain_diff_db": _series_stats(w0_diff),
        "wlan0_sig_abs_dt_db_s": _abs_dt_stats(w0_sig, samples),
        "wlan0_c0_c1_corr": _pearson(w0_c0, w0_c1),
        "wlan0_tx_mcs": _series_stats([s["wlan0"].get("tx_mcs") for s in samples]),
        "wlan0_rx_mcs": _series_stats([s["wlan0"].get("rx_mcs") for s in samples]),
        "wlan0_tx_nss": _series_stats([s["wlan0"].get("tx_nss") for s in samples]),
        "wlan0_rx_nss": _series_stats([s["wlan0"].get("rx_nss") for s in samples]),
        "wlan0_tx_retries": _counter_summary(samples, "wlan0", "tx_retries"),
        "wlan0_beacon_rx": _counter_summary(samples, "wlan0", "beacon_rx"),
        "wlan1_signal_dbm": _series_stats(w1_sig),
        "wlan1_chain0_dbm": _series_stats(w1_c0),
        "wlan1_chain1_dbm": _series_stats(w1_c1),
        "wlan1_chain_diff_db": _series_stats(w1_diff),
        "wlan1_sig_abs_dt_db_s": _abs_dt_stats(w1_sig, samples),
        "wlan1_c0_c1_corr": _pearson(w1_c0, w1_c1),
        "wlan1_ack_signal_dbm": _series_stats(w1_ack),
        "wlan1_ack_abs_dt_db_s": _abs_dt_stats(w1_ack, samples),
        "wlan1_tx_mcs": _series_stats([s["wlan1"].get("tx_mcs") for s in samples]),
        "wlan1_rx_mcs": _series_stats([s["wlan1"].get("rx_mcs") for s in samples]),
        "wlan1_tx_nss": _series_stats([s["wlan1"].get("tx_nss") for s in samples]),
        "wlan1_rx_nss": _series_stats([s["wlan1"].get("rx_nss") for s in samples]),
        "wlan1_tx_retries": _counter_summary(samples, "wlan1", "tx_retries"),
        "wlan1_tx_airtime_s": _counter_summary(samples, "wlan1", "tx_duration_us", scale=1e-6),
        "wlan1_rx_airtime_s": _counter_summary(samples, "wlan1", "rx_duration_us", scale=1e-6),
        "zte_rssi_dbm": _series_stats([s.get("zte", {}).get("rssi_dbm") for s in samples]),
        "zte_rscp_dbm": _series_stats([s.get("zte", {}).get("rscp_dbm") for s in samples]),
        "zte_ecio_db": _series_stats([s.get("zte", {}).get("ecio_db") for s in samples]),
        "temp_iwlwifi_c": _series_stats([s.get("temps_c", {}).get("iwlwifi_1") for s in samples]),
        "temp_mt7925_c": _series_stats([s.get("temps_c", {}).get("mt7925_phy1") for s in samples]),
    }


def rank_distinguishing_features(static_samples, dynamic_samples, window=10):
    X_s, names, _, _ = extract_features(static_samples, window=window, ablation="wifi_plus_webcube")
    X_d, _, _, _ = extract_features(dynamic_samples, window=window, ablation="wifi_plus_webcube")

    ranked = []
    for j, name in enumerate(names):
        a = X_s[:, j][~np.isnan(X_s[:, j])]
        b = X_d[:, j][~np.isnan(X_d[:, j])]
        if len(a) < 3 or len(b) < 3:
            continue
        va = float(np.var(a))
        vb = float(np.var(b))
        if va < 1e-12 and vb < 1e-12 and abs(float(np.mean(a)) - float(np.mean(b))) < 1e-12:
            continue
        ma, mb = float(np.mean(a)), float(np.mean(b))
        sa, sb = float(np.std(a)), float(np.std(b))
        pooled = math.sqrt(0.5 * (sa ** 2 + sb ** 2))
        cohens_d = abs(mb - ma) / pooled if pooled > 1e-9 else (10.0 if abs(mb - ma) > 0 else 0.0)
        var_ratio = max(vb, 1e-9) / max(va, 1e-9)
        ks_stat, ks_p = stats.ks_2samp(a, b)
        # Composite separability score: KS + bounded Cohen's d + log variance ratio
        sep_score = float(ks_stat) + min(cohens_d, 5.0) * 0.25 + min(abs(math.log10(max(var_ratio, 1e-6))), 3.0) * 0.25
        ranked.append({
            "feature": name,
            "static_mean": round(ma, 4),
            "static_std": round(sa, 4),
            "dynamic_mean": round(mb, 4),
            "dynamic_std": round(sb, 4),
            "cohens_d": round(cohens_d, 4),
            "var_ratio_dyn_over_stat": round(var_ratio, 4),
            "ks_stat": round(float(ks_stat), 4),
            "ks_pvalue": round(float(ks_p), 6),
            "separability_score": round(sep_score, 4),
        })
    ranked.sort(key=lambda r: r["separability_score"], reverse=True)
    return ranked


def evaluate_detectors_ab(static_samples, dynamic_samples, window=10):
    """Fit ONLY on static_samples; evaluate on both static_samples and dynamic_samples."""
    results = {}
    for mode in ABLATION_MODES:
        X_s, fnames, t_s, _ = extract_features(static_samples, window=window, ablation=mode)
        X_d, _, t_d, _ = extract_features(dynamic_samples, window=window, ablation=mode)
        scaler = BaselineScaler(min_std=0.25).fit(X_s)
        Z_s = scaler.transform(X_s)
        Z_d = scaler.transform(X_d)

        det_out = {}
        for det_name, det in build_detectors():
            det.fit(Z_s, active_mask=scaler.active_mask)
            p_s, s_s = det.predict(Z_s)
            p_d, s_d = det.predict(Z_d)
            hits_d = np.where(p_d == 1)[0]
            first_hit_s = round(float(t_d[hits_d[0]]), 3) if len(hits_d) > 0 else None
            thr = max(float(det.threshold), 1e-9)
            det_out[det_name] = {
                "threshold": round(float(det.threshold), 4),
                "static_alarm_rate": round(float(np.mean(p_s)), 4),
                "static_alarm_episodes": count_episodes(p_s),
                "static_norm_mean": round(float(np.mean(s_s / thr)), 4),
                "static_norm_p95": round(float(np.quantile(s_s / thr, 0.95)), 4),
                "dynamic_alarm_rate": round(float(np.mean(p_d)), 4),
                "dynamic_alarm_episodes": count_episodes(p_d),
                "dynamic_first_trigger_s": first_hit_s,
                "dynamic_norm_mean": round(float(np.mean(s_d / thr)), 4),
                "dynamic_norm_p95": round(float(np.quantile(s_d / thr, 0.95)), 4),
                "dynamic_norm_max": round(float(np.max(s_d / thr)), 4),
            }
        results[mode] = {
            "feature_count": len(fnames),
            "active_feature_count": int(np.sum(scaler.active_mask)),
            "detectors": det_out,
        }
    return results


def plot_comparative(static_samples, dynamic_samples, out_png, window=10, title_prefix="A/B Validation"):
    """Plot Experiment A vs Experiment B side by side with identical Y-axis scales."""
    X_s, fnames, t_s, _ = extract_features(static_samples, window=window, ablation="wifi_plus_webcube")
    X_d, _, t_d, _ = extract_features(dynamic_samples, window=window, ablation="wifi_plus_webcube")

    def get_cols(X, names):
        return {n: X[:, i] for i, n in enumerate(names)}

    cs = get_cols(X_s, fnames)
    cd = get_cols(X_d, fnames)

    # Fit detectors strictly on STATIC_EMPTY (wlan1_only as primary low-noise link)
    Xw_s, _, _, _ = extract_features(static_samples, window=window, ablation="wlan1_only")
    Xw_d, _, _, _ = extract_features(dynamic_samples, window=window, ablation="wlan1_only")
    sc_w = BaselineScaler(min_std=0.25).fit(Xw_s)
    Zw_s = sc_w.transform(Xw_s)
    Zw_d = sc_w.transform(Xw_d)

    det_s, det_d = {}, {}
    for det_name, det in build_detectors():
        if det_name in ("EWMA", "CUSUM", "PCA", "IsolationForest"):
            det.fit(Zw_s, active_mask=sc_w.active_mask)
            _, ss = det.predict(Zw_s)
            _, sd = det.predict(Zw_d)
            thr = max(float(det.threshold), 1e-6)
            det_s[det_name] = ss / thr
            det_d[det_name] = sd / thr

    fig, axes = plt.subplots(5, 2, figsize=(15, 13), sharex="col", sharey="row")
    fig.suptitle(f"{title_prefix}: STATIC_EMPTY (A) vs DYNAMIC_MOVEMENT (B) — Identical Scales", fontsize=13, fontweight="bold")

    datasets = [
        ("Exp A: STATIC_EMPTY", t_s, cs, det_s),
        ("Exp B: DYNAMIC_MOVEMENT", t_d, cd, det_d),
    ]

    for col_idx, (col_title, t_arr, cols, dscores) in enumerate(datasets):
        # Row 0: wlan1 per-chain RSSI & ACK
        ax = axes[0, col_idx]
        ax.set_title(col_title, fontsize=11, fontweight="bold")
        ax.plot(t_arr, cols["w1_c0"], label="w1 chain0", lw=1.1)
        ax.plot(t_arr, cols["w1_c1"], label="w1 chain1", lw=1.1)
        ax.plot(t_arr, cols["w1_ack_sig"], label="w1 ACK", ls="--", lw=0.9, alpha=0.8)
        if col_idx == 0:
            ax.set_ylabel("wlan1 RSSI (dBm)")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=3, fontsize=7)

        # Row 1: wlan0 per-chain RSSI
        ax = axes[1, col_idx]
        ax.plot(t_arr, cols["w0_c0"], label="w0 chain0", lw=1.1)
        ax.plot(t_arr, cols["w0_c1"], label="w0 chain1", lw=1.1)
        if col_idx == 0:
            ax.set_ylabel("wlan0 RSSI (dBm)")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=2, fontsize=7)

        # Row 2: Chain diffs & rolling variances
        ax = axes[2, col_idx]
        ax.plot(t_arr, cols["w1_c_diff"], label="w1 (c0-c1)", lw=1.1)
        ax.plot(t_arr, cols["w0_c_diff"], label="w0 (c0-c1)", lw=1.0, alpha=0.8)
        ax.plot(t_arr, cols["w1_sig_var"], label="w1 sig var", ls=":", lw=1.2)
        if col_idx == 0:
            ax.set_ylabel("Diff (dB) / Var")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=3, fontsize=7)

        # Row 3: ZTE MF17A cellular
        ax = axes[3, col_idx]
        ax.plot(t_arr, cols["zte_rssi"], label="MF17A RSSI", lw=1.2)
        ax.plot(t_arr, cols["zte_rscp"], label="MF17A RSCP", lw=1.2)
        if col_idx == 0:
            ax.set_ylabel("MF17A (dBm)")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=2, fontsize=7)

        # Row 4: Detector normalized scores (wlan1_only, calibrated on A)
        ax = axes[4, col_idx]
        for dname, vals in dscores.items():
            ax.plot(t_arr, np.maximum(vals, 1e-2), label=dname, lw=1.1)
        ax.axhline(1.0, color="red", ls="--", lw=1.1, label="Thr (1.0)")
        ax.set_yscale("log")
        if col_idx == 0:
            ax.set_ylabel("Det Score / Thr (log)")
        ax.set_xlabel("Elapsed Time (s)")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", ncol=3, fontsize=7)

    # Enforce identical x-limits across both columns
    max_t = max(float(t_s[-1]) if len(t_s) else 60.0, float(t_d[-1]) if len(t_d) else 60.0)
    for r in range(5):
        axes[r, 0].set_xlim(0.0, max_t)
        axes[r, 1].set_xlim(0.0, max_t)

    plt.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def compare_datasets(static_samples, dynamic_samples, window=10):
    return {
        "static_summary": summarize_dataset(static_samples),
        "dynamic_summary": summarize_dataset(dynamic_samples),
        "top_distinguishing_features": rank_distinguishing_features(static_samples, dynamic_samples, window=window)[:20],
        "detector_evaluation": evaluate_detectors_ab(static_samples, dynamic_samples, window=window),
    }


def main():
    ap = argparse.ArgumentParser(description="Compare STATIC_EMPTY vs DYNAMIC_MOVEMENT datasets.")
    ap.add_argument("--static", required=True)
    ap.add_argument("--dynamic", required=True)
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--out-plot", required=True)
    ap.add_argument("--window", type=int, default=10)
    ap.add_argument("--title", default="A/B Validation")
    args = ap.parse_args()

    s_samples = json.load(open(args.static))["samples"]
    d_samples = json.load(open(args.dynamic))["samples"]

    report = compare_datasets(s_samples, d_samples, window=args.window)
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as fp:
        json.dump(report, fp, indent=2)

    plot_comparative(s_samples, d_samples, args.out_plot, window=args.window, title_prefix=args.title)
    print(json.dumps({
        "top_5_features": report["top_distinguishing_features"][:5],
        "wlan1_only_detectors": report["detector_evaluation"]["wlan1_only"]["detectors"],
        "plot": args.out_plot,
        "json": args.out_json,
    }, indent=2))


if __name__ == "__main__":
    main()
