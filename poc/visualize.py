#!/usr/bin/env python3
"""Synchronized multi-panel temporal visualizer for RF sensing campaigns."""

import argparse
import json
import os
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from features import BaselineScaler, extract_features
from evaluate import build_detectors, find_event_intervals


def plot_campaign(train_samples, target_samples, out_png, title="RF Sensing Synchronized Timeline", window=10, ablation="wifi_plus_webcube"):
    X_tr, _, _, _ = extract_features(train_samples, window=window, ablation=ablation)
    X_tg, fnames, t_tg, lbl_tg = extract_features(target_samples, window=window, ablation=ablation)

    scaler = BaselineScaler(min_std=0.25).fit(X_tr)
    Z_tr = scaler.transform(X_tr)
    Z_tg = scaler.transform(X_tg)

    det_scores = {}
    for name, det in build_detectors():
        if name in ("EWMA", "CUSUM", "PCA", "IsolationForest"):
            det.fit(Z_tr, active_mask=scaler.active_mask)
            _, s = det.predict(Z_tg)
            det_scores[name] = s / max(det.threshold, 1e-6)

    def col(name):
        return X_tg[:, fnames.index(name)] if name in fnames else np.full(len(t_tg), np.nan)

    intervals = find_event_intervals(lbl_tg, t_tg)

    fig, axes = plt.subplots(4, 1, figsize=(13, 10), sharex=True)
    fig.suptitle(title, fontsize=13, fontweight="bold")

    # Panel 1: Per-chain Wi-Fi RSSI & ACK signal
    ax = axes[0]
    ax.plot(t_tg, col("w0_c0"), label="wlan0 chain0 (8260)", linewidth=1.2)
    ax.plot(t_tg, col("w0_c1"), label="wlan0 chain1 (8260)", linewidth=1.2, alpha=0.85)
    ax.plot(t_tg, col("w1_c0"), label="wlan1 chain0 (MT7925U)", linewidth=1.2)
    ax.plot(t_tg, col("w1_c1"), label="wlan1 chain1 (MT7925U)", linewidth=1.2, alpha=0.85)
    ax.plot(t_tg, col("w1_ack_sig"), label="wlan1 ACK signal", linestyle="--", linewidth=1.0)
    ax.set_ylabel("RSSI (dBm)")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper right", ncol=3, fontsize=8)

    # Panel 2: Chain imbalance & rolling variance
    ax = axes[1]
    ax.plot(t_tg, col("w0_c_diff"), label="wlan0 (c0 - c1) dB", linewidth=1.2)
    ax.plot(t_tg, col("w1_c_diff"), label="wlan1 (c0 - c1) dB", linewidth=1.2)
    ax2 = ax.twinx()
    ax2.plot(t_tg, col("w0_sig_var"), label="wlan0 sig var", linestyle=":", color="tab:green")
    ax2.plot(t_tg, col("w1_sig_var"), label="wlan1 sig var", linestyle=":", color="tab:red")
    ax.set_ylabel("Chain Diff (dB)")
    ax2.set_ylabel("Rolling Var")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left", fontsize=8)
    ax2.legend(loc="upper right", fontsize=8)

    # Panel 3: ZTE MF17A cellular + hardware temps
    ax = axes[2]
    ax.plot(t_tg, col("zte_rssi"), label="MF17A RSSI (dBm)", linewidth=1.2)
    ax.plot(t_tg, col("zte_rscp"), label="MF17A RSCP (dBm)", linewidth=1.2)
    axt = ax.twinx()
    axt.plot(t_tg, col("temp_iwlwifi"), label="iwlwifi temp (C)", linestyle="--", color="tab:purple", alpha=0.8)
    axt.plot(t_tg, col("temp_mt7925"), label="mt7925 temp (C)", linestyle="-.", color="tab:brown", alpha=0.8)
    ax.set_ylabel("Cellular (dBm)")
    axt.set_ylabel("Temp (C)")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left", fontsize=8)
    axt.legend(loc="upper right", fontsize=8)

    # Panel 4: Normalized detector scores
    ax = axes[3]
    for name, norm_s in det_scores.items():
        ax.plot(t_tg, norm_s, label=f"{name} (score/thr)", linewidth=1.2)
    ax.axhline(1.0, color="red", linestyle="--", linewidth=1.2, label="Alarm Threshold (1.0)")
    ax.set_ylabel("Norm Score")
    ax.set_xlabel("Elapsed Time (s)")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper right", ncol=3, fontsize=8)

    # Shade labeled events across all panels
    for _, _, lbl, t_s, t_e in intervals:
        for a in axes:
            a.axvspan(t_s, t_e, color="orange", alpha=0.18)
        axes[0].text((t_s + t_e) / 2.0, axes[0].get_ylim()[1] - 1.5, lbl, ha="center", va="top", fontsize=8, color="darkorange")

    plt.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train-baseline", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--title", default="RF Sensing Synchronized Timeline")
    ap.add_argument("--ablation", default="wifi_plus_webcube")
    args = ap.parse_args()

    tr = json.load(open(args.train_baseline))["samples"]
    tg = json.load(open(args.target))["samples"]
    plot_campaign(tr, tg, args.output, title=args.title, ablation=args.ablation)
    print(f"Saved plot to {args.output}")


if __name__ == "__main__":
    main()
