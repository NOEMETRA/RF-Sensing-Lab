#!/usr/bin/env python3
"""Configurable synchronized multi-radio telemetry logger with manual event markers.

Sources polled (read-only):
  - ZTE MF17A HTTP API (/goform/goform_get_cmd_process) via --source-ip
  - Intel 8260 (wlan0) via `iw dev wlan0 station dump`
  - MediaTek MT7925U (wlan1) via `iw dev wlan1 station dump` and `ethtool -S wlan1`
  - Kernel thermal hwmon sensors (iwlwifi_1, mt7925_phy1)

Note: `iw survey dump` counters are explicitly excluded from quantitative capture
due to the verified channel-context/scaling anomaly on kernel 7.2.15+kali-amd64.
"""

import argparse
from datetime import datetime, timezone
import glob
import json
import math
import os
import re
import select
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mf17a_probe import MF17AClient, _to_num

EXCLUDED_SOURCES = ["iw_survey_dump_mt7925u_5955MHz_anomaly"]


def run_cmd(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=2.5)
    return p.stdout


def parse_station_dump(iface):
    out = run_cmd(["iw", "dev", iface, "station", "dump"])
    data = {
        "signal_dbm": None,
        "chains_dbm": [],
        "signal_avg_dbm": None,
        "chains_avg_dbm": [],
        "beacon_signal_avg_dbm": None,
        "last_ack_signal_dbm": None,
        "avg_ack_signal_dbm": None,
        "tx_retries": None,
        "tx_failed": None,
        "rx_drop_misc": None,
        "beacon_rx": None,
        "tx_duration_us": None,
        "rx_duration_us": None,
        "tx_bitrate_mbps": None,
        "rx_bitrate_mbps": None,
        "tx_mcs": None,
        "rx_mcs": None,
        "tx_nss": None,
        "rx_nss": None,
    }
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("signal:"):
            m = re.search(r"signal:\s+(-?\d+)\s+\[([^\]]+)\]", s)
            if m:
                data["signal_dbm"] = int(m.group(1))
                data["chains_dbm"] = [int(x.strip()) for x in m.group(2).split(",")]
        elif s.startswith("signal avg:"):
            m = re.search(r"signal avg:\s+(-?\d+)\s+\[([^\]]+)\]", s)
            if m:
                data["signal_avg_dbm"] = int(m.group(1))
                data["chains_avg_dbm"] = [int(x.strip()) for x in m.group(2).split(",")]
        elif s.startswith("beacon signal avg:"):
            m = re.search(r"(-?\d+)", s)
            if m:
                data["beacon_signal_avg_dbm"] = int(m.group(1))
        elif s.startswith("last ack signal:"):
            m = re.search(r"(-?\d+)", s)
            if m:
                data["last_ack_signal_dbm"] = int(m.group(1))
        elif s.startswith("avg ack signal:"):
            m = re.search(r"(-?\d+)", s)
            if m:
                data["avg_ack_signal_dbm"] = int(m.group(1))
        elif s.startswith("tx retries:"):
            data["tx_retries"] = int(s.split(":")[1].strip())
        elif s.startswith("tx failed:"):
            data["tx_failed"] = int(s.split(":")[1].strip())
        elif s.startswith("rx drop misc:"):
            data["rx_drop_misc"] = int(s.split(":")[1].strip())
        elif s.startswith("beacon rx:"):
            data["beacon_rx"] = int(s.split(":")[1].strip())
        elif s.startswith("tx duration:"):
            data["tx_duration_us"] = int(s.split(":")[1].strip().split()[0])
        elif s.startswith("rx duration:"):
            data["rx_duration_us"] = int(s.split(":")[1].strip().split()[0])
        elif s.startswith("tx bitrate:"):
            m = re.search(r"([\d.]+)\s+MBit/s", s)
            if m:
                data["tx_bitrate_mbps"] = float(m.group(1))
            mm = re.search(r"MCS\s+(\d+)", s)
            if mm:
                data["tx_mcs"] = int(mm.group(1))
            mn = re.search(r"NSS\s+(\d+)", s)
            if mn:
                data["tx_nss"] = int(mn.group(1))
        elif s.startswith("rx bitrate:"):
            m = re.search(r"([\d.]+)\s+MBit/s", s)
            if m:
                data["rx_bitrate_mbps"] = float(m.group(1))
            mm = re.search(r"MCS\s+(\d+)", s)
            if mm:
                data["rx_mcs"] = int(mm.group(1))
            mn = re.search(r"NSS\s+(\d+)", s)
            if mn:
                data["rx_nss"] = int(mn.group(1))
    return data


def read_ethtool_wlan1(iface="wlan1"):
    out = run_cmd(["ethtool", "-S", iface])
    keys = (
        "rx_packets", "tx_packets", "tx_retries",
        "tx_beamformer_ppdu_iBF", "tx_beamformer_ppdu_eBF",
        "tx_beamformer_rx_feedback_all", "tx_beamformer_rx_feedback_vht",
        "v_tx_mode_vht", "v_tx_bw_20", "v_tx_bw_40", "v_tx_bw_80",
        "v_tx_nss_1", "v_tx_nss_2",
    )
    res = {}
    for line in out.splitlines():
        s = line.strip()
        for k in keys:
            if s.startswith(k + ":"):
                res[k] = int(s.split(":")[1].strip())
    return res


def read_hwmon_temps():
    temps = {}
    for path in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            name = open(os.path.join(path, "name")).read().strip()
            if name in ("iwlwifi_1", "mt7925_phy1", "x86_pkg_temp", "acpitz"):
                val = int(open(os.path.join(path, "temp1_input")).read().strip())
                temps[name] = round(val / 1000.0, 2)
        except OSError:
            pass
    return temps


def _stats(vals):
    clean = [v for v in vals if v is not None]
    if not clean:
        return None
    mean = sum(clean) / len(clean)
    var = sum((v - mean) ** 2 for v in clean) / len(clean)
    return {
        "n": len(clean),
        "min": min(clean),
        "max": max(clean),
        "mean": round(mean, 3),
        "std": round(math.sqrt(var), 3),
    }


def _pearson(xs, ys):
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(pairs) < 3:
        return None
    mx = sum(x for x, _ in pairs) / len(pairs)
    my = sum(y for _, y in pairs) / len(pairs)
    vx = sum((x - mx) ** 2 for x, _ in pairs)
    vy = sum((y - my) ** 2 for _, y in pairs)
    if vx == 0 or vy == 0:
        return None
    cov = sum((x - mx) * (y - my) for x, y in pairs)
    return round(cov / math.sqrt(vx * vy), 4)


class MarkerManager:
    """Non-blocking manual event marker tracker via stdin during live runs."""

    PRESETS = {
        "1": "walk_los",
        "2": "block_wlan1_antenna",
        "3": "block_webcube",
        "4": "proximity_laptop",
        "5": "door_or_furniture",
        "6": "other_perturbation",
    }

    def __init__(self, interactive=False, default_label="static_baseline"):
        self.interactive = interactive
        self.active_label = None
        self.events = []
        self.default_label = default_label
        if self.interactive:
            print(
                "[MARKER MODE] Comandi (premi Invio dopo il comando):\n"
                "  1..6             -> toggle evento predefinito "
                f"{self.PRESETS}\n"
                "  start <etichetta> -> inizia evento con etichetta custom\n"
                "  end               -> termina evento attivo\n"
                "  q                 -> termina acquisizione in anticipo",
                file=sys.stderr,
                flush=True,
            )

    def poll_stdin(self, t_rel_s, sample_idx):
        if not self.interactive or not sys.stdin or sys.stdin.closed:
            return False
        try:
            ready, _, _ = select.select([sys.stdin], [], [], 0.0)
        except (ValueError, OSError):
            return False
        if not ready:
            return False
        line = sys.stdin.readline()
        if not line:
            return False
        cmd = line.strip()
        if not cmd:
            return False
        ts = datetime.now(timezone.utc).isoformat()
        if cmd == "q":
            return True
        if cmd in self.PRESETS:
            label = self.PRESETS[cmd]
            if self.active_label == label:
                self.events.append({
                    "timestamp_utc": ts, "t_rel_s": round(t_rel_s, 3),
                    "sample_idx": sample_idx, "action": "end", "label": label,
                })
                print(f"[MARKER t={t_rel_s:.2f}s] END {label}", file=sys.stderr, flush=True)
                self.active_label = None
            else:
                if self.active_label is not None:
                    self.events.append({
                        "timestamp_utc": ts, "t_rel_s": round(t_rel_s, 3),
                        "sample_idx": sample_idx, "action": "end", "label": self.active_label,
                    })
                self.active_label = label
                self.events.append({
                    "timestamp_utc": ts, "t_rel_s": round(t_rel_s, 3),
                    "sample_idx": sample_idx, "action": "start", "label": label,
                })
                print(f"[MARKER t={t_rel_s:.2f}s] START {label}", file=sys.stderr, flush=True)
        elif cmd.startswith("start "):
            label = cmd[6:].strip() or "custom_event"
            if self.active_label is not None:
                self.events.append({
                    "timestamp_utc": ts, "t_rel_s": round(t_rel_s, 3),
                    "sample_idx": sample_idx, "action": "end", "label": self.active_label,
                })
            self.active_label = label
            self.events.append({
                "timestamp_utc": ts, "t_rel_s": round(t_rel_s, 3),
                "sample_idx": sample_idx, "action": "start", "label": label,
            })
            print(f"[MARKER t={t_rel_s:.2f}s] START {label}", file=sys.stderr, flush=True)
        elif cmd == "end":
            if self.active_label is not None:
                self.events.append({
                    "timestamp_utc": ts, "t_rel_s": round(t_rel_s, 3),
                    "sample_idx": sample_idx, "action": "end", "label": self.active_label,
                })
                print(f"[MARKER t={t_rel_s:.2f}s] END {self.active_label}", file=sys.stderr, flush=True)
                self.active_label = None
        return False

    def current_label(self):
        return self.active_label if self.active_label is not None else self.default_label


def build_summary(samples, events, campaign_name):
    w0_sig = [s["wlan0"]["signal_dbm"] for s in samples]
    w0_c0 = [s["wlan0"]["chains_dbm"][0] if len(s["wlan0"]["chains_dbm"]) > 0 else None for s in samples]
    w0_c1 = [s["wlan0"]["chains_dbm"][1] if len(s["wlan0"]["chains_dbm"]) > 1 else None for s in samples]
    w0_diff = [a - b if (a is not None and b is not None) else None for a, b in zip(w0_c0, w0_c1)]

    w1_sig = [s["wlan1"]["signal_dbm"] for s in samples]
    w1_c0 = [s["wlan1"]["chains_dbm"][0] if len(s["wlan1"]["chains_dbm"]) > 0 else None for s in samples]
    w1_c1 = [s["wlan1"]["chains_dbm"][1] if len(s["wlan1"]["chains_dbm"]) > 1 else None for s in samples]
    w1_diff = [a - b if (a is not None and b is not None) else None for a, b in zip(w1_c0, w1_c1)]
    w1_ack = [s["wlan1"]["last_ack_signal_dbm"] for s in samples]

    zte_rssi = [s["zte"]["rssi_dbm"] for s in samples]
    zte_rscp = [s["zte"]["rscp_dbm"] for s in samples]
    zte_ecio = [s["zte"]["ecio_db"] for s in samples]

    dur = samples[-1]["t_rel_s"] - samples[0]["t_rel_s"] if len(samples) > 1 else 0.0
    return {
        "campaign": campaign_name,
        "count": len(samples),
        "duration_s": round(dur, 3),
        "achieved_hz": round((len(samples) - 1) / dur, 3) if dur > 0 else 0.0,
        "events_count": len(events),
        "excluded_sources": EXCLUDED_SOURCES,
        "stats": {
            "wlan0_signal_dbm": _stats(w0_sig),
            "wlan0_chain0_dbm": _stats(w0_c0),
            "wlan0_chain1_dbm": _stats(w0_c1),
            "wlan0_chain_imbalance_db": _stats(w0_diff),
            "wlan1_signal_dbm": _stats(w1_sig),
            "wlan1_chain0_dbm": _stats(w1_c0),
            "wlan1_chain1_dbm": _stats(w1_c1),
            "wlan1_chain_imbalance_db": _stats(w1_diff),
            "wlan1_last_ack_signal_dbm": _stats(w1_ack),
            "zte_rssi_dbm": _stats(zte_rssi),
            "zte_rscp_dbm": _stats(zte_rscp),
            "zte_ecio_db": _stats(zte_ecio),
            "temp_iwlwifi_c": _stats([s["temps_c"].get("iwlwifi_1") for s in samples]),
            "temp_mt7925_c": _stats([s["temps_c"].get("mt7925_phy1") for s in samples]),
        },
        "correlations_pearson": {
            "wlan0_c0_vs_c1": _pearson(w0_c0, w0_c1),
            "wlan1_c0_vs_c1": _pearson(w1_c0, w1_c1),
            "wlan1_sig_vs_ack": _pearson(w1_sig, w1_ack),
            "wlan0_sig_vs_wlan1_sig": _pearson(w0_sig, w1_sig),
            "zte_rssi_vs_zte_rscp": _pearson(zte_rssi, zte_rscp),
            "wlan1_sig_vs_zte_rssi": _pearson(w1_sig, zte_rssi),
        },
    }


def main():
    ap = argparse.ArgumentParser(description="Synchronized multi-radio RF telemetry logger.")
    ap.add_argument("--rate-hz", type=float, default=5.0, help="Target acquisition rate in Hz (default: 5.0)")
    ap.add_argument("--interval", type=float, default=None, help="Override period in seconds (takes precedence over --rate-hz)")
    ap.add_argument("--duration", type=float, default=None, help="Target acquisition duration in seconds")
    ap.add_argument("--count", type=int, default=None, help="Number of samples (used if --duration not set; default 20)")
    ap.add_argument("--zte-every", type=int, default=1, help="Query ZTE HTTP API every N samples (default: 1, also acts as wlan1 active probe)")
    ap.add_argument("--slow-every", type=int, default=5, help="Query ethtool/hwmon every N samples (default: 5)")
    ap.add_argument("--source-ip", default="192.168.1.136", help="Local IP bound to wlan1")
    ap.add_argument("--campaign", default="adhoc", help="Campaign identifier")
    ap.add_argument("--default-label", default="unperturbed", help="Label assigned when no manual event is active")
    ap.add_argument("--interactive-markers", action="store_true", help="Enable non-blocking manual event markers via stdin")
    ap.add_argument("--output", required=True, help="Output JSON path")
    args = ap.parse_args()

    period_s = args.interval if args.interval is not None else (1.0 / max(0.05, args.rate_hz))
    target_count = args.count
    if args.duration is not None:
        target_count = max(1, int(round(args.duration / period_s)))
    elif target_count is None:
        target_count = 20

    client = MF17AClient(host="192.168.1.2", source_ip=args.source_ip, timeout=2.0)
    markers = MarkerManager(interactive=args.interactive_markers, default_label=args.default_label)
    stop_flag = {"stop": False}

    def _handle_sig(signum, frame):
        stop_flag["stop"] = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    samples = []
    last_zte = {"ok": None, "latency_ms": None, "data": {}}
    last_eth = {}
    last_temps = {}
    t0 = time.monotonic()

    for idx in range(target_count):
        if stop_flag["stop"]:
            break
        loop_t0 = time.monotonic()
        t_rel = loop_t0 - t0
        if markers.poll_stdin(t_rel, idx):
            break

        ts = datetime.now(timezone.utc).isoformat()
        if idx % max(1, args.zte_every) == 0:
            last_zte = client.get_cmd(
                ["rssi", "rscp", "ecio", "lte_rsrp", "network_type", "modem_main_state"],
                multi_data=True,
            )

        w0 = parse_station_dump("wlan0")
        w1 = parse_station_dump("wlan1")

        if idx % max(1, args.slow_every) == 0:
            last_eth = read_ethtool_wlan1("wlan1")
            last_temps = read_hwmon_temps()

        zd = last_zte["data"]
        samples.append({
            "idx": idx,
            "timestamp_utc": ts,
            "t_rel_s": round(t_rel, 4),
            "label": markers.current_label(),
            "zte_polled": (idx % max(1, args.zte_every) == 0),
            "zte_ok": last_zte["ok"],
            "zte_latency_ms": last_zte["latency_ms"],
            "zte": {
                "rssi_dbm": _to_num(zd.get("rssi"), int),
                "rscp_dbm": _to_num(zd.get("rscp"), int),
                "ecio_db": _to_num(zd.get("ecio"), float),
                "lte_rsrp_dbm": _to_num(zd.get("lte_rsrp"), int),
                "network_type": zd.get("network_type"),
            },
            "wlan0": w0,
            "wlan1": w1,
            "wlan1_ethtool": dict(last_eth),
            "temps_c": dict(last_temps),
        })

        next_t = t0 + (idx + 1) * period_s
        sleep_s = next_t - time.monotonic()
        if idx + 1 < target_count and sleep_s > 0:
            time.sleep(sleep_s)

    summary = build_summary(samples, markers.events, args.campaign)
    payload = {
        "schema_version": "2.0",
        "config": {
            "target_rate_hz": round(1.0 / period_s, 3),
            "period_s": round(period_s, 4),
            "zte_every": args.zte_every,
            "slow_every": args.slow_every,
            "source_ip": args.source_ip,
            "excluded_sources": EXCLUDED_SOURCES,
        },
        "summary": summary,
        "events": markers.events,
        "samples": samples,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
