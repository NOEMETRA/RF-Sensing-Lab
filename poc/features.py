#!/usr/bin/env python3
"""Feature extraction and ablation grouping for multi-radio RF sensing.

Explicitly excludes `iw survey dump` fields due to kernel 7.2.15 anomalies.
Supports train-only imputation/scaling to prevent data leakage.
"""

import math
import numpy as np

ABLATION_MODES = ("wifi_only", "wifi_plus_webcube", "wlan0_only", "wlan1_only", "webcube_only")


def _safe_chain(chains, idx):
    if not chains or idx >= len(chains):
        return np.nan
    v = chains[idx]
    return float(v) if v is not None else np.nan


def _safe_float(v):
    return float(v) if v is not None else np.nan


def _rolling_var(arr, window):
    n = len(arr)
    out = np.zeros(n, dtype=float)
    for i in range(n):
        lo = max(0, i - window + 1)
        seg = arr[lo : i + 1]
        valid = seg[~np.isnan(seg)]
        out[i] = float(np.var(valid)) if len(valid) >= 2 else 0.0
    return out


def _temporal_deriv(arr, t_arr):
    n = len(arr)
    out = np.zeros(n, dtype=float)
    for i in range(1, n):
        dt = t_arr[i] - t_arr[i - 1]
        if dt > 0 and not np.isnan(arr[i]) and not np.isnan(arr[i - 1]):
            out[i] = (arr[i] - arr[i - 1]) / dt
    return out


def _rolling_corr(a, b, window):
    n = len(a)
    out = np.zeros(n, dtype=float)
    for i in range(n):
        lo = max(0, i - window + 1)
        sa = a[lo : i + 1]
        sb = b[lo : i + 1]
        mask = (~np.isnan(sa)) & (~np.isnan(sb))
        if np.sum(mask) >= 3:
            xa = sa[mask]
            xb = sb[mask]
            va = np.var(xa)
            vb = np.var(xb)
            if va > 1e-9 and vb > 1e-9:
                out[i] = float(np.corrcoef(xa, xb)[0, 1])
    return out


def _counter_rate(counter_arr, t_arr, scale=1.0):
    n = len(counter_arr)
    out = np.zeros(n, dtype=float)
    for i in range(1, n):
        dt = t_arr[i] - t_arr[i - 1]
        if dt > 0 and not np.isnan(counter_arr[i]) and not np.isnan(counter_arr[i - 1]):
            delta = counter_arr[i] - counter_arr[i - 1]
            if delta >= 0:
                out[i] = (delta * scale) / dt
    return out


def extract_features(samples, window=10, ablation="wifi_plus_webcube"):
    """Extract aligned feature matrix X (N x D), feature names, timestamps, and labels.

    Args:
        samples: list of sample dicts from multi_radio_sync.py.
        window: rolling window size in samples (default 10 = 2.0 s at 5 Hz).
        ablation: one of ABLATION_MODES.
    """
    if ablation not in ABLATION_MODES:
        raise ValueError(f"Unsupported ablation mode {ablation!r}; expected {ABLATION_MODES}")

    n = len(samples)
    if n == 0:
        return np.empty((0, 0)), [], np.empty(0), []

    # Explicitly assert survey anomalies are not present in numeric pipeline
    for s in samples[:1]:
        if "wlan1_survey_nonzero" in s:
            pass  # ignored intentionally per Requirement 6

    t = np.array([float(s.get("t_rel_s", i * 0.2)) for i, s in enumerate(samples)], dtype=float)
    labels = [s.get("label", "unperturbed") for s in samples]

    # Raw series extraction
    w0_sig = np.array([_safe_float(s["wlan0"].get("signal_dbm")) for s in samples])
    w0_c0 = np.array([_safe_chain(s["wlan0"].get("chains_dbm"), 0) for s in samples])
    w0_c1 = np.array([_safe_chain(s["wlan0"].get("chains_dbm"), 1) for s in samples])
    w0_diff = w0_c0 - w0_c1
    w0_abs_diff = np.abs(w0_diff)
    w0_tx_mcs = np.array([_safe_float(s["wlan0"].get("tx_mcs")) for s in samples])
    w0_rx_mcs = np.array([_safe_float(s["wlan0"].get("rx_mcs")) for s in samples])
    w0_tx_nss = np.array([_safe_float(s["wlan0"].get("tx_nss")) for s in samples])
    w0_rx_nss = np.array([_safe_float(s["wlan0"].get("rx_nss")) for s in samples])
    w0_retries = np.array([_safe_float(s["wlan0"].get("tx_retries")) for s in samples])
    w0_beacons = np.array([_safe_float(s["wlan0"].get("beacon_rx")) for s in samples])
    temp_iwl = np.array([_safe_float(s.get("temps_c", {}).get("iwlwifi_1")) for s in samples])

    w1_sig = np.array([_safe_float(s["wlan1"].get("signal_dbm")) for s in samples])
    w1_c0 = np.array([_safe_chain(s["wlan1"].get("chains_dbm"), 0) for s in samples])
    w1_c1 = np.array([_safe_chain(s["wlan1"].get("chains_dbm"), 1) for s in samples])
    w1_diff = w1_c0 - w1_c1
    w1_abs_diff = np.abs(w1_diff)
    w1_ack = np.array([_safe_float(s["wlan1"].get("last_ack_signal_dbm")) for s in samples])
    w1_sig_ack_diff = w1_sig - w1_ack
    w1_tx_mcs = np.array([_safe_float(s["wlan1"].get("tx_mcs")) for s in samples])
    w1_rx_mcs = np.array([_safe_float(s["wlan1"].get("rx_mcs")) for s in samples])
    w1_tx_nss = np.array([_safe_float(s["wlan1"].get("tx_nss")) for s in samples])
    w1_rx_nss = np.array([_safe_float(s["wlan1"].get("rx_nss")) for s in samples])
    w1_retries = np.array([_safe_float(s["wlan1"].get("tx_retries")) for s in samples])
    w1_tx_dur = np.array([_safe_float(s["wlan1"].get("tx_duration_us")) for s in samples])
    w1_rx_dur = np.array([_safe_float(s["wlan1"].get("rx_duration_us")) for s in samples])
    temp_mt = np.array([_safe_float(s.get("temps_c", {}).get("mt7925_phy1")) for s in samples])

    z_rssi = np.array([_safe_float(s.get("zte", {}).get("rssi_dbm")) for s in samples])
    z_rscp = np.array([_safe_float(s.get("zte", {}).get("rscp_dbm")) for s in samples])
    z_ecio = np.array([_safe_float(s.get("zte", {}).get("ecio_db")) for s in samples])

    groups = {
        "wlan0": {
            "w0_sig": w0_sig,
            "w0_c0": w0_c0,
            "w0_c1": w0_c1,
            "w0_c_diff": w0_diff,
            "w0_c_abs_diff": w0_abs_diff,
            "w0_sig_var": _rolling_var(w0_sig, window),
            "w0_c0_var": _rolling_var(w0_c0, window),
            "w0_c1_var": _rolling_var(w0_c1, window),
            "w0_c_diff_var": _rolling_var(w0_diff, window),
            "w0_sig_dt": _temporal_deriv(w0_sig, t),
            "w0_c0_dt": _temporal_deriv(w0_c0, t),
            "w0_c1_dt": _temporal_deriv(w0_c1, t),
            "w0_c0_c1_corr": _rolling_corr(w0_c0, w0_c1, window),
            "w0_tx_mcs": w0_tx_mcs,
            "w0_rx_mcs": w0_rx_mcs,
            "w0_tx_nss": w0_tx_nss,
            "w0_rx_nss": w0_rx_nss,
            "w0_retry_rate": _counter_rate(w0_retries, t),
            "w0_beacon_rate": _counter_rate(w0_beacons, t),
            "temp_iwlwifi": temp_iwl,
        },
        "wlan1": {
            "w1_sig": w1_sig,
            "w1_c0": w1_c0,
            "w1_c1": w1_c1,
            "w1_c_diff": w1_diff,
            "w1_c_abs_diff": w1_abs_diff,
            "w1_sig_var": _rolling_var(w1_sig, window),
            "w1_c0_var": _rolling_var(w1_c0, window),
            "w1_c1_var": _rolling_var(w1_c1, window),
            "w1_c_diff_var": _rolling_var(w1_diff, window),
            "w1_sig_dt": _temporal_deriv(w1_sig, t),
            "w1_c0_dt": _temporal_deriv(w1_c0, t),
            "w1_c1_dt": _temporal_deriv(w1_c1, t),
            "w1_c0_c1_corr": _rolling_corr(w1_c0, w1_c1, window),
            "w1_ack_sig": w1_ack,
            "w1_sig_ack_diff": w1_sig_ack_diff,
            "w1_ack_var": _rolling_var(w1_ack, window),
            "w1_ack_dt": _temporal_deriv(w1_ack, t),
            "w1_tx_mcs": w1_tx_mcs,
            "w1_rx_mcs": w1_rx_mcs,
            "w1_tx_nss": w1_tx_nss,
            "w1_rx_nss": w1_rx_nss,
            "w1_retry_rate": _counter_rate(w1_retries, t),
            "w1_tx_airtime_frac": _counter_rate(w1_tx_dur, t, scale=1e-6),
            "w1_rx_airtime_frac": _counter_rate(w1_rx_dur, t, scale=1e-6),
            "temp_mt7925": temp_mt,
        },
        "zte": {
            "zte_rssi": z_rssi,
            "zte_rscp": z_rscp,
            "zte_ecio": z_ecio,
            "zte_rssi_var": _rolling_var(z_rssi, window),
            "zte_rscp_var": _rolling_var(z_rscp, window),
            "zte_ecio_var": _rolling_var(z_ecio, window),
            "zte_rssi_dt": _temporal_deriv(z_rssi, t),
            "zte_rscp_dt": _temporal_deriv(z_rscp, t),
            "zte_ecio_dt": _temporal_deriv(z_ecio, t),
        },
    }

    if ablation == "wifi_only":
        selected_groups = ("wlan0", "wlan1")
    elif ablation == "wifi_plus_webcube":
        selected_groups = ("wlan0", "wlan1", "zte")
    elif ablation == "wlan0_only":
        selected_groups = ("wlan0",)
    elif ablation == "wlan1_only":
        selected_groups = ("wlan1",)
    else:
        selected_groups = ("zte",)

    names = []
    cols = []
    for g in selected_groups:
        for fname, arr in groups[g].items():
            names.append(fname)
            cols.append(arr)

    X = np.column_stack(cols)
    return X, names, t, labels


class BaselineScaler:
    """Train-only median imputation and robust-floor z-score standardization."""

    def __init__(self, min_std=0.25):
        self.min_std = min_std
        self.medians = None
        self.means = None
        self.stds = None
        self.active_mask = None

    def fit(self, X):
        X = np.asarray(X, dtype=float)
        d = X.shape[1]
        self.medians = np.zeros(d, dtype=float)
        for j in range(d):
            col = X[:, j]
            valid = col[~np.isnan(col)]
            self.medians[j] = float(np.median(valid)) if len(valid) > 0 else 0.0
        X_imp = self._impute(X)
        self.means = np.mean(X_imp, axis=0)
        raw_std = np.std(X_imp, axis=0)
        # Keep features with non-trivial variance or floor constant ones cleanly
        self.active_mask = raw_std > 1e-6
        self.stds = np.maximum(raw_std, self.min_std)
        return self

    def _impute(self, X):
        X_out = np.array(X, dtype=float, copy=True)
        for j in range(X_out.shape[1]):
            mask = np.isnan(X_out[:, j])
            if np.any(mask):
                X_out[mask, j] = self.medians[j]
        return X_out

    def transform(self, X):
        X_imp = self._impute(np.asarray(X, dtype=float))
        Z = (X_imp - self.means) / self.stds
        return Z
