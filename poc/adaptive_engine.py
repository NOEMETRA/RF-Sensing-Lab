#!/usr/bin/env python3
"""Dual-timescale adaptive RF sensing engine with per-chain quality & baseline protection.

Designed to solve inter-session radio drift while preserving sensitivity to physical motion,
handling MIMO chain dropouts cleanly without artificial imputation spikes, separating
traffic-confounded shifts, and emitting an explicit UNCERTAIN state on low reliability.
"""

import math
import numpy as np

CHAIN_KEYS = ("w0_c0", "w0_c1", "w1_c0", "w1_c1")


def _get_chain(sample, iface, idx):
    chains = sample.get(iface, {}).get("chains_dbm", [])
    if idx < len(chains) and chains[idx] is not None:
        return float(chains[idx])
    return np.nan


def _get_float(val):
    return float(val) if val is not None else np.nan


def _mad_scale(arr, floor=0.5):
    if len(arr) < 3:
        return floor
    med = float(np.median(arr))
    mad = float(np.median(np.abs(arr - med)))
    return max(1.4826 * mad, floor)


class DualTimescaleAdaptiveEngine:
    """Dual-timescale statistical + adaptive-fusion RF perturbation detector.

    Modes (for feature-contribution ablation):
      - "raw_rssi_only": non-adaptive raw RSSI deviation from initial reference
      - "differential_mad": dual-timescale differential RSSI / MAD only (no chain-diff/var/ACK/MCS)
      - "full": full dual-timescale engine with variance, derivatives, chain-diff, ACK, MCS & traffic guard
    """

    def __init__(
        self,
        fast_window=10,
        qual_window=25,
        lam_fast=0.35,
        cusum_decay=0.72,
        alpha_slow_mean=0.04,
        alpha_slow_scale=0.02,
        drift_thr=2.0,
        thr_quantile=0.99,
        thr_margin=1.35,
        hysteresis_low_ratio=0.80,
        recovery_hold_samples=2,
        min_chain_presence=0.30,
        min_reliable_chains=2,
        max_dt_gap_s=1.5,
        huber_k=3.5,
        max_freeze_samples=40,
        feature_mode="full",
        allowed_chains=None,
    ):
        self.fast_window = fast_window
        self.qual_window = qual_window
        self.lam_fast = lam_fast
        self.cusum_decay = cusum_decay
        self.alpha_slow_mean = alpha_slow_mean
        self.alpha_slow_scale = alpha_slow_scale
        self.drift_thr = drift_thr
        self.thr_quantile = thr_quantile
        self.thr_margin = thr_margin
        self.hysteresis_low_ratio = hysteresis_low_ratio
        self.recovery_hold_samples = recovery_hold_samples
        self.min_chain_presence = min_chain_presence
        self.min_reliable_chains = min_reliable_chains
        self.max_dt_gap_s = max_dt_gap_s
        self.huber_k = huber_k
        self.max_freeze_samples = max_freeze_samples
        self.feature_mode = feature_mode
        self.allowed_chains = tuple(allowed_chains) if allowed_chains is not None else CHAIN_KEYS

        # Calibration references (fit strictly on training STATIC_EMPTY)
        self.ref_chain_mean = {}
        self.ref_chain_scale = {}
        self.ref_chain_var = {}
        self.ref_chain_dt_scale = {}
        self.ref_ack_mean = -55.0
        self.ref_ack_scale = 2.0
        self.ref_rx_mcs = {"wlan0": 9.0, "wlan1": 8.5}
        self.ref_airtime_rate = 0.02
        self.ref_beacon_rate = 9.7
        self.fast_threshold_high = 1.5
        self.fast_threshold_low = 1.125
        self.cusum_ref_k = 0.8

    def _extract_raw_rows(self, samples):
        rows = []
        prev_w0_ret, prev_w0_bcn = None, None
        prev_w1_txd, prev_w1_rxd = None, None
        prev_t = None
        for i, s in enumerate(samples):
            t = float(s.get("t_rel_s", i * 0.2))
            dt = (t - prev_t) if (prev_t is not None and (t - prev_t) > 0) else 0.2

            w0 = s.get("wlan0", {})
            w1 = s.get("wlan1", {})
            w0_ret = _get_float(w0.get("tx_retries"))
            w0_bcn = _get_float(w0.get("beacon_rx"))
            w1_txd = _get_float(w1.get("tx_duration_us"))
            w1_rxd = _get_float(w1.get("rx_duration_us"))

            bcn_rate = ((w0_bcn - prev_w0_bcn) / dt) if (prev_w0_bcn is not None and not np.isnan(w0_bcn) and w0_bcn >= prev_w0_bcn) else np.nan
            ret_rate = ((w0_ret - prev_w0_ret) / dt) if (prev_w0_ret is not None and not np.isnan(w0_ret) and w0_ret >= prev_w0_ret) else np.nan
            tx_air = (((w1_txd - prev_w1_txd) * 1e-6) / dt) if (prev_w1_txd is not None and not np.isnan(w1_txd) and w1_txd >= prev_w1_txd) else np.nan
            rx_air = (((w1_rxd - prev_w1_rxd) * 1e-6) / dt) if (prev_w1_rxd is not None and not np.isnan(w1_rxd) and w1_rxd >= prev_w1_rxd) else np.nan

            if not np.isnan(w0_ret):
                prev_w0_ret = w0_ret
            if not np.isnan(w0_bcn):
                prev_w0_bcn = w0_bcn
            if not np.isnan(w1_txd):
                prev_w1_txd = w1_txd
            if not np.isnan(w1_rxd):
                prev_w1_rxd = w1_rxd
            prev_t = t

            rows.append({
                "t": t,
                "w0_c0": _get_chain(s, "wlan0", 0),
                "w0_c1": _get_chain(s, "wlan0", 1),
                "w1_c0": _get_chain(s, "wlan1", 0),
                "w1_c1": _get_chain(s, "wlan1", 1),
                "w1_ack": _get_float(w1.get("last_ack_signal_dbm")),
                "w0_rx_mcs": _get_float(w0.get("rx_mcs")),
                "w1_rx_mcs": _get_float(w1.get("rx_mcs")),
                "w0_rx_nss": _get_float(w0.get("rx_nss")),
                "bcn_rate": bcn_rate,
                "ret_rate": ret_rate,
                "airtime_total": (tx_air + rx_air) if (not np.isnan(tx_air) and not np.isnan(rx_air)) else np.nan,
            })
        return rows

    def fit(self, train_samples):
        rows = self._extract_raw_rows(train_samples)
        for ch in CHAIN_KEYS:
            vals = np.array([r[ch] for r in rows if not np.isnan(r[ch])], dtype=float)
            if len(vals) >= 3:
                self.ref_chain_mean[ch] = float(np.median(vals))
                self.ref_chain_scale[ch] = _mad_scale(vals, floor=0.5)
                self.ref_chain_var[ch] = max(float(np.var(vals)), 0.25)
                # Valid temporal derivatives
                dts = []
                last_v, last_t = None, None
                for r in rows:
                    if not np.isnan(r[ch]):
                        if last_v is not None and 0 < (r["t"] - last_t) <= self.max_dt_gap_s:
                            dts.append(abs(r[ch] - last_v) / (r["t"] - last_t))
                        last_v, last_t = r[ch], r["t"]
                self.ref_chain_dt_scale[ch] = max(float(np.median(dts)) + 1.5 * _mad_scale(np.array(dts), floor=1.0), 2.5) if dts else 3.0
            else:
                self.ref_chain_mean[ch] = -55.0
                self.ref_chain_scale[ch] = 1.0
                self.ref_chain_var[ch] = 0.5
                self.ref_chain_dt_scale[ch] = 3.0

        acks = np.array([r["w1_ack"] for r in rows if not np.isnan(r["w1_ack"])], dtype=float)
        if len(acks) >= 3:
            self.ref_ack_mean = float(np.median(acks))
            self.ref_ack_scale = _mad_scale(acks, floor=1.0)

        for iface, k in (("wlan0", "w0_rx_mcs"), ("wlan1", "w1_rx_mcs")):
            mvals = np.array([r[k] for r in rows if not np.isnan(r[k])], dtype=float)
            if len(mvals) > 0:
                self.ref_rx_mcs[iface] = float(np.median(mvals))

        airs = np.array([r["airtime_total"] for r in rows if not np.isnan(r["airtime_total"])], dtype=float)
        if len(airs) >= 3:
            self.ref_airtime_rate = max(float(np.median(airs)), 0.01)

        bcns = np.array([r["bcn_rate"] for r in rows if not np.isnan(r["bcn_rate"])], dtype=float)
        if len(bcns) >= 3:
            self.ref_beacon_rate = max(float(np.median(bcns)), 5.0)

        # Calibrate fast threshold strictly on training baseline pass (with uncalibrated thr=999 so baseline adapts normally)
        self.fast_threshold_high = 999.0
        self.fast_threshold_low = 999.0
        self.cusum_ref_k = 0.0
        res = self.run(train_samples, update_baseline=(self.feature_mode != "raw_rssi_only"))
        raw_fast = np.array([x["fast_raw_score"] for x in res["timeline"]], dtype=float)
        self.cusum_ref_k = float(np.mean(raw_fast) + 1.0 * np.std(raw_fast))

        # Re-run to calibrate CUSUM + EWMA combined fast score threshold on training baseline
        res2 = self.run(train_samples, update_baseline=(self.feature_mode != "raw_rssi_only"))
        comb = np.array([x["fast_score"] for x in res2["timeline"]], dtype=float)
        q_thr = float(np.quantile(comb, self.thr_quantile)) * self.thr_margin
        s_thr = float(np.mean(comb) + 3.2 * np.std(comb))
        self.fast_threshold_high = max(q_thr, s_thr, 0.85)
        self.fast_threshold_low = self.fast_threshold_high * self.hysteresis_low_ratio
        return self

    def run(self, samples, update_baseline=True):
        """Process stream causally sample-by-sample and return per-sample telemetry + summary."""
        rows = self._extract_raw_rows(samples)

        slow_mean = dict(self.ref_chain_mean)
        slow_scale = dict(self.ref_chain_scale)
        slow_ack_mean = self.ref_ack_mean
        slow_ack_scale = self.ref_ack_scale

        # Causal ring buffers per chain
        valid_buf = {ch: [] for ch in CHAIN_KEYS}  # list of (t, val)
        pres_buf = {ch: [] for ch in CHAIN_KEYS}   # list of 0/1 presence
        last_valid = {ch: (None, None) for ch in CHAIN_KEYS}
        ack_buf = []
        pair_diff_buf = {"wlan0": [], "wlan1": []}

        ewma_fast = 0.0
        cusum_fast = 0.0
        in_event = False
        quiet_streak = 0
        freeze_streak = 0
        prev_nss = None
        timeline = []

        eff_min_chains = min(self.min_reliable_chains, len(self.allowed_chains))

        for i, r in enumerate(rows):
            t = r["t"]

            # 1. Update presence/quality buffers & per-chain stats (NO imputation!)
            chain_metrics = {}
            reliable_chains = []
            raw_weights = {}

            for ch in self.allowed_chains:
                val = r[ch]
                is_present = not np.isnan(val)
                pres_buf[ch].append(1 if is_present else 0)
                if len(pres_buf[ch]) > self.qual_window:
                    pres_buf[ch].pop(0)
                presence = sum(pres_buf[ch]) / len(pres_buf[ch])

                if is_present:
                    valid_buf[ch].append((t, val))
                    if len(valid_buf[ch]) > self.fast_window:
                        valid_buf[ch].pop(0)

                # Need recent valid samples in window
                recent_vals = np.array([v for _, v in valid_buf[ch]], dtype=float)
                if not is_present:
                    chain_metrics[ch] = {"present": False, "presence": presence, "reliable": False}
                    continue

                # Differential residual relative to slow baseline (or fixed ref in raw_rssi_only)
                # Warmup fast-anchor for new sessions if not raw_rssi_only
                if i == 0 and self.feature_mode != "raw_rssi_only" and update_baseline:
                    slow_mean[ch] = val
                base_mu = self.ref_chain_mean[ch] if self.feature_mode == "raw_rssi_only" else slow_mean[ch]
                base_sc = self.ref_chain_scale[ch] if self.feature_mode == "raw_rssi_only" else slow_scale[ch]
                resid = val - base_mu
                z_level = min(abs(resid) / max(base_sc, 0.5), 6.0)

                # NaN-aware temporal derivative
                lv, lt = last_valid[ch]
                if lv is not None and 0 < (t - lt) <= self.max_dt_gap_s:
                    dt_val = abs(val - lv) / (t - lt)
                    z_dt = min(dt_val / self.ref_chain_dt_scale[ch], 6.0)
                else:
                    z_dt = 0.0
                last_valid[ch] = (val, t)

                # NaN-aware & single-outlier-trimmed short-window variance ratio
                if len(recent_vals) >= 5:
                    med_r = float(np.median(recent_vals))
                    drop_idx = int(np.argmax(np.abs(recent_vals - med_r)))
                    trimmed = np.delete(recent_vals, drop_idx)
                    fast_var = float(np.var(trimmed))
                    var_ratio = math.sqrt(fast_var / max(self.ref_chain_var[ch], 0.35))
                    z_var = min(max(var_ratio - 1.0, 0.0), 6.0)
                elif len(recent_vals) >= 3:
                    fast_var = float(np.var(recent_vals))
                    var_ratio = math.sqrt(fast_var / max(self.ref_chain_var[ch], 0.35))
                    z_var = min(max(var_ratio - 1.0, 0.0), 6.0)
                else:
                    z_var = 0.0

                is_reliable = presence >= self.min_chain_presence
                if is_reliable:
                    reliable_chains.append(ch)
                    # Weight penalizes chronic missingness & noisy baseline scale
                    raw_weights[ch] = presence / max(base_sc, 0.5)

                chain_metrics[ch] = {
                    "present": True,
                    "presence": round(presence, 3),
                    "reliable": is_reliable,
                    "resid": resid,
                    "z_level": z_level,
                    "z_var": z_var,
                    "z_dt": z_dt,
                }

            # 2. Pairwise chain imbalance variance (NaN-aware)
            z_imbalance = 0.0
            imb_terms = []
            for iface, c0k, c1k in (("wlan0", "w0_c0", "w0_c1"), ("wlan1", "w1_c0", "w1_c1")):
                if c0k in self.allowed_chains and c1k in self.allowed_chains:
                    if not np.isnan(r[c0k]) and not np.isnan(r[c1k]):
                        pair_diff_buf[iface].append(r[c0k] - r[c1k])
                        if len(pair_diff_buf[iface]) > self.fast_window:
                            pair_diff_buf[iface].pop(0)
                    if len(pair_diff_buf[iface]) >= 3:
                        imb_std = float(np.std(pair_diff_buf[iface]))
                        imb_terms.append(min(max(imb_std - 0.8, 0.0), 5.0))
            if imb_terms:
                z_imbalance = float(np.mean(imb_terms))

            # 3. ACK & MCS features (drift-invariant ACK variance + MCS drop)
            z_ack = 0.0
            if not np.isnan(r["w1_ack"]) and ("w1_c0" in self.allowed_chains or "w1_c1" in self.allowed_chains):
                if i == 0 and self.feature_mode != "raw_rssi_only" and update_baseline:
                    slow_ack_mean = r["w1_ack"]
                ack_buf.append(r["w1_ack"])
                if len(ack_buf) > self.fast_window:
                    ack_buf.pop(0)
                ack_res = abs(r["w1_ack"] - slow_ack_mean) / max(slow_ack_scale, 1.0)
                ack_var = float(np.std(ack_buf)) / max(slow_ack_scale, 1.0) if len(ack_buf) >= 3 else 0.0
                z_ack = min(0.35 * ack_res + 0.65 * max(ack_var - 1.0, 0.0), 4.0)

            z_mcs = 0.0
            mcs_terms = []
            if not np.isnan(r["w0_rx_mcs"]) and ("w0_c0" in self.allowed_chains or "w0_c1" in self.allowed_chains):
                mcs_terms.append(max(self.ref_rx_mcs["wlan0"] - r["w0_rx_mcs"], 0.0))
            if not np.isnan(r["w1_rx_mcs"]) and ("w1_c0" in self.allowed_chains or "w1_c1" in self.allowed_chains):
                mcs_terms.append(max(self.ref_rx_mcs["wlan1"] - r["w1_rx_mcs"], 0.0) * 0.7)
            if mcs_terms:
                z_mcs = min(float(np.mean(mcs_terms)), 4.0)

            # 4. Traffic confounding indicator (airtime surge, beacon loss, NSS flip)
            nss_flip = 1.0 if (prev_nss is not None and not np.isnan(r["w0_rx_nss"]) and r["w0_rx_nss"] != prev_nss) else 0.0
            if not np.isnan(r["w0_rx_nss"]):
                prev_nss = r["w0_rx_nss"]
            air_ratio = (r["airtime_total"] / self.ref_airtime_rate) if not np.isnan(r["airtime_total"]) else 1.0
            bcn_drop = max((self.ref_beacon_rate - r["bcn_rate"]) / self.ref_beacon_rate, 0.0) if not np.isnan(r["bcn_rate"]) else 0.0
            traffic_confound = max(air_ratio - 2.5, 0.0) * 0.5 + bcn_drop * 1.5 + nss_flip * 1.0

            # 5. Adaptive weighted fusion across reliable chains
            uncertain = len(reliable_chains) < eff_min_chains
            w_sum = sum(raw_weights.values())
            norm_weights = {ch: (raw_weights[ch] / w_sum) for ch in reliable_chains} if w_sum > 0 else {}

            if uncertain or not norm_weights:
                fast_raw = 0.0
            elif self.feature_mode == "raw_rssi_only":
                fast_raw = sum(norm_weights[ch] * chain_metrics[ch]["z_level"] for ch in reliable_chains)
            elif self.feature_mode == "differential_mad":
                fast_raw = sum(
                    norm_weights[ch] * (0.65 * chain_metrics[ch]["z_level"] + 0.35 * chain_metrics[ch]["z_dt"])
                    for ch in reliable_chains
                )
            else:
                # Full adaptive fusion: drift-invariant var + dt + level gated by dynamic perturbation + imbalance + ACK + MCS
                elevated = sum(1 for ch in reliable_chains if (chain_metrics[ch]["z_var"] > 1.1 or chain_metrics[ch]["z_dt"] > 1.6))
                level_w = 0.25 if elevated >= 1 else 0.05
                chain_contrib = sum(
                    norm_weights[ch] * (
                        level_w * chain_metrics[ch]["z_level"]
                        + 0.52 * chain_metrics[ch]["z_var"]
                        + 0.28 * chain_metrics[ch]["z_dt"]
                    )
                    for ch in reliable_chains
                )
                # Multi-chain consensus bonus when >=2 chains show elevated var/dt simultaneously
                consensus_mult = 1.15 if elevated >= 2 else (0.85 if len(reliable_chains) >= 3 and elevated == 1 else 1.0)
                # Attenuate pure traffic-induced shift if RF multi-chain variance is low
                traffic_atten = 0.7 if (traffic_confound > 1.0 and elevated <= 1) else 1.0
                fast_raw = (chain_contrib + 0.25 * z_imbalance + 0.12 * z_ack + 0.18 * z_mcs) * consensus_mult * traffic_atten

            # 6. Fast EWMA + fast leaky CUSUM
            ewma_fast = self.lam_fast * fast_raw + (1.0 - self.lam_fast) * ewma_fast
            cusum_fast = max(0.0, self.cusum_decay * cusum_fast + (fast_raw - self.cusum_ref_k))
            fast_score = 0.65 * ewma_fast + 0.35 * cusum_fast

            # 7. Slow drift metric (relative to initial training reference)
            if reliable_chains:
                drift_score = math.sqrt(
                    sum(
                        norm_weights[ch] * ((slow_mean[ch] - self.ref_chain_mean[ch]) / max(self.ref_chain_scale[ch], 0.5)) ** 2
                        for ch in reliable_chains
                    )
                )
            else:
                drift_score = 0.0
            drift_detected = drift_score > self.drift_thr

            # 8. State machine with hysteresis & baseline freeze protection
            if uncertain:
                state = "UNCERTAIN"
                baseline_frozen = True
                variation_source = "UNCERTAIN"
            else:
                if not in_event:
                    if fast_score > self.fast_threshold_high:
                        in_event = True
                        quiet_streak = 0
                else:
                    if fast_score < self.fast_threshold_low:
                        quiet_streak += 1
                        if quiet_streak >= self.recovery_hold_samples:
                            in_event = False
                            quiet_streak = 0
                    else:
                        quiet_streak = 0

                if in_event:
                    state = "EVENT"
                    baseline_frozen = True
                    variation_source = "TRAFFIC_CONFOUNDED" if (traffic_confound > 1.2 and elevated <= 1) else "RF_MOTION"
                else:
                    state = "QUIET"
                    baseline_frozen = False
                    variation_source = "DRIFT_TRACKING" if drift_detected else "QUIET"

            # 9. Controlled baseline update when QUIET (fast warmup in first 15 samples if no dynamic variance)
            if baseline_frozen:
                freeze_streak += 1
            else:
                freeze_streak = 0

            allow_update = not baseline_frozen
            leak_mult = 1.0
            if not baseline_frozen and i < 15:
                # Rapid initial DC re-anchoring on static start of a distant session
                leak_mult = 3.0
            elif baseline_frozen and not uncertain and freeze_streak > self.max_freeze_samples:
                # Prevent permanent step-drift deadlock while limiting event absorption
                allow_update = True
                leak_mult = 0.35

            if update_baseline and allow_update and self.feature_mode != "raw_rssi_only":
                for ch in reliable_chains:
                    val = r[ch]
                    resid = val - slow_mean[ch]
                    clip_lim = self.huber_k * max(slow_scale[ch], 0.5)
                    clipped = max(-clip_lim, min(clip_lim, resid))
                    slow_mean[ch] += (self.alpha_slow_mean * leak_mult) * clipped
                    # Update scale smoothly with floor
                    abs_res = min(abs(resid), clip_lim)
                    slow_scale[ch] = max((1.0 - self.alpha_slow_scale * leak_mult) * slow_scale[ch] + (self.alpha_slow_scale * leak_mult) * (1.4826 * abs_res), 0.5)
                if not np.isnan(r["w1_ack"]):
                    ack_res = r["w1_ack"] - slow_ack_mean
                    ack_clip = self.huber_k * max(slow_ack_scale, 1.0)
                    slow_ack_mean += (self.alpha_slow_mean * leak_mult) * max(-ack_clip, min(ack_clip, ack_res))
                    slow_ack_scale = max((1.0 - self.alpha_slow_scale * leak_mult) * slow_ack_scale + (self.alpha_slow_scale * leak_mult) * min(abs(ack_res), ack_clip), 0.8)

            timeline.append({
                "idx": i,
                "t_rel_s": round(t, 4),
                "state": state,
                "alarm": 1 if state == "EVENT" else 0,
                "uncertain": 1 if state == "UNCERTAIN" else 0,
                "baseline_frozen": baseline_frozen,
                "drift_detected": drift_detected,
                "variation_source": variation_source,
                "fast_raw_score": round(fast_raw, 4),
                "fast_ewma_score": round(ewma_fast, 4),
                "fast_cusum_score": round(cusum_fast, 4),
                "fast_score": round(fast_score, 4),
                "fast_norm": round(fast_score / max(self.fast_threshold_high, 1e-6), 4),
                "drift_score": round(drift_score, 4),
                "traffic_confound_score": round(traffic_confound, 4),
                "reliable_chain_count": len(reliable_chains),
                "weights": {ch: round(norm_weights.get(ch, 0.0), 4) for ch in self.allowed_chains},
            })

        alarms = [x["alarm"] for x in timeline]
        uncs = [x["uncertain"] for x in timeline]
        drifts = [1 if x["drift_detected"] else 0 for x in timeline]
        return {
            "summary": {
                "samples": len(timeline),
                "threshold_high": round(self.fast_threshold_high, 4),
                "threshold_low": round(self.fast_threshold_low, 4),
                "alarm_rate": round(float(np.mean(alarms)), 4) if timeline else 0.0,
                "uncertain_rate": round(float(np.mean(uncs)), 4) if timeline else 0.0,
                "drift_rate": round(float(np.mean(drifts)), 4) if timeline else 0.0,
                "fast_norm_mean": round(float(np.mean([x["fast_norm"] for x in timeline])), 4) if timeline else 0.0,
                "fast_norm_p95": round(float(np.quantile([x["fast_norm"] for x in timeline], 0.95)), 4) if timeline else 0.0,
                "fast_norm_max": round(float(np.max([x["fast_norm"] for x in timeline])), 4) if timeline else 0.0,
                "drift_score_mean": round(float(np.mean([x["drift_score"] for x in timeline])), 4) if timeline else 0.0,
                "drift_score_max": round(float(np.max([x["drift_score"] for x in timeline])), 4) if timeline else 0.0,
                "frozen_rate": round(float(np.mean([1 if x["baseline_frozen"] else 0 for x in timeline])), 4) if timeline else 0.0,
            },
            "timeline": timeline,
        }
