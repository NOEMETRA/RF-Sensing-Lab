#!/usr/bin/env python3
"""Interactive two- or three-condition RF sensing validation procedure.

Supports:
  --mode ABC (default): STATIC_EMPTY (A), DYNAMIC_MOVEMENT (B), STATIC_OCCUPIED (C)
  --order ABC | CBA: normal or reverse temporal order to control for drift
  --mode AB: legacy 2-condition STATIC_EMPTY + DYNAMIC_MOVEMENT
"""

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
from compare_ab import compare_datasets, plot_comparative
from validate_blind import plot_three_conditions, validate_campaign

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TRAIN_REF = os.path.join(REPO_ROOT, "evidence", "campaigns", "run1", "static_empty.json")

CONDITION_META = {
    "STATIC_EMPTY": {
        "code": "A",
        "filename": "static_empty.json",
        "prompt": (
            "CONDIZIONE A - STATIC_EMPTY (stanza vuota, 60 s)\n"
            "Dopo la conferma avrai 15 secondi per uscire dalla stanza."
        ),
    },
    "DYNAMIC_MOVEMENT": {
        "code": "B",
        "filename": "dynamic_movement.json",
        "prompt": (
            "CONDIZIONE B - DYNAMIC_MOVEMENT (movimento normale nella stanza, 60 s)\n"
            "Rientra nella stanza. Dopo la conferma avrai 15 secondi prima di iniziare a camminare normalmente per 60 s."
        ),
    },
    "STATIC_OCCUPIED": {
        "code": "C",
        "filename": "static_occupied.json",
        "prompt": (
            "CONDIZIONE C - STATIC_OCCUPIED (operatore seduto immobile, 60 s)\n"
            "Siediti nella stanza e resta il piu possibile immobile.\n"
            "Dopo la conferma avrai 15 secondi per sistemarti prima dei 60 s di acquisizione."
        ),
    },
}


def countdown(seconds, phase_label):
    for rem in range(seconds, 0, -1):
        print(f"[{phase_label}] Avvio acquisizione tra {rem:2d} s...", flush=True)
        time.sleep(1.0)
    print(f"\a[{phase_label}] ACQUISIZIONE IN CORSO (60 s @ 5 Hz)...", flush=True)


def acquire_phase(label, duration_s, rate_hz, source_ip, campaign_name):
    period_s = 1.0 / rate_hz
    count = max(1, int(round(duration_s * rate_hz)))
    client = MF17AClient(host="192.168.1.2", source_ip=source_ip, timeout=2.0)

    samples = []
    last_eth = {}
    last_temps = {}
    t0 = time.monotonic()

    for idx in range(count):
        loop_t0 = time.monotonic()
        t_rel = loop_t0 - t0
        ts = datetime.now(timezone.utc).isoformat()

        zr = client.get_cmd(
            ["rssi", "rscp", "ecio", "lte_rsrp", "network_type", "modem_main_state"],
            multi_data=True,
        )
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
            "label": label,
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

        if (idx + 1) % 50 == 0:
            print(f"[{label}] {idx + 1}/{count} campioni ({t_rel:.1f} s)...", flush=True)

        sleep_s = (t0 + (idx + 1) * period_s) - time.monotonic()
        if idx + 1 < count and sleep_s > 0:
            time.sleep(sleep_s)

    print(f"\a[{label}] ACQUISIZIONE COMPLETATA ({len(samples)} campioni).", flush=True)
    summary = build_summary(samples, [], campaign_name)
    return {
        "schema_version": "2.0",
        "condition_label": label,
        "config": {
            "target_rate_hz": rate_hz,
            "period_s": period_s,
            "duration_s": duration_s,
            "source_ip": source_ip,
            "excluded_sources": EXCLUDED_SOURCES,
        },
        "summary": summary,
        "events": [],
        "samples": samples,
    }


def wait_confirmation(prompt_text):
    print("\n" + "=" * 72, flush=True)
    print(prompt_text, flush=True)
    print("Premi INVIO per confermare e avviare il conto alla rovescia...", flush=True)
    sys.stdin.readline()


def main():
    ap = argparse.ArgumentParser(description="Interactive 2- or 3-condition RF sensing procedure.")
    ap.add_argument("--run-id", default="run2", help="Campaign identifier (e.g. run2, run3)")
    ap.add_argument("--mode", choices=("ABC", "AB"), default="ABC")
    ap.add_argument("--order", choices=("ABC", "CBA"), default="ABC", help="Condition sequence (ABC or reverse CBA)")
    ap.add_argument("--out-dir", default=os.path.join(REPO_ROOT, "evidence", "campaigns"))
    ap.add_argument("--train-ref", default=DEFAULT_TRAIN_REF, help="Reference STATIC_EMPTY JSON for blind calibration (never recalibrated)")
    ap.add_argument("--rate-hz", type=float, default=5.0)
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--countdown", type=int, default=15)
    ap.add_argument("--source-ip", default="192.168.1.136")
    ap.add_argument("--stage", choices=("all", "A", "B", "C", "analyze"), default="all")
    ap.add_argument("--auto-confirm", action="store_true")
    args = ap.parse_args()

    run_dir = os.path.join(args.out_dir, args.run_id)
    os.makedirs(run_dir, exist_ok=True)

    if args.mode == "AB":
        seq = ["STATIC_EMPTY", "DYNAMIC_MOVEMENT"]
    elif args.order == "CBA":
        seq = ["STATIC_OCCUPIED", "DYNAMIC_MOVEMENT", "STATIC_EMPTY"]
    else:
        seq = ["STATIC_EMPTY", "DYNAMIC_MOVEMENT", "STATIC_OCCUPIED"]

    print(
        f"=== PROCEDURA SPERIMENTALE RF SENSING ({args.run_id} | ordine={args.order if args.mode=='ABC' else 'AB'}) ===\n"
        f"Sequenza: {' -> '.join(seq)}\n"
        f"Frequenza: {args.rate_hz} Hz | Durata per fase: {args.duration} s | Countdown: {args.countdown} s\n"
        f"Sorgenti attive: wlan0 (Intel 8260), wlan1 (MT7925U + ethtool), ZTE MF17A ({args.source_ip} -> 192.168.1.2 - salvato nel dataset, escluso dai rilevatori rapidi), hwmon\n"
        f"Calibrazione cieca di riferimento: {args.train_ref}\n"
        f"Directory output: {run_dir}\n"
        "VINCOLO: mantieni invariati posizione dispositivi, canali radio, porta, probing e frequenza.",
        flush=True,
    )

    for cname in seq:
        meta = CONDITION_META[cname]
        if args.stage not in ("all", meta["code"]):
            continue
        if not args.auto_confirm:
            wait_confirmation(meta["prompt"])
        countdown(args.countdown, cname)
        data = acquire_phase(cname, args.duration, args.rate_hz, args.source_ip, f"{args.run_id}_{cname.lower()}")
        out_path = os.path.join(run_dir, meta["filename"])
        with open(out_path, "w", encoding="utf-8") as fp:
            json.dump(data, fp, indent=2)
        print(f"[SALVATO] {cname} -> {out_path}", flush=True)

    cond_map = {}
    for cname, meta in CONDITION_META.items():
        p = os.path.join(run_dir, meta["filename"])
        if os.path.exists(p):
            cond_map[cname] = json.load(open(p))["samples"]

    if "STATIC_EMPTY" in cond_map and "DYNAMIC_MOVEMENT" in cond_map and args.mode == "AB":
        report = compare_datasets(cond_map["STATIC_EMPTY"], cond_map["DYNAMIC_MOVEMENT"], window=10)
        json.dump(report, open(os.path.join(run_dir, "comparison.json"), "w"), indent=2)
        plot_comparative(cond_map["STATIC_EMPTY"], cond_map["DYNAMIC_MOVEMENT"], os.path.join(run_dir, "comparison.png"), window=10, title_prefix=f"ZTE MF17A + X260 ({args.run_id})")

    if len(cond_map) >= 2 and os.path.exists(args.train_ref):
        train_samples = json.load(open(args.train_ref))["samples"]
        order_tuple = tuple(c for c in seq if c in cond_map)
        extra = {}
        for bp in (
            os.path.join(REPO_ROOT, "evidence", "baseline_train_60s.json"),
            os.path.join(REPO_ROOT, "evidence", "baseline_val_60s.json"),
        ):
            if os.path.exists(bp):
                d = json.load(open(bp))
                extra[d.get("summary", {}).get("campaign") or os.path.basename(bp)] = d["samples"]

        blind_report = validate_campaign(train_samples, cond_map, order_tuple, extra_static_baselines=extra, window=10)
        out_json = os.path.join(run_dir, "blind_validation.json")
        out_png = os.path.join(run_dir, "comparison_abc.png")
        with open(out_json, "w", encoding="utf-8") as fp:
            json.dump(blind_report, fp, indent=2)
        plot_three_conditions(train_samples, cond_map, out_png, order=order_tuple, window=10, title_prefix=f"Blind Validation ({args.run_id})")
        print(f"[SALVATO] Validazione cieca JSON -> {out_json}", flush=True)
        print(f"[SALVATO] Grafico comparativo PNG -> {out_png}", flush=True)


if __name__ == "__main__":
    main()
