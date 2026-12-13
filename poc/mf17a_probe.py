#!/usr/bin/env python3
"""Read-only diagnostic probe for ZTE MF17A (WebCube 4G+).

Queries only documented read endpoints (/goform/goform_get_cmd_process)
discovered in the device's own WebUI JavaScript layer. Supports binding to a
specific local source IP so overlapping LAN subnets (e.g. wlan0 vs wlan1)
can be queried without altering system default routes.
"""

import argparse
from datetime import datetime, timezone
import http.client
import json
import sys
import time
import urllib.parse

IDENT_PARAMS = [
    "model_name",
    "hardware_version",
    "wa_inner_version",
    "web_version",
    "imei",
    "BSSID",
    "lan_ipaddr",
    "lan_netmask",
    "LocalDomain",
    "SSID1",
    "loginfo",
    "user_mode",
]

CELLULAR_PARAMS = [
    "modem_main_state",
    "network_type",
    "ppp_status",
    "RadioOff",
    "rssi",
    "rscp",
    "ecio",
    "lte_rsrp",
    "signalbar",
    "wan_lte_ca",
    "bandWidth",
    "mdm_mcc",
    "mdm_mnc",
    "network_provider",
    "net_select",
    "net_select_mode",
    "roam_setting_option",
]

WIFI_PARAMS = [
    "SSID1",
    "BSSID",
    "wifi_band",
    "WirelessMode",
    "wifi_11n_cap",
    "Channel",
    "CountryCode",
    "NoForwarding",
    "HideSSID",
    "AuthMode",
    "EncrypType",
    "MAX_Access_num",
    "m_ssid_enable",
    "wifi_coverage",
    "wifi_sta_connection",
    "ap_station_mode",
    "sta_ip_status",
    "scan_finish",
]

COUNTER_PARAMS = [
    "realtime_tx_thrpt",
    "realtime_rx_thrpt",
    "realtime_tx_bytes",
    "realtime_rx_bytes",
    "realtime_time",
    "monthly_tx_bytes",
    "monthly_rx_bytes",
    "monthly_time",
    "date_month",
]

WIFI_BAND_MAP = {"a": "5GHz", "b": "2.4GHz"}
WIRELESS_MODE_MAP = {
    "0": "802.11 b only",
    "1": "802.11 g only",
    "2": "802.11 n only",
    "4": "802.11 b/g/n (2.4G) or a/n (5G)",
    "5": "802.11 a only",
    "6": "802.11 a/n/ac",
}
BANDWIDTH_MAP_5G = {"0": "20MHz", "1": "20/40MHz", "4": "20/40/80MHz"}
BANDWIDTH_MAP_2G = {"0": "20MHz", "1": "20/40MHz", "2": "40MHz"}


def _to_num(value, cast):
    if value is None or value == "":
        return None
    try:
        return cast(value)
    except (ValueError, TypeError):
        return None


def _clean_str(value):
    if value is None:
        return None
    text = str(value).strip()
    return text if text != "" else None


class MF17AClient:
    """Strictly read-only HTTP client for ZTE MF17A GoAhead Webs API."""

    def __init__(self, host="192.168.1.2", port=80, source_ip=None, timeout=3.0):
        self.host = host
        self.port = port
        self.source_ip = source_ip
        self.timeout = timeout

    def get_cmd(self, cmds, multi_data=True):
        """Query /goform/goform_get_cmd_process with GET and parse JSON."""
        cmd_str = ",".join(cmds) if isinstance(cmds, (list, tuple)) else str(cmds)
        params = {"isTest": "false", "cmd": cmd_str}
        if multi_data:
            params["multi_data"] = "1"
        path = "/goform/goform_get_cmd_process?" + urllib.parse.urlencode(params)
        headers = {
            "Referer": f"http://{self.host}/html/index.html",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Connection": "close",
        }

        kwargs = {"timeout": self.timeout}
        if self.source_ip:
            kwargs["source_address"] = (self.source_ip, 0)

        conn = None
        t0 = time.monotonic()
        try:
            conn = http.client.HTTPConnection(self.host, self.port, **kwargs)
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
            if resp.status != 200:
                return {
                    "ok": False,
                    "status": resp.status,
                    "latency_ms": elapsed_ms,
                    "error": f"HTTP {resp.status}",
                    "data": {},
                }
            data = json.loads(raw)
            if not isinstance(data, dict):
                return {
                    "ok": False,
                    "status": resp.status,
                    "latency_ms": elapsed_ms,
                    "error": "Unexpected non-object JSON payload",
                    "data": {},
                }
            return {
                "ok": True,
                "status": resp.status,
                "latency_ms": elapsed_ms,
                "error": None,
                "data": data,
            }
        except (TimeoutError, OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
            return {
                "ok": False,
                "status": None,
                "latency_ms": elapsed_ms,
                "error": f"{type(exc).__name__}: {exc}",
                "data": {},
            }
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass

    def identify(self):
        """Identify device model, hardware/firmware versions, and session mode."""
        res = self.get_cmd(IDENT_PARAMS, multi_data=True)
        d = res["data"]
        imei = _clean_str(d.get("imei"))
        masked_imei = (imei[:8] + "******" + imei[-1]) if imei and len(imei) >= 10 else imei
        return {
            "ok": res["ok"],
            "error": res["error"],
            "latency_ms": res["latency_ms"],
            "is_mf17a": d.get("model_name") == "MF17A",
            "model_name": _clean_str(d.get("model_name")),
            "hardware_version": _clean_str(d.get("hardware_version")),
            "firmware_version": _clean_str(d.get("wa_inner_version")),
            "webui_version": _clean_str(d.get("web_version")),
            "imei_masked": masked_imei,
            "bssid": _clean_str(d.get("BSSID")),
            "ssid": _clean_str(d.get("SSID1")),
            "lan_ipaddr": _clean_str(d.get("lan_ipaddr")),
            "lan_netmask": _clean_str(d.get("lan_netmask")),
            "local_domain": _clean_str(d.get("LocalDomain")),
            "loginfo": _clean_str(d.get("loginfo")),
            "user_mode": _clean_str(d.get("user_mode")),
        }

    def probe_capabilities(self):
        """Classify WebUI read parameters into populated vs empty/unavailable."""
        all_scalar = sorted(set(CELLULAR_PARAMS + WIFI_PARAMS + COUNTER_PARAMS))
        populated = []
        empty = []
        missing = []
        errors = []

        for i in range(0, len(all_scalar), 20):
            batch = all_scalar[i : i + 20]
            res = self.get_cmd(batch, multi_data=True)
            if not res["ok"]:
                errors.append({"batch": batch, "error": res["error"]})
                continue
            for k in batch:
                if k not in res["data"]:
                    missing.append(k)
                elif _clean_str(res["data"][k]) is None:
                    empty.append(k)
                else:
                    populated.append(k)

        # station_list requires multi_data omitted (returns "" under multi_data=1)
        st_res = self.get_cmd("station_list", multi_data=False)
        station_supported = st_res["ok"] and isinstance(st_res["data"].get("station_list"), list)
        if station_supported:
            populated.append("station_list")
        elif not st_res["ok"]:
            errors.append({"batch": ["station_list"], "error": st_res["error"]})
        else:
            empty.append("station_list")

        return {
            "populated_params": sorted(populated),
            "empty_params": sorted(empty),
            "missing_params": sorted(missing),
            "errors": errors,
        }

    def sample(self):
        """Acquire one normalized read-only telemetry snapshot."""
        ts = datetime.now(timezone.utc).isoformat()
        cell_res = self.get_cmd(CELLULAR_PARAMS, multi_data=True)
        wifi_res = self.get_cmd(WIFI_PARAMS, multi_data=True)
        cnt_res = self.get_cmd(COUNTER_PARAMS, multi_data=True)
        sta_res = self.get_cmd("station_list", multi_data=False)

        c = cell_res["data"]
        w = wifi_res["data"]
        n = cnt_res["data"]
        stations_raw = sta_res["data"].get("station_list")
        stations = stations_raw if isinstance(stations_raw, list) else []

        band_code = _clean_str(w.get("wifi_band"))
        bw_map = BANDWIDTH_MAP_5G if band_code == "a" else BANDWIDTH_MAP_2G
        bw_code = _clean_str(w.get("wifi_11n_cap"))
        mode_code = _clean_str(w.get("WirelessMode"))

        errors = [
            {"group": grp, "error": r["error"]}
            for grp, r in (
                ("cellular", cell_res),
                ("wifi", wifi_res),
                ("counters", cnt_res),
                ("station_list", sta_res),
            )
            if not r["ok"]
        ]

        return {
            "timestamp_utc": ts,
            "ok": len(errors) == 0,
            "errors": errors,
            "latencies_ms": {
                "cellular": cell_res["latency_ms"],
                "wifi": wifi_res["latency_ms"],
                "counters": cnt_res["latency_ms"],
                "station_list": sta_res["latency_ms"],
            },
            "cellular": {
                "modem_main_state": _clean_str(c.get("modem_main_state")),
                "network_type": _clean_str(c.get("network_type")),
                "ppp_status": _clean_str(c.get("ppp_status")),
                "radio_off_flag": _to_num(c.get("RadioOff"), int),
                "rssi_dbm": _to_num(c.get("rssi"), int),
                "rscp_dbm": _to_num(c.get("rscp"), int),
                "ecio_db": _to_num(c.get("ecio"), float),
                "lte_rsrp_dbm": _to_num(c.get("lte_rsrp"), int),
                "signalbar": _to_num(c.get("signalbar"), int),
                "wan_lte_ca": _clean_str(c.get("wan_lte_ca")),
                "bandwidth": _clean_str(c.get("bandWidth")),
                "mcc": _clean_str(c.get("mdm_mcc")),
                "mnc": _clean_str(c.get("mdm_mnc")),
                "network_provider": _clean_str(c.get("network_provider")),
                "net_select": _clean_str(c.get("net_select")),
                "net_select_mode": _clean_str(c.get("net_select_mode")),
            },
            "wifi": {
                "ssid": _clean_str(w.get("SSID1")),
                "bssid": _clean_str(w.get("BSSID")),
                "band_code": band_code,
                "band_label": WIFI_BAND_MAP.get(band_code, band_code),
                "wireless_mode_code": mode_code,
                "wireless_mode_label": WIRELESS_MODE_MAP.get(mode_code, mode_code),
                "bandwidth_code": bw_code,
                "bandwidth_label": bw_map.get(bw_code, bw_code),
                "channel_config": _clean_str(w.get("Channel")),
                "country_code": _clean_str(w.get("CountryCode")),
                "ap_isolation": _to_num(w.get("NoForwarding"), int),
                "hide_ssid": _to_num(w.get("HideSSID"), int),
                "auth_mode": _clean_str(w.get("AuthMode")),
                "encrypt_type": _clean_str(w.get("EncrypType")),
                "max_stations": _to_num(w.get("MAX_Access_num"), int),
                "multi_ssid_enabled": _to_num(w.get("m_ssid_enable"), int),
                "wifi_coverage": _clean_str(w.get("wifi_coverage")),
                "extender_enabled": _to_num(w.get("wifi_sta_connection"), int),
                "extender_status": _clean_str(w.get("sta_ip_status")),
                "extender_scan_finish": _to_num(w.get("scan_finish"), int),
                "connected_station_count": len(stations),
                "connected_stations": [
                    {
                        "mac": s.get("mac_addr"),
                        "hostname": s.get("hostname"),
                        "ip": s.get("ip_addr"),
                        "ssid_index": s.get("ssid_index"),
                        "connected_seconds": _to_num(s.get("time"), int),
                    }
                    for s in stations
                ],
            },
            "counters": {
                "monthly_tx_bytes": _to_num(n.get("monthly_tx_bytes"), int),
                "monthly_rx_bytes": _to_num(n.get("monthly_rx_bytes"), int),
                "monthly_time_seconds": _to_num(n.get("monthly_time"), int),
                "date_month": _clean_str(n.get("date_month")),
            },
        }


def format_prometheus(ident, sample):
    """Render the latest snapshot as Prometheus text exposition format."""
    model = (ident.get("model_name") or "unknown").replace('"', '\\"')
    fw = (ident.get("firmware_version") or "unknown").replace('"', '\\"')
    net_type = (sample["cellular"].get("network_type") or "unknown").replace('"', '\\"')
    sim_state = (sample["cellular"].get("modem_main_state") or "unknown").replace('"', '\\"')
    labels = f'model="{model}",firmware="{fw}"'

    lines = [
        "# HELP mf17a_scrape_success Whether all read-only diagnostic groups succeeded (1=ok, 0=error).",
        "# TYPE mf17a_scrape_success gauge",
        f"mf17a_scrape_success{{{labels}}} {1 if sample['ok'] else 0}",
        "# HELP mf17a_modem_info Static modem/network state info metric.",
        "# TYPE mf17a_modem_info gauge",
        f'mf17a_modem_info{{{labels},network_type="{net_type}",sim_state="{sim_state}"}} 1',
    ]

    numeric_metrics = [
        ("mf17a_cellular_rssi_dbm", "Cellular RSSI in dBm reported by MF17A.", sample["cellular"]["rssi_dbm"]),
        ("mf17a_cellular_rscp_dbm", "Cellular RSCP in dBm reported by MF17A.", sample["cellular"]["rscp_dbm"]),
        ("mf17a_cellular_ecio_db", "Cellular Ec/Io in dB reported by MF17A.", sample["cellular"]["ecio_db"]),
        ("mf17a_cellular_lte_rsrp_dbm", "LTE RSRP in dBm (omitted when unavailable).", sample["cellular"]["lte_rsrp_dbm"]),
        ("mf17a_wifi_connected_stations", "Number of associated Wi-Fi clients.", sample["wifi"]["connected_station_count"]),
        ("mf17a_monthly_tx_bytes_total", "Cumulative monthly TX bytes counter.", sample["counters"]["monthly_tx_bytes"]),
        ("mf17a_monthly_rx_bytes_total", "Cumulative monthly RX bytes counter.", sample["counters"]["monthly_rx_bytes"]),
    ]
    for name, help_text, val in numeric_metrics:
        if val is None:
            continue
        mtype = "counter" if name.endswith("_total") else "gauge"
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {mtype}")
        lines.append(f"{name}{{{labels}}} {val}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="Read-only ZTE MF17A RF & device telemetry probe.")
    parser.add_argument("--host", default="192.168.1.2", help="MF17A IP address (default: 192.168.1.2)")
    parser.add_argument("--port", type=int, default=80, help="HTTP port (default: 80)")
    parser.add_argument("--source-ip", default=None, help="Local interface IP to bind (e.g. wlan1 IP for overlapping subnets)")
    parser.add_argument("--timeout", type=float, default=3.0, help="HTTP timeout in seconds (default: 3.0)")
    parser.add_argument("--count", type=int, default=1, help="Number of telemetry samples to collect (default: 1)")
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between samples (default: 2.0)")
    parser.add_argument("--probe-caps", action="store_true", help="Run full capability classification")
    parser.add_argument("--output", default=None, help="Path to write JSON report")
    parser.add_argument("--prom-out", default=None, help="Optional path to write Prometheus text metrics for latest sample")
    args = parser.parse_args()

    client = MF17AClient(host=args.host, port=args.port, source_ip=args.source_ip, timeout=args.timeout)
    ident = client.identify()
    caps = client.probe_capabilities() if args.probe_caps else None

    samples = []
    for i in range(max(1, args.count)):
        samples.append(client.sample())
        if i + 1 < args.count:
            time.sleep(args.interval)

    report = {
        "schema_version": "1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "target": {"host": args.host, "port": args.port, "source_ip": args.source_ip},
        "device": ident,
        "capabilities": caps,
        "samples": samples,
    }

    json_text = json.dumps(report, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fp:
            fp.write(json_text + "\n")
    else:
        print(json_text)

    if args.prom_out and samples:
        with open(args.prom_out, "w", encoding="utf-8") as fp:
            fp.write(format_prometheus(ident, samples[-1]))

    return 0 if ident["ok"] and all(s["ok"] for s in samples) else 1


if __name__ == "__main__":
    sys.exit(main())
