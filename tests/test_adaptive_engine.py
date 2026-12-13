"""Automated tests for DualTimescaleAdaptiveEngine and holdout evaluation."""

import copy
import json
import os
import sys
import numpy as np

POC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "poc"))
sys.path.insert(0, POC_DIR)

from adaptive_engine import DualTimescaleAdaptiveEngine
from run_holdout import evaluate_holdout_dir


def _synth(n=150, seed=0, drift_db=0.0, motion_slice=None, traffic_burst_slice=None):
    rng = np.random.default_rng(seed)
    samples = []
    for i in range(n):
        in_motion = motion_slice is not None and (motion_slice[0] <= i < motion_slice[1])
        in_traffic = traffic_burst_slice is not None and (traffic_burst_slice[0] <= i < traffic_burst_slice[1])

        w0_c0 = int(round(-44 + drift_db + rng.normal(0, 0.5)))
        w0_c1 = int(round(-45 + drift_db + rng.normal(0, 0.4)))
        w1_c0 = int(round(-55 + drift_db * 0.5 + rng.normal(0, 0.5)))
        w1_c1 = int(round(-57 + drift_db * 0.5 + rng.normal(0, 0.5)))
        w1_ack = int(round(-54 + drift_db * 0.5 + rng.normal(0, 1.0)))
        w0_mcs = 9
        w1_mcs = 8
        air_tx = i * 1500
        air_rx = i * 2500

        if in_motion:
            w0_c0 += int(round(rng.normal(0, 4.5)))
            w0_c1 += int(round(rng.normal(0, 4.5)))
            w1_c0 += int(round(rng.normal(0, 4.0)))
            w1_c1 += int(round(rng.normal(0, 4.5)))
            w1_ack += int(round(rng.normal(0, 4.0)))
            w0_mcs = 6
            w1_mcs = 6
        if in_traffic:
            air_tx += (i - traffic_burst_slice[0]) * 60000
            air_rx += (i - traffic_burst_slice[0]) * 80000

        samples.append({
            "idx": i,
            "t_rel_s": round(i * 0.2, 4),
            "wlan0": {
                "chains_dbm": [w0_c0, w0_c1],
                "rx_mcs": w0_mcs, "rx_nss": 1,
                "tx_retries": i // 5, "beacon_rx": i * 2,
            },
            "wlan1": {
                "chains_dbm": [w1_c0, w1_c1],
                "last_ack_signal_dbm": w1_ack,
                "rx_mcs": w1_mcs,
                "tx_duration_us": air_tx, "rx_duration_us": air_rx,
            },
        })
    return samples


def test_slow_drift_tracked_without_fast_false_alarms():
    tr = _synth(n=200, seed=1, drift_db=0.0)
    eng = DualTimescaleAdaptiveEngine(feature_mode="full").fit(tr)

    # Gradual/shifted -5 dB static drift session
    drifted = _synth(n=200, seed=2, drift_db=-5.0)
    res_raw = DualTimescaleAdaptiveEngine(feature_mode="raw_rssi_only").fit(tr).run(drifted, update_baseline=False)
    res_full = eng.run(drifted, update_baseline=True)

    assert res_raw["summary"]["alarm_rate"] > 0.50
    assert res_full["summary"]["alarm_rate"] <= 0.05
    assert res_full["summary"]["drift_score_max"] > 1.5


def test_baseline_frozen_during_motion_and_fast_recovery():
    tr = _synth(n=200, seed=3)
    eng = DualTimescaleAdaptiveEngine(feature_mode="full").fit(tr)
    stream = _synth(n=220, seed=4, motion_slice=(60, 130))
    res = eng.run(stream, update_baseline=True)
    tl = res["timeline"]

    event_rows = tl[65:125]
    assert np.mean([r["alarm"] for r in event_rows]) >= 0.70
    assert np.mean([1 if r["baseline_frozen"] else 0 for r in event_rows]) >= 0.70

    # Tail after motion ends should recover cleanly
    tail_rows = tl[155:]
    assert np.mean([r["alarm"] for r in tail_rows]) <= 0.05
    assert np.mean([1 if r["baseline_frozen"] else 0 for r in tail_rows]) <= 0.05


def test_missing_samples_no_artifacts_and_uncertain_state():
    tr = _synth(n=150, seed=5)
    eng = DualTimescaleAdaptiveEngine(feature_mode="full").fit(tr)

    # Drop w0_c1 completely (like 1-SS) -> must remain QUIET with 0 artifacts
    s_1ss = _synth(n=120, seed=6)
    for s in s_1ss:
        s["wlan0"]["chains_dbm"] = [s["wlan0"]["chains_dbm"][0]]
    res_1ss = eng.run(s_1ss, update_baseline=True)
    assert res_1ss["summary"]["uncertain_rate"] == 0.0
    assert res_1ss["summary"]["alarm_rate"] <= 0.05

    # Drop 3 of 4 chains -> must trigger UNCERTAIN state
    s_bad = _synth(n=80, seed=7)
    for s in s_bad[30:]:
        s["wlan0"]["chains_dbm"] = []
        s["wlan1"]["chains_dbm"] = [s["wlan1"]["chains_dbm"][0]]
    res_bad = eng.run(s_bad, update_baseline=True)
    assert np.mean([r["uncertain"] for r in res_bad["timeline"][55:]]) >= 0.80


def test_single_sample_outlier_does_not_corrupt_baseline():
    tr = _synth(n=150, seed=8)
    eng = DualTimescaleAdaptiveEngine(feature_mode="full").fit(tr)
    stream = _synth(n=120, seed=9)
    stream[50]["wlan1"]["chains_dbm"][1] = -95  # extreme single-sample outlier
    res = eng.run(stream, update_baseline=True)
    # Post-outlier samples should remain calm
    assert np.mean([r["alarm"] for r in res["timeline"][65:]]) <= 0.02


def test_holdout_evaluator_separately(tmp_path):
    tr_path = tmp_path / "train.json"
    json.dump({"samples": _synth(n=120, seed=10)}, open(tr_path, "w"))

    hdir = tmp_path / "holdout_test"
    hdir.mkdir()
    json.dump({"samples": _synth(n=100, seed=11)}, open(hdir / "static_empty.json", "w"))
    json.dump({"samples": _synth(n=100, seed=12, motion_slice=(10, 90))}, open(hdir / "dynamic_movement.json", "w"))
    json.dump({"samples": _synth(n=100, seed=13)}, open(hdir / "static_occupied.json", "w"))

    out, out_path = evaluate_holdout_dir(str(hdir), train_ref=str(tr_path), order="ABC")
    assert os.path.exists(out_path)
    assert out["evaluation_type"] == "INDEPENDENT_BLIND_HOLDOUT"
    assert out["adaptive_engine_full"]["DYNAMIC_MOVEMENT"]["alarm_rate"] > out["adaptive_engine_full"]["STATIC_EMPTY"]["alarm_rate"]
