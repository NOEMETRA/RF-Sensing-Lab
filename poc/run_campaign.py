#!/usr/bin/env python3
"""Repeatable operator-guided campaign runner for controlled RF perturbation trials."""

import argparse
from datetime import datetime, timezone
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mf17a_probe import MF17AClient, _to_num
from multi_radio_sync import (
    EXCLUDED_SOURCES,
    build_summary,
    parse_station_dump,
    read_ethtool_wlan1,
    read_hwmon_temps,
)


def main():
    ap = argparse.ArgumentParser(description="Execute guided controlled RF perturbation campaign.")
    ap.add_argument("--protocol", default=os.path.join(os.path.dirname(__file__), "..", "campaigns", "controlled_protocol.json"))
    ap.add_argument("--campaign-name", default="guided_trial_1")
    ap.add_argument("--source-ip", default="192.168.1.136")
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    proto = json.load(open(args.protocol))
    rate_hz = float(proto.get("rate_hz", 5.0))
    period_s = 1.0 / rate_hz
    total_s = float(proto["total_duration_s"])
    segments = proto["segments"]
    count = max(1, int(round(total_s * rate_hz)))

    client = MF17AClient(host="192.168.1.2", source_ip=args.source_ip, timeout=2.0)
    samples = []
    events = []
    last_seg_key = None
    last_eth = {}
    last_temps = {}
    t0 = time.monotonic()

    print(f"[CAMPAIGN] {args.campaign_name} | protocol={proto['name']} | {total_s}s @ {rate_hz} Hz", file=sys.stderr)
    for idx in range(count):
        loop_t0 = time.monotonic()
        t_rel = loop_t0 - t0
        ts = datetime.now(timezone.utc).isoformat()

        cur_label = "unperturbed"
        cur_seg = None
        for seg in segments:
            if seg["start_s"] <= t_rel < seg["end_s"]:
                cur_label = seg["label"]
                cur_seg = seg
                break

        seg_key = (cur_seg["start_s"], cur_label) if cur_seg else (None, cur_label)
        if seg_key != last_seg_key:
            if last_seg_key is not None and last_seg_key[1] != "unperturbed":
                events.append({"timestamp_utc": ts, "t_rel_s": round(t_rel, 3), "sample_idx": idx, "action": "end", "label": last_seg_key[1]})
            if cur_label != "unperturbed":
                events.append({"timestamp_utc": ts, "t_rel_s": round(t_rel, 3), "sample_idx": idx, "action": "start", "label": cur_label})
            instr = cur_seg["instruction"] if cur_seg else ""
            print(f"\n[CUE t={t_rel:5.1f}s] >>> {cur_label.upper()} <<<  {instr}", file=sys.stderr, flush=True)
            last_seg_key = seg_key

        zr = client.get_cmd(["rssi", "rscp", "ecio", "lte_rsrp", "network_type", "modem_main_state"], multi_data=True)
        w0 = parse_station_dump("wlan0")
        w1 = parse_station_dump("wlan1")
        if idx % 5 == 0:
            last_eth = read_ethtool_wlan1("wlan1")
            last_temps = read_hwmon_temps()

        zd = zr["data"]
        samples.append({
            "idx": idx,
            "timestamp_utc": ts,
            "t_rel_s": round(t_rel, 4),
            "label": cur_label,
            "zte_polled": True,
            "zte_ok": zr["ok"],
            "zte_latency_ms": zr["latency_ms"],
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

        sleep_s = (t0 + (idx + 1) * period_s) - time.monotonic()
        if idx + 1 < count and sleep_s > 0:
            time.sleep(sleep_s)

    if last_seg_key is not None and last_seg_key[1] != "unperturbed":
        events.append({"timestamp_utc": datetime.now(timezone.utc).isoformat(), "t_rel_s": round(time.monotonic() - t0, 3), "sample_idx": len(samples) - 1, "action": "end", "label": last_seg_key[1]})

    summary = build_summary(samples, events, args.campaign_name)
    payload = {
        "schema_version": "2.0",
        "protocol": proto["name"],
        "config": {"target_rate_hz": rate_hz, "source_ip": args.source_ip, "excluded_sources": EXCLUDED_SOURCES},
        "summary": summary,
        "events": events,
        "samples": samples,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
