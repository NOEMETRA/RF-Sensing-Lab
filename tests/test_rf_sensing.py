"""Automated unit and synthetic-fixture tests for the RF sensing pipeline."""

import os
import sys
import numpy as np
import pytest

POC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "poc"))
sys.path.insert(0, POC_DIR)

from features import ABLATION_MODES, BaselineScaler, extract_features
from detectors import (
    AdaptiveZDetector,
    CUSUMDetector,
    EWMADetector,
    IsolationForestDetector,
    PCADetector,
)
from evaluate import find_event_intervals, run_evaluation, score_predictions
from compare_ab import compare_datasets, plot_comparative
from validate_blind import (
    FAST_DETECTOR_MODES,
    analyze_all_chains,
    plot_three_conditions,
    validate_campaign,
)


def _make_synthetic_stream(n=150, seed=0, perturb_slice=None, perturb_wifi=True, perturb_zte=False):
    """Build synthetic telemetry fixture solely for unit testing (not real RF data)."""
    rng = np.random.default_rng(seed)
    samples = []
    for i in range(n):
        t_rel = round(i * 0.2, 4)
        in_event = perturb_slice is not None and (perturb_slice[0] <= i < perturb_slice[1])
        lbl = "synthetic_walk" if in_event else "static_baseline"

        w0_c0 = int(round(-44 + rng.normal(0, 0.8)))
        w0_c1 = int(round(-45 + rng.normal(0, 0.8)))
        w1_c0 = int(round(-55 + rng.normal(0, 0.8)))
        w1_c1 = int(round(-57 + rng.normal(0, 1.0)))
        w1_ack = int(round(-53 + rng.normal(0, 1.5)))
        z_rssi = -79
        z_rscp = -76
        z_ecio = 3.0

        if in_event and perturb_wifi:
            fade = -8 if (i % 2 == 0) else -3
            w1_c0 += fade
            w1_c1 += (fade - 4)
            w1_ack += -7
            w0_c0 += -5
        if in_event and perturb_zte:
            z_rssi = -88
            z_rscp = -85

        samples.append({
            "idx": i,
            "t_rel_s": t_rel,
            "label": lbl,
            "wlan0": {
                "signal_dbm": max(w0_c0, w0_c1),
                "chains_dbm": [w0_c0, w0_c1],
                "tx_mcs": 8, "rx_mcs": 9, "tx_nss": 2, "rx_nss": 1,
                "tx_retries": i // 5,
                "beacon_rx": i * 2,
            },
            "wlan1": {
                "signal_dbm": max(w1_c0, w1_c1),
                "chains_dbm": [w1_c0, w1_c1],
                "last_ack_signal_dbm": w1_ack,
                "tx_mcs": 5, "rx_mcs": 7, "tx_nss": 2, "rx_nss": 2,
                "tx_retries": 0,
                "tx_duration_us": i * 1000,
                "rx_duration_us": i * 500,
            },
            "wlan1_survey_nonzero": {"5955": {"active_ms": i * 200, "busy_ms": i * 20000}},
            "zte": {"rssi_dbm": z_rssi, "rscp_dbm": z_rscp, "ecio_db": z_ecio},
            "temps_c": {"iwlwifi_1": 39.0, "mt7925_phy1": 42.0},
        })
    return samples


def test_feature_extraction_and_survey_exclusion():
    samples = _make_synthetic_stream(n=40)
    for mode in ABLATION_MODES:
        X, names, t, labels = extract_features(samples, window=5, ablation=mode)
        assert X.shape[0] == 40
        assert X.shape[1] == len(names)
        assert len(t) == 40
        assert len(labels) == 40
        assert all("survey" not in fn for fn in names)
        assert all("busy" not in fn for fn in names)


def test_scaler_handles_nans_and_constants():
    samples = _make_synthetic_stream(n=30)
    samples[5]["wlan0"]["chains_dbm"] = [samples[5]["wlan0"]["chains_dbm"][0]]  # drop chain1
    X, _, _, _ = extract_features(samples, window=5, ablation="wifi_plus_webcube")
    scaler = BaselineScaler(min_std=0.25).fit(X)
    Z = scaler.transform(X)
    assert not np.any(np.isnan(Z))
    assert not np.any(np.isinf(Z))


def test_detectors_low_fpr_on_static_and_detect_synthetic_event():
    tr = _make_synthetic_stream(n=200, seed=1)
    va_static = _make_synthetic_stream(n=200, seed=2)
    va_event = _make_synthetic_stream(n=160, seed=3, perturb_slice=(70, 105), perturb_wifi=True)

    X_tr, _, _, _ = extract_features(tr, window=10, ablation="wifi_plus_webcube")
    X_vs, _, t_vs, lbl_vs = extract_features(va_static, window=10, ablation="wifi_plus_webcube")
    X_ve, _, t_ve, lbl_ve = extract_features(va_event, window=10, ablation="wifi_plus_webcube")

    scaler = BaselineScaler(min_std=0.25).fit(X_tr)
    Z_tr = scaler.transform(X_tr)
    Z_vs = scaler.transform(X_vs)
    Z_ve = scaler.transform(X_ve)

    for det in [
        AdaptiveZDetector(),
        EWMADetector(),
        CUSUMDetector(),
        PCADetector(),
        IsolationForestDetector(n_trees=60, seed=42),
    ]:
        det.fit(Z_tr, active_mask=scaler.active_mask)
        preds_static, _ = det.predict(Z_vs)
        m_static = score_predictions(preds_static, lbl_vs, t_vs)
        assert m_static["fpr"] <= 0.10, f"{det.name} static FPR too high: {m_static}"

        preds_evt, _ = det.predict(Z_ve)
        m_evt = score_predictions(preds_evt, lbl_ve, t_ve)
        assert m_evt["events_detected"] == 1, f"{det.name} missed synthetic event: {m_evt}"
        assert m_evt["detection_latency_s_median"] is not None
        assert m_evt["detection_latency_s_median"] <= 3.0


def test_ablation_pipeline_and_event_intervals():
    tr = _make_synthetic_stream(n=120, seed=10)
    va = _make_synthetic_stream(n=120, seed=11)
    camp = _make_synthetic_stream(n=120, seed=12, perturb_slice=(40, 65), perturb_wifi=True, perturb_zte=True)
    res = run_evaluation(tr, va, labeled_campaigns={"syn_trial": camp}, window=8)
    assert set(res["ablation"].keys()) == set(ABLATION_MODES)
    assert res["ablation"]["wifi_plus_webcube"]["campaigns"]["syn_trial"]["EWMA"]["events_detected"] == 1

    intervals = find_event_intervals([s["label"] for s in camp], np.array([s["t_rel_s"] for s in camp]))
    assert len(intervals) == 1
    assert intervals[0][0] == 40 and intervals[0][1] == 64


def test_zero_variance_ablation_does_not_explode():
    tr = _make_synthetic_stream(n=50, seed=20)
    va = _make_synthetic_stream(n=50, seed=21)
    res = run_evaluation(tr, va, window=5)
    wc = res["ablation"]["webcube_only"]
    assert wc["active_feature_count"] == 0
    for det_name, metrics in wc["static_validation"].items():
        assert metrics["fpr"] == 0.0
        assert metrics["val_score_mean"] == 0.0


def test_compare_ab_calibrates_on_static_only_and_plots(tmp_path):
    s_stat = _make_synthetic_stream(n=100, seed=30)
    for s in s_stat:
        s["label"] = "STATIC_EMPTY"
    s_dyn = _make_synthetic_stream(n=100, seed=31, perturb_slice=(0, 100), perturb_wifi=True)
    for s in s_dyn:
        s["label"] = "DYNAMIC_MOVEMENT"

    rep = compare_datasets(s_stat, s_dyn, window=8)
    assert len(rep["top_distinguishing_features"]) > 0
    w1_det = rep["detector_evaluation"]["wlan1_only"]["detectors"]
    assert w1_det["EWMA"]["dynamic_alarm_rate"] > w1_det["EWMA"]["static_alarm_rate"]

    out_png = tmp_path / "cmp.png"
    plot_comparative(s_stat, s_dyn, str(out_png), window=8, title_prefix="UnitTest")
    assert out_png.exists() and out_png.stat().st_size > 1000


def test_blind_3condition_validation_per_chain_outliers_and_cusum_recovery(tmp_path):
    tr_ref = _make_synthetic_stream(n=120, seed=40)
    s_a = _make_synthetic_stream(n=100, seed=41)
    s_b = _make_synthetic_stream(n=100, seed=42, perturb_slice=(0, 100), perturb_wifi=True)
    s_c = _make_synthetic_stream(n=100, seed=43)
    # Inject missing chain1 values on wlan0 and an outlier on wlan1 chain1
    for i in range(10):
        s_a[i]["wlan0"]["chains_dbm"] = [s_a[i]["wlan0"]["chains_dbm"][0]]
    s_b[20]["wlan1"]["chains_dbm"][1] = -95

    cond_map = {"STATIC_EMPTY": s_a, "DYNAMIC_MOVEMENT": s_b, "STATIC_OCCUPIED": s_c}
    rep_abc = validate_campaign(
        tr_ref, cond_map, ("STATIC_EMPTY", "DYNAMIC_MOVEMENT", "STATIC_OCCUPIED"),
        extra_static_baselines={"indep_static": tr_ref}, window=8,
    )
    assert set(rep_abc["detector_evaluation"].keys()) == set(FAST_DETECTOR_MODES)
    assert "webcube_only" not in rep_abc["detector_evaluation"]
    assert rep_abc["per_chain_mimo_analysis"]["STATIC_EMPTY"]["wlan0_chain1"]["n_missing"] == 10
    assert rep_abc["per_chain_mimo_analysis"]["DYNAMIC_MOVEMENT"]["wlan1_chain1"]["outlier_count"] >= 1
    assert rep_abc["cusum_persistence_and_recovery"]["wlan1_only"]["post_dynamic_recovery"]["transition"] == "DYNAMIC_MOVEMENT -> STATIC_OCCUPIED"

    rep_cba = validate_campaign(tr_ref, cond_map, ("STATIC_OCCUPIED", "DYNAMIC_MOVEMENT", "STATIC_EMPTY"), window=8)
    assert rep_cba["cusum_persistence_and_recovery"]["wlan1_only"]["post_dynamic_recovery"]["transition"] == "DYNAMIC_MOVEMENT -> STATIC_EMPTY"

    out_png = tmp_path / "abc.png"
    plot_three_conditions(tr_ref, cond_map, str(out_png), window=8)
    assert out_png.exists() and out_png.stat().st_size > 1000



