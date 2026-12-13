# Rapporto Tecnico — ZTE MF17A (WebCube 4G+)

**Data analisi:** 2026-12-12  
**Target:** ZTE MF17A (`hardware_version: MF17A-1.0.0`, `wa_inner_version: BD_WINDTREITMF17AV1.0.0B10`, `web_version: WEB_WINDTREITMF17AV1.0.0B09`)  
**Stato operativo durante i test:** privo di SIM (`modem_main_state: modem_sim_undetected`), modalità amministrativa `user_mode: NOLOGIN_MODE` (`loginfo: ok`).

---

## 0. Gestione della connettività e isolamento della rete (Fase 1)

* **Interfaccia principale (`wlan0`):** connessa a `TP-Link_BF44` (`192.168.1.3/24`, gateway `192.168.1.1`, `metric 600` in tabella `main`). Vincula (`ASUS TUF`, `Lenovo`, `PC Kali`) e Internet risultano attestati su questa interfaccia.
* **Seconda interfaccia dedicata (`wlan1`):** adattatore USB rilevato via `lsusb` come `ID 0846:9050 NetGear, Inc. A6200 802.11a/b/g/n/ac Wireless Adapter [Broadcom BCM43526]` (associato al profilo NetworkManager `Nighthawk A8500` verso SSID `WebCube-D42D`, BSSID `B4:1C:30:B1:D4:2D`), IP ottenuto `192.168.1.136/24`.
* **Conflitto di sottorete risolto senza modifiche persistenti:** sulla rete `wlan0` esiste già un host `192.168.1.2` (`84:d1:c1:44:36:21`, OUI Intel Corporate), sovrapposto all'IP del WebCube su `wlan1` (`192.168.1.2`, `34:4b:50:b7:ef:08`, OUI ZTE Corporation). È stato applicato un isolamento runtime (non persistito su disco) tramite `nmcli device modify wlan1`:
  * `ipv4.ignore-auto-dns yes` (rimozione di `192.168.1.2` da `/etc/resolv.conf`)
  * `ipv4.route-table 100` (spostamento di `192.168.1.0/24 dev wlan1` fuori dalla tabella `main`)
  * `ipv4.routing-rules "priority 100 from 192.168.1.136/32 table 100"`
* **Verifica:** il traffico non vincolato continua a transitare su `wlan0`/`192.168.1.1`; il traffico sorgente da `192.168.1.136` raggiunge esclusivamente il WebCube su `wlan1`.

---

## 1. Architettura hardware identificata

### Informazioni confermate sperimentalmente sul dispositivo
* **Modello e revisione hardware:** `MF17A` / `MF17A-1.0.0` (API `model_name`, `hardware_version`).
* **Identificatori radio/MAC:**
  * `BSSID` Wi-Fi AP: `b4:1c:30:b1:d4:2d` (OUI `B4-1C-30`, ZTE Corporation).
  * MAC bridge/gateway LAN: `34:4b:50:b7:ef:08` (OUI `34-4B-50`, ZTE Corporation).
  * Prefisso TAC IMEI: `86962204******0`.
* **Sottosistema Wi-Fi (verificato via API + `iw dev wlan1 link` / `station dump`):**
  * Dual-band `2.4 GHz` (`wifi_band: "b"`, canali IT 1–13) e `5 GHz` (`wifi_band: "a"`, canali IT 36/40/44/48).
  * Standard **802.11a/n/ac** (`WirelessMode: "6"`), larghezza di banda **20/40/80 MHz** (`wifi_11n_cap: "4"`).
  * **2x2 MIMO (`VHT-NSS 2`)** confermato via associazione reale su canale 36 (`5180 MHz`): `rx bitrate: 650.0 MBit/s VHT-MCS 7 80MHz short GI VHT-NSS 2`, `tx bitrate: 468.0 MBit/s VHT-MCS 5 80MHz VHT-NSS 2`.
* **Assenza batteria / SD card reale:** `HAS_BATTERY: !1` in `js/config/config.js` (valori stub `battery_value: "100"`, `battery_charging: "2"`, `sd_card_state: "0"`).
* **Superficie di rete esposta (TCP scan vincolato su `192.168.1.136`):** porte aperte tra quelle testate: solo `53` (DNS) e `80` (HTTP). Porte chiuse: `21`, `22`, `23`, `443`, `1900`, `5000`, `5060`, `5555`, `7547`, `8080`, `8200`, `8443`, `9000`, `9090`, `49152`.

### Informazioni da documentazione pubblica (MF17A vs modelli simili)
* **Classificazione LTE:** **LTE Cat. 6** con Carrier Aggregation (coerente con la commercializzazione WindTre *WebCube 4G+* fino a 300/50 Mbps e con il parametro `wan_lte_ca` gestito nella WebUI). *Attenzione:* diverse fonti online confondono `MF17` (WebCube 4, LTE Cat. 4, solo 2.4 GHz) con `MF17A` (WebCube 4G+, Cat. 6, dual-band 802.11ac).
* **Bande cellulari tipiche della variante europea MF17A:** FDD-LTE B1 (2100), B3 (1800), B7 (2600), B8 (900), B20 (800) — in alcuni mercati anche B38 — più fallback 3G UMTS/HSPA e 2G GSM.

### Lacune hardware non verificabili senza apertura fisica
* **SoC / Baseband esatto** (es. famiglia Qualcomm MDM vs Sanechips/MediaTek), **quantità di RAM e Flash**, **chipset RF Wi-Fi specifico** e **pinout UART interno** non sono documentati in schede tecniche pubbliche né esposti via HTTP/DNS. Non è inoltre disponibile un port OpenWrt per MF17A.

---

## 2. Architettura software identificata

* **Server HTTP embedded:** `Server: WebServer-Webs/2.5.0` (derivato GoAhead WebServer 2.5.0, tipico delle piattaforme Linux embedded ZTE per CPE/uFi).
* **Piattaforma WebUI:** `DEVICE: "ufi/mf17"` (`js/config/config.js` + override in `js/config/ufi/mf17/config.js` e `menu.js`).
* **Librerie client open source presenti sul dispositivo:**
  * RequireJS `2.0.2` (`require-jquery.js`)
  * jQuery + jQuery Mobile `1.3.1`
  * KnockoutJS `2.1.0`
  * Underscore.js
  * jQuery Validation `1.9.0`, `jquery.i18n.properties-1.0.9`, `jquery.tmpl.min`, `jquery.simplemodal-1.4.2`, `qtip`, `base64.js`, `md5.js`.
  * Copyright nella WebUI: `1998-2020 ZTE Corporation`; link informativo a `http://opensource.ztedevice.com` (nessun pacchetto sorgente MF17A indicizzato pubblicamente sul portale; richiesta GPL prevista via `tech.sp@zte.com.cn`).
* **Riferimenti alla piattaforma embedded nel JS:**
  * Path storage ereditato dalla piattaforma `ufi`: `SD_BASE_PATH: "/mmc2"` (`js/config/config.js`), servizi `HTTPSHARE` / `ZTE_DLNA` (disabilitati/inattivi su MF17A).
  * Autenticazione gestita tramite parametri `loginfo` (`"ok"`), `user_mode` (`"NOLOGIN_MODE"` vs `"LOGIN_MODE"`), `login_token`, `LOGIN`, `SET_USER_MODE`, `MAX_LOGIN_COUNT: 3`.
  * Nota: i file `.js` contengono `//# sourceMappingURL=../sourcemaps/...`, ma la directory `/sourcemaps/` restituisce HTTP `404`.

---

## 3. Catalogo delle API verificate

L'analisi completa di `js/service.js` e dei 34 moduli JS scaricati da `http://192.168.1.2/` ha identificato **2 soli endpoint CGI/GoForm**:

1. **Lettura (GET):** `/goform/goform_get_cmd_process`
   * Supporta interrogazione multipla con `cmd=p1,p2,...&multi_data=1&isTest=false`.
   * **Comportamento critico scoperto sperimentalmente:** parametri strutturati (array JSON) come `station_list` restituiscono stringa vuota `""` se interrogati con `multi_data=1`, ma restituiscono il payload JSON completo se interrogati singolarmente **senza** `multi_data=1` (`GET /goform/goform_get_cmd_process?cmd=station_list`).
   * Su **358 parametri di lettura estratti** dalla WebUI, la verifica live ne ha restituiti **361 chiavi**: **137 valorizzate**, **224 vuote (`""`)** e **3 assenti** (`GetUpgAutoSetting`, `client_mac_address`, `upg_roam_switch`).
2. **Scrittura / Azioni (POST):** `/goform/goform_set_cmd_process`
   * Estratti **86 `goformId`** distinti da `js/service.js` (configurazione Wi-Fi SSID1/SSID2, Wi-Fi Extender `WIFI_STA_CONTROL` / `WLAN_SET_STA_REFRESH` / `WLAN_SET_STA_CON`, selezione rete `SET_NETWORK` / `SCAN_NETWORK` / `SET_BEARER_PREFERENCE`, firewall/NAT/DMZ/UPnP/SIP/MAC filter, LAN/DHCP, SMS, FOTA, login/password, reboot/restore). Non invocati durante i test per rispettare i vincoli di sola lettura.

### Riepilogo dei principali parametri di lettura verificati live

| Categoria | Parametri valorizzati (live) | Valore osservato (esempio) | Parametri vuoti senza SIM / inattivi |
|---|---|---|---|
| **Identità / Sistema** | `model_name`, `hardware_version`, `wa_inner_version`, `web_version`, `imei`, `LocalDomain`, `Language`, `loginfo`, `user_mode` | `MF17A`, `MF17A-1.0.0`, `BD_WINDTREITMF17AV1.0.0B10`, `WEB_WINDTREITMF17AV1.0.0B09`, `web.home`, `ok`, `NOLOGIN_MODE` | — |
| **Modem / RF Cellulare** | `modem_main_state`, `network_type`, `ppp_status`, `RadioOff`, `rssi`, `rscp`, `ecio`, `net_select`, `net_select_mode` | `modem_sim_undetected`, `LIMITED_SERVICE_LTE`, `ppp_disconnected`, `1`, `-80..-78`, `-76..-75`, `3.0..4.0` | `lte_rsrp`, `wan_lte_ca`, `bandWidth`, `signalbar`, `mdm_mcc`, `mdm_mnc`, `network_provider`, `lte_rsrq`, `lte_snr`, `cell_id`, `lte_pci`, `earfcn`, `wan_active_band`, `tac` |
| **Wi-Fi Radio & AP** | `SSID1`, `BSSID`, `wifi_band`, `WirelessMode`, `wifi_11n_cap`, `Channel`, `CountryCode`, `NoForwarding`, `AuthMode`, `EncrypType`, `MAX_Access_num`, `wifi_coverage` | `WebCube-D42D`, `b4:1c:30:b1:d4:2d`, `a` (5GHz), `6` (a/n/ac), `4` (20/40/80MHz), `0` (Auto), `IT`, `0` | `EX_APLIST`, `EX_APLIST1` (extender disabilitato `wifi_sta_connection: 0`) |
| **Client & Traffico** | `station_list` (senza `multi_data=1`), `station_mac`, `monthly_tx_bytes`, `monthly_rx_bytes`, `monthly_time` | Array JSON client connessi (`mac_addr`, `hostname`, `ip_addr`, `time`), contatori mensili | `realtime_tx_thrpt`, `realtime_rx_thrpt`, `realtime_tx_bytes`, `realtime_rx_bytes` |

---

## 4. Capacità radio effettivamente accessibili (senza SIM)

1. **Metriche cellulari accessibili e dinamiche senza SIM:**
   * `rssi` (variazione osservata `-80` → `-78` dBm)
   * `rscp` (variazione osservata `-76` → `-75` dBm)
   * `ecio` (variazione osservata `4.0` → `3.0` dB)
   * `network_type` (`LIMITED_SERVICE_LTE`), `modem_main_state` (`modem_sim_undetected`).
   * *Interpretazione tecnica:* senza SIM il modem opera in ricerca/campionamento limitato (`LIMITED_SERVICE`) ed espone via API Webs le metriche baseband aggregate `rssi`, `rscp` ed `ecio`, mentre **non popola** `lte_rsrp`, `lte_rsrq`, `lte_snr`/`sinr`, `earfcn`, `cell_id`, `pci`, `tac`, `mdm_mcc`/`mdm_mnc`, `wan_lte_ca` o `bandWidth`.
2. **Perché le precedenti interrogazioni avevano restituito valori vuoti:**
   * La WebUI stessa di MF17A lascia vuoti `lte_rsrp`, `wan_lte_ca`, `bandWidth`, `signalbar`, `mdm_mcc`, `mdm_mnc` in stato `modem_sim_undetected`.
   * I parametri standard di altri modelli ZTE (`lte_rsrq`, `lte_snr`, `cell_id`, `earfcn`, `lte_pci`, `wan_active_band`, ecc.) non risultano popolati/esposti dal firmware MF17A senza SIM (o non implementati in `goform_get_cmd_process`).
   * I parametri Wi-Fi reali usano nomi specifici (`SSID1`, `wifi_band`, `WirelessMode`, `wifi_11n_cap`, `CountryCode`, `Channel`) e `station_list` richiede l'assenza di `multi_data=1`.
3. **Capacità Wi-Fi e scansione reti:**
   * L'API espone stato radio e client associati (`station_list`), oltre a supportare in architettura Wi-Fi Extender la scansione passiva di AP circostanti (`WLAN_SET_STA_REFRESH` → `EX_APLIST`/`EX_APLIST1`, non attivata nei test per restare in sola lettura).
   * Dall'esterno su `wlan1` (`iw`), la radio Wi-Fi 5 GHz è pienamente osservabile a livello di canale/MCS/RSSI/VHT.
4. **Distinzione SDR vs metriche modem:**
   * Il dispositivo espone esclusivamente **metriche scalari pre-elaborate dal baseband** (dBm / dB) e configurazione di livello alto via HTTP JSON; **non fornisce campioni I/Q**, spettro grezzo né interfacce diagnostiche a basso livello (es. Qualcomm DIAG / QMI / AT seriali non sono esposte sulla LAN).

---

## 5. Limitazioni riscontrate

* **Nessun dato cellulare avanzato senza SIM:** assenza di `lte_rsrp`, `RSRQ`, `SINR`, `EARFCN`, `PCI`, `Cell ID`, `MCC/MNC` e banda LTE attiva (`wan_active_band` / `wan_lte_ca`) in modalità `modem_sim_undetected`.
* **Canale Wi-Fi runtime non esposto via API quando impostato su Auto:** `Channel` restituisce `"0"` (Auto), non il canale fisico scelto (rilevabile invece lato client con `iw`, es. canale 36 / 5180 MHz).
* **Assenza di accesso sistema/shell:** nessun servizio SSH/Telnet/ADB/SNMP esposto; impossibile ispezionare kernel, `/proc`, driver o dmesg senza intervento hardware/UART.
* **Sottorete sovrapposta di default (`192.168.1.2`):** richiede source-binding / policy routing su interfaccia dedicata quando coesiste con una LAN `192.168.1.0/24`.

---

## 6. Evidenze sperimentali raccolte

Tutti i file e gli artefatti sono organizzati nella repository secondo la struttura seguente:
* Risorse WebUI acquisite: `webui/` (`html_index.html`, `service.js`, `config.js`, `js/config/ufi/mf17/menu.js`, `js/config/ufi/mf17/config.js`, 34 moduli `js/*` e `tmpl/*`, `Messages_en.properties`, `Messages_it.properties`).
* Snapshot API completa (358 parametri, con credenziali Wi-Fi redatte): `evidence/all_webui_params_probe.json`.
* Campionamento temporale e probe diagnostico Fase 4: `evidence/radio_diag_probe.json`.
* Output live del PoC (JSON + Prometheus): `evidence/poc_live_output.json`, `evidence/poc_live_metrics.prom`.

---

## 7. Proof of Concept funzionante (sola lettura)

Realizzato in [`poc/mf17a_probe.py`](poc/mf17a_probe.py) (solo libreria standard Python 3):
* **Solo GET** su `/goform/goform_get_cmd_process`.
* **Source-IP binding (`--source-ip 192.168.1.136`)** per instradare su `wlan1` (tabella `100`) evitando il conflitto con `wlan0`.
* **Identificazione dispositivo, discovery delle capacità, campionamento periodico** con timestamp UTC, latenza per gruppo, normalizzazione dei valori mancanti a `null`, e gestione esplicita di errori/timeout/JSON malformato.
* **Esportazione JSON e Prometheus text exposition (`--prom-out`)** verificata con 3 campioni live (`ok: true`, latenze `14.9–55.0 ms`) e test negativo su porta chiusa (`exit code 1`, errori strutturati).

---

## 8. Possibilità concrete di riutilizzo

* **Sensore di telemetria RF ambientale minimale (livello 1 — pronto oggi senza modifiche):** polling HTTP periodico di `rssi`, `rscp`, `ecio`, stato Wi-Fi e client associati, integrabile come collector/exporter esterno (JSON o Prometheus) su rete isolata.
* **Con SIM dati/test (anche in sola registrazione senza traffico dati):** da verificare se l'aggancio a una cella LTE abiliti `lte_rsrp`, `wan_lte_ca`, `bandWidth`, `mdm_mcc`, `mdm_mnc` e `SCAN_NETWORK` (`m_netselect_contents` con elenco PLMN rilevati).
* **Non idoneo** come sostituto di un SDR (nessun campione I/Q, nessuna misura spettrale wideband) né come nodo Linux generico senza sblocco hardware/UART.

---

## 9. Proposta della fase successiva

1. **Test controllato con SIM di test / disattivazione traffico dati (`ppp_disconnected`):** verificare quali parametri LTE (`lte_rsrp`, `wan_lte_ca`, `bandWidth`, `mdm_mcc`, `mdm_mnc`, `m_netselect_contents`) diventano popolati quando il modem esce dallo stato `modem_sim_undetected`.
2. **Valutazione della modalità Extender (`WLAN_SET_STA_REFRESH`):** autorizzare un test controllato per verificare se `EX_APLIST` / `EX_APLIST1` restituiscano in tempo reale SSID, canale e RSSI degli AP 2.4/5 GHz circostanti (trasformando il WebCube in sensore di scansione Wi-Fi dual-band via HTTP).
3. **Solo previa autorizzazione esplicita:** eventuale cambio di sottorete LAN del WebCube (es. `192.168.17.1`) per eliminare stabilmente il conflitto `192.168.1.0/24`, oppure ispezione hardware offline (teardown a dispositivo scollegato dalla rete elettrica) per identificare SoC/RAM/flash/UART.
