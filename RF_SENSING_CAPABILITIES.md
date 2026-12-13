# Valutazione Sperimentale delle Capacità RF & Diagnostiche (Hardware Reale)

**Data:** 2026-12-12  
**Perimetro reale del banco:**  
1. **ThinkPad X260** — Kali Linux `7.2.15+kali-amd64` (`#1 SMP PREEMPT_DYNAMIC Kali 7.2.15-1kali1`)  
2. **Radio interna (`wlan0` / `phy0`)** — `Intel Corporation Wireless 8260 [8086:24f3]`, driver `iwlwifi` / `iwlmvm`, firmware `36.c8e8e144.0 8000C-36.ucode`  
3. **Adattatore USB (`wlan1` / `phy1`)** — **NETGEAR Nighthawk A8500** (`0846:9050`, etichettato `A6200` solo nel database `usb.ids`), chipset reale **MediaTek MT7925U / Filogic 360**, driver `mt7925u` (`mt76`), firmware `____000000-20260813113118`  
4. **Router/Modem (`192.168.1.2` su `wlan1`)** — **ZTE MF17A (WebCube 4G+)**, `BD_WINDTREITMF17AV1.0.0B10`, privo di SIM  

---

## 1. RF Sensing tramite Wi-Fi e Channel State Information (CSI)

| Capacità | Stato su Intel 8260 (`wlan0`) | Stato su MT7925U (`wlan1`) | Stato su ZTE MF17A |
|---|---|---|---|
| **CSI grezza per sottoportante** | **Non disponibile** in mainline/Kali `7.2.15`: `iwlwifi`/`iwlmvm` non espone moduli CSI per `8000C` (`8260AC`); né `Linux-80211n-csitool` (IWL5300) né `PicoScenes` (IWL5300/AX200/AX210/BE200) supportano la 8260 | **Non disponibile out-of-the-box** nel driver `mt7925u` di `7.2.15`: nessun interfaccia CSI o FFT/spectral scan esposta da `modinfo` o `nl80211`. *Teorico/sperimentale:* in `netgear-a8500-research` è stato rilevato un percorso upstream indiretto basato su snapshot I/Q del firmware MT7925, non verificato né abilitato sul kernel attivo | **Non disponibile** (nessun accesso shell/driver) |
| **RSSI per antenna / catena MIMO (2×2)** | **Dimostrato** via `iw station dump`: `signal: [chain0, chain1]` e `signal avg` (`n=14/20` su chain1 quando NSS=1) | **Dimostrato** via `iw station dump` (`signal: [chain0, chain1]`, `last/avg ack signal`) e **per singolo frame** via Radiotap in monitor USB `Kismet 2026-10-R1` (già dimostrato in `netgear-a8500-research`) | Solo configurazione/conteggio client (`station_list`) |
| **Airtime / Rate / MCS / NSS** | **Dimostrato** (`tx/rx bitrate`, MCS, VHT-NSS, `tx retries`, `beacon rx`, `rx drop misc`); `tx/rx duration` a `0 us` su `iwlmvm` | **Dimostrato** (`tx/rx duration` in `µs`, `last_ack_signal`, oltre 50 contatori `ethtool -S`: `v_tx_bw_*`, `v_tx_mcs_*`, `v_tx_nss_*`, `tx_beamformer_*`, `tx_ampdu_len:*`) | Non esposto |
| **Beamforming Feedback (VHT/HE)** | Non esposto nei contatori `ethtool -S` | **Contatori esposti** in `ethtool -S` (`tx_beamformer_ppdu_iBF/eBF`, `tx_beamformer_rx_feedback_vht/he/ht`), attualmente a `0` su traffico idle; in monitor mode i frame Action VHT Compressed Beamforming (se scambiati da un AP/STA con sounding attivo) viaggiano in chiaro (`MFP: no`) | Supporta VHT 80 MHz 2×2; sounding eBF non osservato a riposo |
| **Monitor mode & Packet Injection** | Dichiarato in `iw phy0 info` (`monitor`, `TX status socket option`) | **Dimostrato** in `netgear-a8500-research` (`Kismet 2026-10-R1` via `usbfs`: 2.300 frame in 180 s con Radiotap RSSI dual-chain e TSFT 32-bit `µs`) | Non applicabile |

---

## 2. Diagnostica hardware esposta dal kernel Linux `7.2.15+kali-amd64`

* **`iw phy0 info` (`Intel 8260`):**
  * Antenne disponibili/configurate: `TX 0x3 RX 0x3` (2×2 MIMO), bande 2.4 e 5 GHz (inclusi canali DFS `52–64`, `100–144` con `radar detection`).
  * Feature estese: `RRM` (802.11k), `BSS_PARENT_TSF`, `PROT_RANGE_NEGO_AND_MEASURE`, `SCAN_START_TIME`, `SCAN_FREQ_KHZ`.
  * `ethtool -S wlan0`: pacchetti/byte, `tx_retries`, `rx_duplicates`, `rx_fragments`, `rx_dropped`, `txrate`, `rxrate`, `signal`; `noise` e `ch_time*` non popolati (`-1` unsigned).
  * Termica `hwmon7` (`iwlwifi_1`): lettura live in milligradi Celsius (`37.0–43.0 °C` durante il test).
* **`iw phy1 info` (`MediaTek MT7925U`):**
  * Antenne disponibili/configurate: `TX 0x3 RX 0x3` (2×2 MIMO), bande 2.4 / 5 / 6 GHz (`HT/VHT/HE/EHT` fino a 160 MHz in 5/6 GHz, 4096-QAM, `RRM`, `SET_SCAN_DWELL`, `ACK_SIGNAL_SUPPORT`, `AIRTIME_FAIRNESS`, `AQL`, `active monitor`).
  * `ethtool -S wlan1`: istogramma `tx_ampdu_len`, `tx_msdu_pack_1..8`, `v_tx_mode_*` (CCK/OFDM/HT/VHT/HE/EHT), `v_tx_bw_20..320`, `v_tx_mcs_0..13`, `v_tx_nss_1..4`, `tx_beamformer_*`, statistiche ring RX.
  * Termica `hwmon8` (`mt7925_phy1`): lettura MCU live (`43.0 °C`, risoluzione `1 °C`).
* **Anomalia verificata su `iw dev wlan1 survey dump`:**
  * Sul canale operativo `5180 MHz` (Ch 36), `survey dump` restituisce `0 ms`.
  * Contemporaneamente, sotto la voce **`5955 MHz`** (primo canale 6 GHz), i contatori incrementano in tempo reale (`+19.001 ms` di `active_ms` in `19.007 s` reali, `+10 ms` `rx_ms`, `+32 ms` `tx_ms`), mentre `busy_ms` incrementa di `+1.901.564` (anomalia di scala ~100× rispetto ad `active_ms`). Ciò conferma sperimentalmente su `7.2.15` il bug di attribuzione contesto canale noto a monte (risolto in kernel `7.3.6`, commit `68342a7bd7e5`).
* **Permessi `debugfs`:** `/sys/kernel/debug` è `drwx------ root:root`, non accessibile senza privilegi elevati.

---

## 3. Esperimento sincronizzato multi-radio (`20 s @ 1 Hz`)

Script: [multi_radio_sync.py](poc/multi_radio_sync.py)  
Dataset grezzo e riepilogo: [multi_radio_sync_20s.json](evidence/multi_radio_sync_20s.json)

| Sottosistema / Metrica | Campioni | Min / Max | Media | Dev. Std (`σ`) | Osservazione sperimentale |
|---|---:|---|---:|---:|---|
| `wlan0` (`Intel 8260`, Ch 44) `signal` | 20 | `-54 / -46 dBm` | `-48.85` | `2.197 dB` | `beacon_rx` `+180` in `19.01 s`, `tx_retries` `+37` |
| `wlan0` `chain0` / `chain1` | 20 / 14 | `-54..-49` / `-55..-46` | `-50.5` / `-48.86` | `1.25` / `3.18` | Sbilanciamento `c0−c1` da `-5` a `+5 dB` (`r = 0.1536`, decorrelazione multipath) |
| `wlan1` (`MT7925U`, Ch 36) `signal` | 20 | `-56 / -52 dBm` | `-54.15` | `0.963 dB` | Airtime misurato: `tx_duration +84.5 ms`, `rx_duration +50.0 ms`, `tx_retries 0` |
| `wlan1` `chain0` / `chain1` | 20 / 20 | `-57..-53` / `-64..-57` | `-54.75` / `-60.70` | `0.94` / `1.74` | Asimmetria sistematica `c0−c1 = +5.95 dB` (`+3..+9 dB`, `r = 0.1988`) |
| `wlan1` `last_ack_signal` | 20 | `-60 / -49 dBm` | `-53.90` | `3.562 dB` | Correlazione downlink vs uplink ACK `r = 0.4124` |
| `ZTE MF17A` `rssi` (cellulare) | 20 | `-79 / -77 dBm` | `-77.55` | `0.589 dB` | Latenza API HTTP `15.13–26.41 ms` |
| `ZTE MF17A` `rscp` / `ecio` | 20 / 20 | `-76..-75` / `2.5..3.0` | `-75.05` / `2.75` | `0.22` / `0.25` | Correlazione `rssi vs rscp`: `r = 0.5643` |
| Correlazione Wi-Fi 5G ↔ Cellulare | 20 | — | — | — | `wlan1_sig vs zte_rssi: r = 0.295` (propagazione indipendente in statico) |

---

## 4. Applicazioni scientifiche e sperimentali concrete (senza hardware aggiuntivo)

1. **Sensing ambientale tramite diversità MIMO dual-chain (non-CSI):**
   * L'imbalance istantaneo tra catene ($\Delta_{0,1} = \text{RSSI}_0 - \text{RSSI}_1$) su due link 5 GHz indipendenti (`wlan0` su Ch 44 e `wlan1` su Ch 36, o `wlan1` in Radiotap per-frame) varia di diversi dB per multipath e movimento umano/ostacoli, pur senza accesso alle sottoportanti OFDM.
2. **Misure controllate multi-nodo con i dispositivi già presenti:**
   * Generazione traffico controllato tra **ThinkPad X260** (`wlan0` / `wlan1`), **ZTE MF17A** (AP 2.4/5 GHz), **TP-Link** e i nodi Vincula (**ASUS TUF**, **Lenovo**), usando `wlan1` in monitor USB `usbfs` (`Kismet`) per catturare per-frame RSSI dual-chain, retry rate, MCS adaptation, airtime e offset di clock (`TSFT 32-bit µs`).
3. **Analisi asimmetria Uplink/Downlink e adattamento rate:**
   * Confronto tra `signal` RX (AP→STA), `last_ack_signal` (STA→AP su `MT7925U`), istogrammi `ethtool -S` per MCS/BW/NSS e temperatura RF (`iwlwifi_1` vs `mt7925_phy1`).
4. **Monitoraggio temporale multi-banda sincronizzato:**
   * Fusione in un unico flusso JSON/Prometheus di telemetria sub-3 GHz (MF17A `rssi`/`rscp`/`ecio`) e 5 GHz (`wlan0` + `wlan1`) per esperimenti di correlazione ambientale o rilevazione anomalie (es. interferenze di banda, variazioni di propagazione, degrado termico).
