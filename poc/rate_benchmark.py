#!/usr/bin/env python3
"""Measure polling rate vs effective update frequency for each radio source."""

import argparse
import glob
import json
import os
import re
import statistics
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mf17a_probe import MF17AClient, _to_num


def parse_iw_station(iface):
    out = subprocess.run(["iw", "dev", iface, "station", "dump"], capture_output=True, text=True, timeout=2).stdout
    res = {"signal": None, "c0": None, "c1": None, "ack": None, "beacon_rx": None, "tx_dur": None, "rx_dur": None}
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("signal:"):
            m = re.search(r"signal:\s+(-?\d+)\s+\[([^\]]+)\]", s)
            if m:
                res["signal"] = int(m.group(1))
                ch = [int(x.strip()) for x in m.group(2).split(",")]
                res["c0"] = ch[0] if len(ch) > 0 else None
                res["c1"] = ch[1] if len(ch) > 1 else None
        elif s.startswith("last ack signal:"):
            res["ack"] = int(s.split(":")[1].strip().split()[0])
        elif s.startswith("beacon rx:"):
            res["beacon_rx"] = int(s.split(":")[1].strip())
        elif s.startswith("tx duration:"):
            res["tx_dur"] = int(s.split(":")[1].strip().split()[0])
        elif s.startswith("rx duration:"):
            res["rx_dur"] = int(s.split(":")[1].strip().split()[0])
    return res


def read_ethtool_subset(iface):
    out = subprocess.run(["ethtool", "-S", iface], capture_output=True, text=True, timeout=2).stdout
    res = {}
    for line in out.splitlines():
        s = line.strip()
        for k in ("rx_packets", "tx_packets", "v_tx_mode_vht", "tx_msdu_pack_1"):
            if s.startswith(k + ":"):
                res[k] = int(s.split(":")[1].strip())
    return res


def read_hwmon():
    res = {}
    for p in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            name = open(os.path.join(p, "name")).read().strip()
            if name in ("iwlwifi_1", "mt7925_phy1"):
                res[name] = int(open(os.path.join(p, "temp1_input")).read().strip())
        except OSError:
            pass
    return res


def analyze_series(records, keys):
    out = {}
    for k in keys:
        vals = [(r["t"], r["val"].get(k)) for r in records if r["val"].get(k) is not None]
        if not vals:
            out[k] = {"samples": 0, "changes": 0, "effective_hz": 0.0, "median_change_dt_s": None}
            continue
        change_times = []
        prev = vals[0][1]
        for t, v in vals[1:]:
            if v != prev:
                change_times.append(t)
                prev = v
        dur = vals[-1][0] - vals[0][0]
        dts = [b - a for a, b in zip(change_times, change_times[1:])]
        out[k] = {
            "samples": len(vals),
            "changes": len(change_times),
            "effective_hz": round(len(change_times) / dur, 3) if dur > 0 else 0.0,
            "median_change_dt_s": round(statistics.median(dts), 4) if dts else None,
        }
    return out


def bench_source(name, fn, keys, duration_s=6.0, target_period_s=0.04):
    records = []
    latencies_ms = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < duration_s:
        ts = time.monotonic()
        val = fn()
        te = time.monotonic()
        latencies_ms.append((te - ts) * 1000.0)
        records.append({"t": ts - t0, "val": val})
        rem = target_period_s - (te - ts)
        if rem > 0:
            time.sleep(rem)
    total_s = records[-1]["t"] - records[0]["t"] if len(records) > 1 else duration_s
    lats = sorted(latencies_ms)
    p95 = lats[min(len(lats) - 1, int(0.95 * len(lats)))]
    return {
        "source": name,
        "duration_s": round(total_s, 3),
        "polls": len(records),
        "achieved_poll_hz": round(len(records) / total_s, 2) if total_s > 0 else 0.0,
        "latency_ms": {
            "min": round(min(lats), 2),
            "median": round(statistics.median(lats), 2),
            "p95": round(p95, 2),
            "max": round(max(lats), 2),
        },
        "fields": analyze_series(records, keys),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=6.0)
    ap.add_argument("--source-ip", default="192.168.1.136")
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    zte = MF17AClient(host="192.168.1.2", source_ip=args.source_ip, timeout=2.0)

    def poll_zte():
        r = zte.get_cmd(["rssi", "rscp", "ecio"], multi_data=True)
        d = r["data"]
        return {
            "rssi": _to_num(d.get("rssi"), int),
            "rscp": _to_num(d.get("rscp"), int),
            "ecio": _to_num(d.get("ecio"), float),
        }

    results = [
        bench_source("iw_wlan0", lambda: parse_iw_station("wlan0"), ["signal", "c0", "c1", "beacon_rx"], args.duration, 0.04),
        bench_source("iw_wlan1", lambda: parse_iw_station("wlan1"), ["signal", "c0", "c1", "ack", "tx_dur", "rx_dur"], args.duration, 0.04),
        bench_source("ethtool_wlan1", lambda: read_ethtool_subset("wlan1"), ["rx_packets", "tx_packets", "v_tx_mode_vht"], args.duration, 0.04),
        bench_source("zte_mf17a", poll_zte, ["rssi", "rscp", "ecio"], args.duration, 0.05),
        bench_source("hwmon_thermal", read_hwmon, ["iwlwifi_1", "mt7925_phy1"], args.duration, 0.1),
    ]
    with open(args.output, "w") as fp:
        json.dump(results, fp, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
