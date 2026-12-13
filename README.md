# RF Sensing Lab

Ricerca sperimentale su **telemetria embedded/RF (ZTE MF17A WebCube 4G+)** e **rilevamento multi-sensore di perturbazioni RF in ambiente Wi-Fi** senza hardware SDR dedicato.

---

## Hardware Bench

* **Host:** ThinkPad X260 con Kali Linux (`7.2.15+kali-amd64`)
* **Radio interna (`wlan0` / `phy0`):** Intel Wireless 8260 (`iwlwifi` / `iwlmvm`, 2x2 MIMO) connessa all'AP principale (`TP-Link_BF44`)
* **Adattatore USB (`wlan1` / `phy1`):** NETGEAR Nighthawk A8500 (`MediaTek MT7925U` / `mt7925u`, 2x2 MIMO) su interfaccia isolata (`table 100`) verso il WebCube
* **Modem/Router (`192.168.1.2` su `wlan1`):** ZTE MF17A (`MF17A-1.0.0`, firmware `BD_WINDTREITMF17AV1.0.0B10`), privo di SIM

---

## Documentazione tecnica

* [REPORT.md](REPORT.md) — Analisi embedded, API WebUI (`/goform/goform_get_cmd_process`), capacità radio senza SIM e PoC read-only JSON/Prometheus del ZTE MF17A
* [RF_SENSING_CAPABILITIES.md](RF_SENSING_CAPABILITIES.md) — Audit delle capacità diagnostiche esposte dal kernel Linux, telemetria MIMO per catena (`iw`, `ethtool`, `hwmon`) e limiti CSI
* [RF_SENSING_VALIDATION.md](RF_SENSING_VALIDATION.md) — Benchmark frequenze, baseline statiche, esperimento controllato A/B (`run1`) e validazione cieca a 3 condizioni in ordine diretto (`run2`: `A -> B -> C`) e inverso (`run3`: `C -> B -> A`)
* [RF_ADAPTIVE_ENGINE.md](RF_ADAPTIVE_ENGINE.md) — Motore adattivo a doppia scala temporale (`DualTimescaleAdaptiveEngine`) con baseline protetta, gestione campioni mancanti/outlier, separazione traffico vs RF, stato `UNCERTAIN` e protocollo holdout separato

---

## Struttura della repository

* `poc/` — Collector sincronizzati multi-radio (`multi_radio_sync.py`), probe ZTE (`mf17a_probe.py`), estrattore feature (`features.py`), rilevatori statistici/ML di riferimento (`detectors.py`), motore adattivo a doppia scala (`adaptive_engine.py`), script di validazione e runner campagne (`two_phase_experiment.py`, `validate_blind.py`, `validate_adaptive.py`, `run_holdout.py`)
* `campaigns/` — Protocolli sperimentali controllati (`controlled_protocol.json`, `holdout_eval_protocol.json`)
* `evidence/` — Acquisizioni JSON, benchmark di validazione e grafici comparativi PNG (`baseline_*`, `campaigns/run1..run3`, `adaptive_*`)
* `tests/` — Suite di test automatici `pytest` (`test_rf_sensing.py`, `test_adaptive_engine.py`)

> **Nota:** la directory vendor proprietaria `webui/` acquisita durante l'analisi del ZTE MF17A è esclusa da questa repository pubblica tramite `.gitignore` (file protetti da copyright ZTE Corporation).

---

## Stato scientifico & limiti espliciti

* **Dimostrato sperimentalmente:** rilevamento delle perturbazioni RF da **movimento** in ambiente indoor con separazione statisticamente significativa rispetto alla quiete su campagne A/B e 3-condizioni (`run1`, `run2`, `run3`), inclusa mitigazione della deriva inter-sessione nel benchmark di sviluppo con `DualTimescaleAdaptiveEngine`.
* **Non risolto:** il rilevamento affidabile della **presenza umana statica immobile** (`STATIC_OCCUPIED`) tramite solo RSSI/statistiche di associazione `802.11` non è risolto e non viene rivendicato come validato.
* **Holdout indipendente:** la validazione cieca su nuove campagne holdout dedicate (`evidence/holdout/`) per il `DualTimescaleAdaptiveEngine` è predisposta ma non ancora eseguita.

---

## Riproducibilità e test

```bash
# Esegui la suite di test automatici (12 test)
pytest -v tests/

# Rigenera il benchmark di sviluppo e il grafico comparativo del motore adattivo
python3 poc/validate_adaptive.py

# Avvia una campagna holdout cieca indipendente (richiede banco hardware attivo)
python3 poc/run_holdout.py --holdout-id holdout_abc_1 --order ABC
```
