#!/usr/bin/env python3
"""Development benchmark & diagnostic suite for DualTimescaleAdaptiveEngine.

Evaluates on existing datasets (explicitly marked as development benchmark,
NOT blind holdout proof) against the original reference detectors:
  1. Drift FPR reduction (especially baseline_val_60s) & motion sensitivity (run1/2/3)
  2. Post-event recovery time (run2 B->C, run3 B->A)
  3. Stability across temporally distant static sessions
  4. Individual MIMO chain contribution (w0_c0, w0_c1, w1_c0, w1_c1, wlan0, wlan1, fusion)
  5. Missing-sample robustness & UNCERTAIN state stress test
  6. Feature contribution ablation (raw_rssi_only vs differential_mad vs full)
"""

import copy
import json
import os
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from adaptive_engine import CHAIN_KEYS, DualTimescaleAdaptiveEngine
from evaluate import build_detectors, count_episodes
from features import BaselineScaler, extract_features

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVID = os.path.join(ROOT, "evidence")


def load_samples(rel_path):
    return json.load(open(os.path.join(ROOT, rel_path)))["samples"]


def concat_segments(named_segments):
    out = []
    bounds = []
    offset = 0.0
    for name, seg in named_segments:
        s_i = len(out)
        for i, s in enumerate(seg):
            sc = copy.deepcopy(s)
            sc["t_rel_s"] = round(offset + float(s.get("t_rel_s", i * 0.2)), 4)
            sc["label"] = name
            out.append(sc)
        e_i = len(out) - 1
        bounds.append((name, s_i, e_i))
        if len(seg) > 1:
            offset += float(seg[-1].get("t_rel_s", 0.0) - seg[0].get("t_rel_s", 0.0)) + 0.2
    return out, bounds


def _ep_count(alarms):
    return count_episodes(alarms)


def eval_original_detectors(train_samples, datasets, mode="wifi_only"):
    X_tr, _, _, _ = extract_features(train_samples, window=10, ablation=mode)
    scaler = BaselineScaler(min_std=0.25).fit(X_tr)
    Z_tr = scaler.transform(X_tr)
    fitted = []
    for dn, det in build_detectors():
        det.fit(Z_tr, active_mask=scaler.active_mask)
        fitted.append((dn, det))

    out = {}
    for dname, samples in datasets.items():
        X, _, _, _ = extract_features(samples, window=10, ablation=mode)
        Z = scaler.transform(X)
        out[dname] = {}
        for dn, det in fitted:
            preds, scores = det.predict(Z)
            thr = max(float(det.threshold), 1e-9)
            out[dname][dn] = {
                "alarm_rate": round(float(np.mean(preds)), 4),
                "episodes": _ep_count(preds),
                "norm_mean": round(float(np.mean(scores / thr)), 4),
                "norm_max": round(float(np.max(scores / thr)), 4),
            }
    return out, (scaler, dict(fitted))


def measure_adaptive_recovery(engine, ordered_segments):
    concat, bounds = concat_segments(ordered_segments)
    res = engine.run(concat, update_baseline=True)
    tl = res["timeline"]
    alarms = np.array([x["alarm"] for x in tl], dtype=int)
    norms = np.array([x["fast_norm"] for x in tl], dtype=float)
    ts = np.array([x["t_rel_s"] for x in tl], dtype=float)

    rec = None
    for i, (cname, s_i, e_i) in enumerate(bounds):
        if "DYNAMIC" in cname and i + 1 < len(bounds):
            next_name, ns_i, ne_i = bounds[i + 1]
            post_a = alarms[ns_i : ne_i + 1]
            post_t = ts[ns_i : ne_i + 1]
            if post_a[0] == 0:
                rec_s = 0.0
            else:
                zeros = np.where(post_a == 0)[0]
                rec_s = round(float(post_t[zeros[0]] - post_t[0]), 3) if len(zeros) > 0 else None
            rec = {
                "transition": f"{cname} -> {next_name}",
                "entry_fast_norm": round(float(norms[ns_i]), 4),
                "recovery_to_quiet_s": rec_s,
                "post_segment_alarm_rate": round(float(np.mean(post_a)), 4),
                "post_segment_tail_alarm_rate": round(float(np.mean(post_a[len(post_a)//2:])), 4),
            }
            break
    return {
        "order": " -> ".join(b[0] for b in bounds),
        "post_dynamic_recovery": rec,
        "segment_rates": {
            cname: {
                "alarm_rate": round(float(np.mean(alarms[s_i : e_i + 1])), 4),
                "uncertain_rate": round(float(np.mean([tl[k]["uncertain"] for k in range(s_i, e_i + 1)])), 4),
                "frozen_rate": round(float(np.mean([1 if tl[k]["baseline_frozen"] else 0 for k in range(s_i, e_i + 1)])), 4),
                "drift_mean": round(float(np.mean([tl[k]["drift_score"] for k in range(s_i, e_i + 1)])), 4),
            }
            for cname, s_i, e_i in bounds
        },
    }, tl


def missingness_stress_test(engine, static_samples, dynamic_samples):
    rng = np.random.default_rng(123)
    levels = [0.0, 0.20, 0.40, 0.60, 0.85]
    results = {}
    for p_drop in levels:
        def corrupt(src):
            arr = copy.deepcopy(src)
            for s in arr:
                for iface in ("wlan0", "wlan1"):
                    ch = list(s[iface].get("chains_dbm", []))
                    new_ch = []
                    for v in ch:
                        new_ch.append(None if rng.random() < p_drop else v)
                    s[iface]["chains_dbm"] = new_ch
            return arr

        rs = engine.run(corrupt(static_samples), update_baseline=True)["summary"]
        rd = engine.run(corrupt(dynamic_samples), update_baseline=True)["summary"]
        results[f"drop_{int(p_drop*100)}pct"] = {
            "static_alarm_rate": rs["alarm_rate"],
            "static_uncertain_rate": rs["uncertain_rate"],
            "dynamic_alarm_rate": rd["alarm_rate"],
            "dynamic_uncertain_rate": rd["uncertain_rate"],
        }
    return results


def main():
    datasets = {
        "baseline_train_60s": load_samples("evidence/baseline_train_60s.json"),
        "baseline_val_60s": load_samples("evidence/baseline_val_60s.json"),
        "run1_static": load_samples("evidence/campaigns/run1/static_empty.json"),
        "run1_dynamic": load_samples("evidence/campaigns/run1/dynamic_movement.json"),
        "run2_static": load_samples("evidence/campaigns/run2/static_empty.json"),
        "run2_dynamic": load_samples("evidence/campaigns/run2/dynamic_movement.json"),
        "run2_occupied": load_samples("evidence/campaigns/run2/static_occupied.json"),
        "run3_occupied": load_samples("evidence/campaigns/run3/static_occupied.json"),
        "run3_dynamic": load_samples("evidence/campaigns/run3/dynamic_movement.json"),
        "run3_static": load_samples("evidence/campaigns/run3/static_empty.json"),
    }
    train_ref = datasets["run1_static"]

    # 1. Benchmark original detectors (wifi_only & wlan1_only)
    orig_wifi, (orig_sc, orig_dets) = eval_original_detectors(train_ref, datasets, mode="wifi_only")
    orig_w1, _ = eval_original_detectors(train_ref, datasets, mode="wlan1_only")

    # 2. Feature contribution ablation on Adaptive Engine
    feature_ablation = {}
    fitted_engines = {}
    for fmode in ("raw_rssi_only", "differential_mad", "full"):
        eng = DualTimescaleAdaptiveEngine(feature_mode=fmode).fit(train_ref)
        fitted_engines[fmode] = eng
        feature_ablation[fmode] = {
            dname: {
                "alarm_rate": res["summary"]["alarm_rate"],
                "episodes": _ep_count([x["alarm"] for x in res["timeline"]]),
                "uncertain_rate": res["summary"]["uncertain_rate"],
                "drift_score_mean": res["summary"]["drift_score_mean"],
                "fast_norm_mean": res["summary"]["fast_norm_mean"],
                "fast_norm_max": res["summary"]["fast_norm_max"],
            }
            for dname, res in ((dn, eng.run(ds, update_baseline=(fmode != "raw_rssi_only"))) for dn, ds in datasets.items())
        }

    full_eng = fitted_engines["full"]

    # 3. Post-event recovery (run2 B->C and run3 B->A)
    rec_r2, tl_r2 = measure_adaptive_recovery(full_eng, [
        ("STATIC_EMPTY", datasets["run2_static"]),
        ("DYNAMIC_MOVEMENT", datasets["run2_dynamic"]),
        ("STATIC_OCCUPIED", datasets["run2_occupied"]),
    ])
    rec_r3, tl_r3 = measure_adaptive_recovery(full_eng, [
        ("STATIC_OCCUPIED", datasets["run3_occupied"]),
        ("DYNAMIC_MOVEMENT", datasets["run3_dynamic"]),
        ("STATIC_EMPTY", datasets["run3_static"]),
    ])

    # 4. Distant-session concatenated static stability (~5 min across all static sessions)
    distant_static, _ = concat_segments([
        ("base_tr", datasets["baseline_train_60s"]),
        ("base_va", datasets["baseline_val_60s"]),
        ("r1_stat", datasets["run1_static"]),
        ("r2_stat", datasets["run2_static"]),
        ("r3_stat", datasets["run3_static"]),
    ])
    distant_adaptive = full_eng.run(distant_static, update_baseline=True)["summary"]
    X_ds, _, _, _ = extract_features(distant_static, window=10, ablation="wifi_only")
    Z_ds = orig_sc.transform(X_ds)
    distant_orig_ewma = float(np.mean(orig_dets["EWMA"].predict(Z_ds)[0]))
    distant_orig_cusum = float(np.mean(orig_dets["CUSUM"].predict(Z_ds)[0]))

    # 5. Individual MIMO chain contribution ablation
    chain_subsets = {
        "w0_c0_only": ("w0_c0",),
        "w0_c1_only": ("w0_c1",),
        "w1_c0_only": ("w1_c0",),
        "w1_c1_only": ("w1_c1",),
        "wlan0_2chains": ("w0_c0", "w0_c1"),
        "wlan1_2chains": ("w1_c0", "w1_c1"),
        "fusion_4chains": CHAIN_KEYS,
    }
    chain_contrib = {}
    for cname, ch_tuple in chain_subsets.items():
        ceng = DualTimescaleAdaptiveEngine(feature_mode="full", allowed_chains=ch_tuple).fit(train_ref)
        chain_contrib[cname] = {
            dname: ceng.run(datasets[dname], update_baseline=True)["summary"]["alarm_rate"]
            for dname in ("baseline_val_60s", "run2_static", "run2_dynamic", "run2_occupied", "run3_occupied", "run3_dynamic", "run3_static")
        }

    # 6. Missing-sample stress test
    miss_stress = missingness_stress_test(full_eng, datasets["run2_static"], datasets["run2_dynamic"])

    report = {
        "status": "DEVELOPMENT_BENCHMARK_NON_BLIND_FOR_NEW_ENGINE",
        "reference_calibration": "run1_static",
        "benchmark_original_wifi_only": orig_wifi,
        "benchmark_original_wlan1_only": orig_w1,
        "adaptive_feature_ablation": feature_ablation,
        "adaptive_recovery": {"run2_ABC": rec_r2, "run3_CBA": rec_r3},
        "distant_static_5min_stability": {
            "adaptive_full": distant_adaptive,
            "original_ewma_alarm_rate": round(distant_orig_ewma, 4),
            "original_cusum_alarm_rate": round(distant_orig_cusum, 4),
        },
        "individual_mimo_chain_contribution": chain_contrib,
        "missingness_stress_test_run2": miss_stress,
    }
    out_json = os.path.join(EVID, "adaptive_dev_benchmark.json")
    with open(out_json, "w") as fp:
        json.dump(report, fp, indent=2)

    # 7. Generate comparative plots
    # Plot A: Drift separation on baseline_val_60s & Recovery on run2 (A->B->C)
    fig, axes = plt.subplots(2, 2, figsize=(15, 8.5))
    fig.suptitle("Dual-Timescale Adaptive Engine vs Original Reference (Development Benchmark)", fontsize=12, fontweight="bold")

    # Top-left: baseline_val_60s (drift session)
    ax = axes[0, 0]
    bval = datasets["baseline_val_60s"]
    res_bv = full_eng.run(bval, update_baseline=True)
    t_bv = [x["t_rel_s"] for x in res_bv["timeline"]]
    fn_bv = [x["fast_norm"] for x in res_bv["timeline"]]
    ds_bv = [x["drift_score"] for x in res_bv["timeline"]]
    X_bv, _, _, _ = extract_features(bval, window=10, ablation="wifi_only")
    _, s_ewma_bv = orig_dets["EWMA"].predict(orig_sc.transform(X_bv))
    ewma_bv_norm = s_ewma_bv / max(float(orig_dets["EWMA"].threshold), 1e-6)
    ax.plot(t_bv, ewma_bv_norm, label="Orig EWMA (wifi_only)", color="tab:red", alpha=0.8)
    ax.plot(t_bv, fn_bv, label="Adaptive Fast Score", color="tab:blue", lw=1.3)
    ax.plot(t_bv, ds_bv, label="Slow Drift Score", color="tab:green", ls="--", lw=1.2)
    ax.axhline(1.0, color="red", ls=":", label="Fast Thr (1.0)")
    ax.set_title("Drift Session (baseline_val_60s): Drift vs Fast Perturbation")
    ax.set_ylabel("Normalized Score")
    ax.set_xlabel("Time (s)")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)

    # Top-right: run2 (A -> B -> C) recovery & baseline freeze
    ax = axes[0, 1]
    t_r2 = [x["t_rel_s"] for x in tl_r2]
    fn_r2 = [x["fast_norm"] for x in tl_r2]
    ds_r2 = [x["drift_score"] for x in tl_r2]
    fr_r2 = [1.0 if x["baseline_frozen"] else 0.0 for x in tl_r2]
    ax.plot(t_r2, fn_r2, label="Adaptive Fast Score", color="tab:blue", lw=1.2)
    ax.plot(t_r2, ds_r2, label="Slow Drift Score", color="tab:green", ls="--", lw=1.1)
    ax.fill_between(t_r2, 0, fr_r2, color="orange", alpha=0.18, label="Baseline Frozen")
    ax.axvline(60.0, color="gray", ls="--", lw=0.9)
    ax.axvline(120.0, color="gray", ls="--", lw=0.9)
    ax.axhline(1.0, color="red", ls=":")
    ax.set_title("run2 (A: 0-60s | B: 60-120s | C: 120-180s) Freeze & Recovery")
    ax.set_ylabel("Normalized Score")
    ax.set_xlabel("Concatenated Time (s)")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)

    # Bottom-left: Feature Ablation FPR on drift & static vs Motion
    ax = axes[1, 0]
    cats = ["Orig EWMA", "Raw RSSI", "Diff+MAD", "Adaptive Full"]
    x = np.arange(len(cats))
    w = 0.25
    bv_fprs = [
        orig_wifi["baseline_val_60s"]["EWMA"]["alarm_rate"] * 100,
        feature_ablation["raw_rssi_only"]["baseline_val_60s"]["alarm_rate"] * 100,
        feature_ablation["differential_mad"]["baseline_val_60s"]["alarm_rate"] * 100,
        feature_ablation["full"]["baseline_val_60s"]["alarm_rate"] * 100,
    ]
    st_fprs = [
        0.5 * (orig_wifi["run2_static"]["EWMA"]["alarm_rate"] + orig_wifi["run3_static"]["EWMA"]["alarm_rate"]) * 100,
        0.5 * (feature_ablation["raw_rssi_only"]["run2_static"]["alarm_rate"] + feature_ablation["raw_rssi_only"]["run3_static"]["alarm_rate"]) * 100,
        0.5 * (feature_ablation["differential_mad"]["run2_static"]["alarm_rate"] + feature_ablation["differential_mad"]["run3_static"]["alarm_rate"]) * 100,
        0.5 * (feature_ablation["full"]["run2_static"]["alarm_rate"] + feature_ablation["full"]["run3_static"]["alarm_rate"]) * 100,
    ]
    dyn_rates = [
        0.5 * (orig_wifi["run2_dynamic"]["EWMA"]["alarm_rate"] + orig_wifi["run3_dynamic"]["EWMA"]["alarm_rate"]) * 100,
        0.5 * (feature_ablation["raw_rssi_only"]["run2_dynamic"]["alarm_rate"] + feature_ablation["raw_rssi_only"]["run3_dynamic"]["alarm_rate"]) * 100,
        0.5 * (feature_ablation["differential_mad"]["run2_dynamic"]["alarm_rate"] + feature_ablation["differential_mad"]["run3_dynamic"]["alarm_rate"]) * 100,
        0.5 * (feature_ablation["full"]["run2_dynamic"]["alarm_rate"] + feature_ablation["full"]["run3_dynamic"]["alarm_rate"]) * 100,
    ]
    ax.bar(x - w, bv_fprs, width=w, label="Drift Session FPR (base_val)", color="tab:purple")
    ax.bar(x, st_fprs, width=w, label="Static Empty FPR (r2/r3)", color="tab:blue")
    ax.bar(x + w, dyn_rates, width=w, label="Dynamic Motion Rate (r2/r3)", color="tab:red")
    ax.set_xticks(x)
    ax.set_xticklabels(cats)
    ax.set_ylabel("Alarm Rate (%)")
    ax.set_title("Feature & Drift-Adaptation Ablation")
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend(fontsize=8)

    # Bottom-right: Missingness stress test
    ax = axes[1, 1]
    drops = [0, 20, 40, 60, 85]
    ax.plot(drops, [miss_stress[f"drop_{d}pct"]["dynamic_alarm_rate"] * 100 for d in drops], "o-", label="Dynamic Alarm Rate (%)", color="tab:red")
    ax.plot(drops, [miss_stress[f"drop_{d}pct"]["static_alarm_rate"] * 100 for d in drops], "s-", label="Static FPR (%)", color="tab:blue")
    ax.plot(drops, [miss_stress[f"drop_{d}pct"]["static_uncertain_rate"] * 100 for d in drops], "^--", label="UNCERTAIN State Rate (%)", color="tab:orange")
    ax.set_title("Missing-Sample Robustness & UNCERTAIN Trigger (run2)")
    ax.set_xlabel("Injected Per-Chain Dropout (%)")
    ax.set_ylabel("Rate (%)")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)

    plt.tight_layout()
    out_png = os.path.join(EVID, "adaptive_benchmark_comparison.png")
    fig.savefig(out_png, dpi=140)
    plt.close(fig)
    print(f"Saved {out_json} and {out_png}")

    # Concise console summary
    print("\n=== BENCHMARK HIGHLIGHTS ===")
    print("baseline_val_60s FPR -> Orig EWMA:", orig_wifi["baseline_val_60s"]["EWMA"]["alarm_rate"],
          "| Orig CUSUM:", orig_wifi["baseline_val_60s"]["CUSUM"]["alarm_rate"],
          "| Adaptive raw:", feature_ablation["raw_rssi_only"]["baseline_val_60s"]["alarm_rate"],
          "| Adaptive diff+MAD:", feature_ablation["differential_mad"]["baseline_val_60s"]["alarm_rate"],
          "| Adaptive full:", feature_ablation["full"]["baseline_val_60s"]["alarm_rate"])
    for k in ("run2_static", "run2_occupied", "run2_dynamic", "run3_occupied", "run3_dynamic", "run3_static"):
        print(f"  {k:15s} -> Adaptive full: {feature_ablation['full'][k]['alarm_rate']:.4f} (ep={feature_ablation['full'][k]['episodes']}) | Orig EWMA: {orig_wifi[k]['EWMA']['alarm_rate']:.4f}")
    print("Recovery run2 B->C:", rec_r2["post_dynamic_recovery"])
    print("Recovery run3 B->A:", rec_r3["post_dynamic_recovery"])
    print("5-min distant static:", report["distant_static_5min_stability"])


if __name__ == "__main__":
    main()
