# RF Sensing — Validazione Sperimentale (ThinkPad X260 + MT7925U + ZTE MF17A)

**Data:** 2026-12-12  
**Perimetro hardware:** esclusivamente dispositivi reali presenti sul banco (**ThinkPad X260**, **Intel Wireless 8260** `wlan0`, **NETGEAR Nighthawk A8500 / MediaTek MT7925U** `wlan1`, **ZTE MF17A** `192.168.1.2` senza SIM). Nessun ricevitore SDR.  
**Nota metodologica:** in questa sessione automatizzata sono state eseguite misure reali in **ambiente statico** (senza perturbazioni fisiche introdotte da un operatore). Non vengono riportate etichette o prestazioni su eventi fisici umani simulati come reali: sensibilità reale, latenza su eventi fisici e classificazione richiedono l'esecuzione guidata da operatore tramite i protocolli predisposti (Sezione 7).

---

## 1. Architettura software realizzata

| Modulo | Funzione | Path |
|---|---|---|
| **Logger sincronizzato esteso** | Frequenza (`--rate-hz`) e durata (`--duration`/`--count`) configurabili, decadimento separato per ZTE/slow (`--zte-every`, `--slow-every`), marcatori manuali non bloccanti (`--interactive-markers`), esclusione `survey dump` | [multi_radio_sync.py](poc/multi_radio_sync.py) |
| **Benchmark frequenze** | Misura frequenza di polling vs frequenza effettiva di aggiornamento per ciascuna sorgente | [rate_benchmark.py](poc/rate_benchmark.py) |
| **Estrattore feature** | RSSI per catena, differenza catene, varianza mobile, derivata temporale, correlazione mobile inter-catena, ACK signal, MCS/NSS, retry/airtime, cellulari, termica; maschere di ablazione; scaling fit-only-on-train | [features.py](poc/features.py) |
| **Rilevatori statistici e ML** | `AdaptiveZ_static`, `AdaptiveZ_rolling`, `EWMA`, `CUSUM`, `PCA` ($T^2 + \text{SPE}$), `IsolationForest` deterministico (`numpy`) | [detectors.py](poc/detectors.py) |
| **Valutazione & Ablazione** | Ripetibilità (KS-test), FPR statico, allarmi/minuto, sensibilità/latenza su campagne etichettate, ablazione a 5 modalità | [evaluate.py](poc/evaluate.py) |
| **Visualizzazione sincronizzata** | Grafici multi-pannello PNG (RSSI catene, sbilanciamento/varianza, MF17A/termica, score normalizzati + eventi) | [visualize.py](poc/visualize.py) |
| **Runner campagne controllate** | Protocollo ripetibile guidato da 90 s con segmenti quieti ed eventi fisici annotati | [run_campaign.py](poc/run_campaign.py) · [controlled_protocol.json](campaigns/controlled_protocol.json) |
| **Suite test automatici** | 5 test `pytest` (esclusione survey, NaN/costanti, calibrazione, sinteticità su fixture di test, ablazione zero-variance) | [test_rf_sensing.py](tests/test_rf_sensing.py) |

---

## 2. Frequenza massima di polling vs aggiornamento effettivo

Evidenze: [rate_benchmark.json](evidence/rate_benchmark.json) (singole sorgenti, 6 s) e [rate_benchmark_concurrent_10hz.json](evidence/rate_benchmark_concurrent_10hz.json) (campionamento concorrente a 10 Hz, 6 s).

| Sorgente | Polling max raggiunto | Latenza mediana / p95 | Aggiornamento effettivo osservato | Vincolo fisico / di driver |
|---|---:|---:|---|---|
| `iw wlan0` (`Intel 8260`) | `25.05 Hz` | `9.48 / 11.89 ms` | `beacon_rx: 9.69 Hz` (`dt=0.10–0.12 s`); `signal: 0.67–2.54 Hz` | Guidato dal Beacon Interval AP (100 TU = `102.4 ms`, max `9.77 Hz`) + traffico |
| `iw wlan1` (`MT7925U` idle) | `25.04 Hz` | `8.56 / 12.08 ms` | `0.0 Hz` (0 cambi in 6 s se privo di traffico dati) | `mac80211`/`mt7925u` aggiorna `signal`/`ack`/`duration` su scambio frame dati/ACK |
| `iw wlan1` (con HTTP 10 Hz) | `10.15 Hz` | — | `tx/rx_duration: 9.98 Hz`, `ack: 6.93 Hz`, `c1: 6.76 Hz`, `c0: 4.74 Hz` | Il polling HTTP MF17A (`~18 ms`) funge da probe attivo per `wlan1` fino a `10 Hz` |
| `ethtool -S wlan1` | `24.33 Hz` | `32.87 / 50.33 ms` | Contatori cumulativi (`0` se idle) | Query MCU via USB (~33 ms); conviene decadere (`--slow-every 5`, `1 Hz`) |
| `ZTE MF17A` HTTP API | `20.10 Hz` | `18.40 / 28.92 ms` | `rssi/rscp: 0.0–0.17 Hz` (cambi lenti, step 1 dB) | Refresh baseband ogni ~1–5 s; polling > 1–5 Hz non aggiunge nuova info cellulare |
| `hwmon` (`iwlwifi_1` / `mt7925`) | `10.15 Hz` | `20.82 / 93.01 ms` | `iwlwifi_1: 1.52 Hz` (`dt=0.50 s`); `mt7925_phy1: <0.2 Hz` | `mt7925_phy1` legge MCU via USB (`max 101.8 ms`) con risoluzione `1 °C` |

**Scelta operativa adottata per le campagne:** **`5.0 Hz`** (`dt = 0.20 s`, raggiunto con precisione esatta `5.0 Hz` in 60 s) con `ethtool`/`hwmon` a `1.0 Hz` (`--slow-every 5`) e polling HTTP MF17A a `5.0 Hz` (necessario per mantenere attivo lo scambio frame su `wlan1` senza generare traffico spurio separato).  
**Esclusione confermata:** i contatori `iw survey dump` restano **esclusi** da tutta la pipeline per il bug di attribuzione (`5955 MHz`) e scala (`busy_ms` ~100×) verificato sul kernel `7.2.15`.

---

## 3. Baseline statiche prolungate e ripetibilità (Train vs Validation)

Sono state acquisite due campagne statiche distinte da 60 s a `5.0 Hz` (`300` campioni ciascuna):
* **Train:** [baseline_train_60s.json](evidence/baseline_train_60s.json) (`achieved_hz: 5.0`)
* **Validation:** [baseline_val_60s.json](evidence/baseline_val_60s.json) (`achieved_hz: 5.0`)
* **Analisi completa:** [baseline_evaluation.json](evidence/baseline_evaluation.json)

| Metrica | Train (`mean ± std`) | Val (`mean ± std`) | Shift (`Val − Train`) | KS-test (`stat` / `p-val`) | Interpretazione |
|---|---:|---:|---:|---:|---|
| `w0_sig` (`Intel 8260`, Ch 44) | `-43.54 ± 1.12` | `-47.32 ± 2.84` | **`-3.78 dB`** | `0.797 / 0.000` | Forte deriva tra sessioni su link condiviso LAN/Vincula (`chain1` presente in `156/300` e `166/300`) |
| `w0_c_diff` (`c0 − c1`) | `+1.43 ± 0.57` | `-2.52 ± 3.28` | **`-3.95 dB`** | `0.787 / 0.000` | Instabilità del link di controllo `wlan0` |
| `w1_sig` (`MT7925U`, Ch 36) | `-53.79 ± 1.03` | `-54.08 ± 1.14` | **`-0.28 dB`** | `0.093 / 0.147` | **Stazionaria** (`p = 0.147 > 0.05`) sul collegamento dedicato `wlan1 ↔ MF17A` |
| `w1_c0` / `w1_c1` | `-55.86 / -57.38` | `-56.68 / -57.06` | `-0.82 / +0.32` | `0.263 / 0.143` | Stabilità elevata su entrambe le antenne USB |
| `w1_ack_sig` | `-53.16 ± 2.35` | `-53.45 ± 3.22` | `-0.29 dB` | `0.280 / 0.000` | Media molto stabile (`-0.29 dB`), varianza leggermente maggiore |
| `zte_rssi` / `zte_rscp` / `zte_ecio` | `-79.0 / -76.0 / 3.0` (`σ=0`) | `-79.0 / -75.0 / 4.0` (`σ=0`) | `0 / +1.0 / +1.0` | `0.0 / 1.0 / 1.0` | Varianza intra-campagna nulla (quantizzazione grossolana + step di +1 dB inter-sessione) |
| `temp_iwlwifi` / `temp_mt7925` | `38.70 / 42.0` | `38.65 / 42.0` | `-0.05 / 0.0` | `0.050 / 0.848` | Termica perfettamente ripetibile |

---

## 4. Falsi positivi su validazione statica reale e studio di ablazione

Calibrando tutti i rilevatori **esclusivamente su `baseline_train_60s`** (quantile 99%) e valutandoli su `baseline_val_60s` (`300` campioni statici):

| Ablazione | Feature attive / tot | `AdaptiveZ_static` FPR | `AdaptiveZ_rolling` FPR | `EWMA` FPR | `CUSUM` FPR | `PCA` FPR | `IsolationForest` FPR |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`wlan1_only`** (`MT7925U ↔ MF17A`) | `21 / 25` | `2.67%` (`2/min`) | **`0.00%`** (`0/min`) | **`1.33%`** (`1/min`) | `2.67%` (`1/min`) | `21.67%` | `2.67%` (`7/min`) |
| `wlan0_only` (`Intel 8260 ↔ TP-Link`) | `17 / 20` | `59.00%` | `73.67%` | `78.33%` | `89.33%` | `66.00%` | `44.00%` |
| `wifi_only` (`wlan0 + wlan1`) | `38 / 45` | `57.67%` | `66.00%` | `68.00%` | `87.00%` | `64.00%` | `45.00%` |
| `wifi_plus_webcube` (`wlan0+wlan1+zte`) | `38 / 54` | `57.67%` | `66.00%` | `68.00%` | `87.00%` | `64.00%` | `45.00%` |
| `webcube_only` (solo metrica cellulare) | `0 / 9` | `0.00%` (n/d) | `0.00%` (n/d) | `0.00%` (n/d) | `0.00%` (n/d) | `0.00%` (n/d) | `0.00%` (n/d) |

### Conclusioni sperimentali dell'ablazione (dato reale)
1. **L'aggiunta delle metriche cellulari del WebCube (`zte_rssi`, `zte_rscp`, `zte_ecio`) NON migliora la rilevazione statica** rispetto alle sole schede Wi-Fi: su finestre da 60 s le tre metriche hanno varianza nulla (`0/9` feature attive) e non entrano nel sottospazio discriminante (`38/54` attive in `wifi_plus_webcube`, identiche a `wifi_only`).
2. **Il WebCube MF17A è invece determinante come peer Wi-Fi dedicato a 5 GHz (`wlan1_only`):** il link dedicato `MT7925U ↔ WebCube-D42D` (Ch 36) riduce il tasso di falsi positivi dallo **`45%–87%`** (dovuto alla deriva di `wlan0 ↔ TP-Link` condiviso con il traffico Vincula/LAN) allo **`0.00%–2.67%`** (`AdaptiveZ_rolling 0.00%`, `EWMA 1.33%`, `CUSUM 2.67%`, `IsolationForest 2.67%`).
3. **Implicazione architetturale:** per esperimenti di perturbazione fisica in laboratorio conviene trattare `wlan1_only` (`MT7925U ↔ MF17A`) come canale di sensing primario a basso rumore e mantenere `wlan0` separato o pesato con adattamento EMA, anziché mescolarli con peso uguale in un vettore non adattivo.

---

## 5. Visualizzazioni temporali sincronizzate

* Vista multi-sensore completa (`wifi_plus_webcube`): [baseline_val_timeline.png](evidence/baseline_val_timeline.png) — mostra visivamente la caduta transitoria su `wlan0 chain0` attorno a `t = 37 s` (`-65 dBm`) che innesca lo spike `PCA`, mentre `wlan1` rimane stabile.
* Vista canale dedicato (`wlan1_only`): [baseline_val_wlan1_only.png](evidence/baseline_val_wlan1_only.png) — mostra la stabilità di `EWMA`, `CUSUM` e `IsolationForest` attorno alla soglia normalizzata `1.0`.

---

## 6. Test automatici (`pytest`)

Eseguiti dopo l'ultima modifica al codice (`5 passed in 4.71s`):
* `test_feature_extraction_and_survey_exclusion`
* `test_scaler_handles_nans_and_constants`
* `test_detectors_low_fpr_on_static_and_detect_synthetic_event` *(usa fixture sintetica controllata esclusivamente per testare la logica algoritmica, non sostituisce prove fisiche reali)*
* `test_ablation_pipeline_and_event_intervals`
* `test_zero_variance_ablation_does_not_explode`

---

## 7. Esperimenti che richiedono intervento fisico dell'operatore

Per completare la validazione su **sensibilità reale, latenza di rilevamento e classificazione di perturbazioni fisiche**, occorre eseguire almeno 2 campagne indipendenti (una per calibrazione/soglie e una per validazione cieca) con intervento fisico in laboratorio:

1. **Campagna guidata ripetibile (90 s @ 5 Hz, 3 eventi fisici + 3 finestre di quiete):**
   ```bash
   python3 poc/run_campaign.py \
     --campaign-name phys_train_1 \
     --output evidence/phys_train_1.json
   ```
   *(ripetere come `phys_val_1.json` mantenendo la stessa geometria o variando l'ordine degli eventi).*
2. **Oppure acquisizione manuale interattiva con tasti `1..6` / `start <label>` / `end`:**
   ```bash
   python3 poc/multi_radio_sync.py \
     --rate-hz 5.0 --duration 90 --interactive-markers \
     --campaign phys_manual_1 \
     --output evidence/phys_manual_1.json
   ```
3. **Valutazione + grafici post-campagna:**
   ```bash
   python3 poc/evaluate.py \
     --train-baseline evidence/baseline_train_60s.json \
     --val-baseline evidence/baseline_val_60s.json \
     --campaigns evidence/phys_val_1.json \
     --output evidence/full_validation.json
   ```

Solo dopo l'analisi di almeno due campagne fisiche annotate sarà possibile affermare o confutare la capacità di rilevamento di presenza/movimento su questo banco.

---

## 8. Risultati sperimentali campagna A/B controllata (`run1`, operatore presente/assente)

Eseguita tramite [two_phase_experiment.py](poc/two_phase_experiment.py) (`15 s` countdown + `60 s @ 5 Hz = 300` campioni per ciascuna fase, hardware e traffico di probing invariati):
* **Esperimento A (`STATIC_EMPTY`):** [static_empty.json](evidence/campaigns/run1/static_empty.json)
* **Esperimento B (`DYNAMIC_MOVEMENT`):** [dynamic_movement.json](evidence/campaigns/run1/dynamic_movement.json)
* **Confronto completo e grafico a scale identiche:** [comparison.json](evidence/campaigns/run1/comparison.json) · [comparison.png](evidence/campaigns/run1/comparison.png)

### Confronto diretto delle metriche (`STATIC_EMPTY` vs `DYNAMIC_MOVEMENT`)

| Metrica | Exp A (`STATIC_EMPTY`) | Exp B (`DYNAMIC_MOVEMENT`) | Variazione osservata |
|---|---:|---:|---|
| `wlan0` `signal` (`mean ± std`, `var`) | `-44.40 ± 0.83 dBm` (`0.686`) | `-44.95 ± 2.54 dBm` (`6.451`) | Varianza **`9.4×`**, range `-53..-26 dBm` |
| `wlan0` `chain0` / `chain1` (`std`) | `0.84 / 0.19 dB` | `2.83 / 2.56 dB` | Varianza `chain1` **`188×`** (`0.035 → 6.57`) |
| `wlan0` `chain_diff` (`mean ± std`) | `+0.10 ± 0.40 dB` | `+0.50 ± 2.14 dB` | Varianza **`28.5×`**, `corr c0↔c1`: `-0.088 → +0.605` |
| `wlan0` `|d(sig)/dt|` (`mean ± std`) | `2.34 ± 3.84 dB/s` | `4.82 ± 9.95 dB/s` | Derivata temporale media **`2.06×`** |
| `wlan0` `rx_mcs` / `tx_retries` | `9.00 ± 0.00` / `0.702/s` | `8.21 ± 0.64` / `0.920/s` | Calo MCS fino a `5`, retry **`+31%`** |
| `wlan1` `signal` (`mean ± std`, `var`) | `-54.18 ± 0.78 dBm` (`0.601`) | `-53.81 ± 1.49 dBm` (`2.212`) | Varianza **`3.68×`**, min `-64 dBm` |
| `wlan1` `chain0` / `chain1` (`std`) | `0.93 / 0.79 dB` | `1.68 / 3.55 dB` | Varianza `chain1` **`20.0×`**, picco `-93 dBm` |
| `wlan1` `chain_diff` (`mean ± std`) | `+2.12 ± 0.86 dB` | `+2.00 ± 3.13 dB` | Varianza **`13.4×`**, picco `+29 dB`, `corr c0↔c1`: `0.513 → 0.469` |
| `wlan1` `last_ack_signal` (`std` / `|d/dt|`) | `1.96 dB` / `6.86 dB/s` | `2.82 dB` / `13.80 dB/s` | Varianza **`2.07×`**, derivata **`2.01×`** |
| `wlan1` `rx_mcs` / airtime TX & RX | `8.64 ± 0.50` / `0.450 s`, `0.773 s` | `7.80 ± 0.88` / `0.439 s`, `0.730 s` | Calo `rx_mcs` fino a `5`; **airtime invariato** |
| `wlan1` `|d(sig)/dt|` (`mean ± std`) | `2.54 ± 4.04 dB/s` | `4.85 ± 6.37 dB/s` | Derivata temporale media **`1.91×`** |
| `ZTE MF17A` (`rssi` / `rscp` / `ecio`) | `-78.0 / -75.0 / 3.0` (`σ=0`) | `-79.0 / -75.0 / 4.0` (`σ=0`) | Nessuna dinamica intra-run (solo step statico `1 dB`) |

### Risposta dei rilevatori (soglie calibrate SOLO su `STATIC_EMPTY`)

| Modalità / Rilevatore | `static_alarm_rate` (Exp A) | `dynamic_alarm_rate` (Exp B) | Episodi (B) | Primo trigger (B) | Picco `score/thr` (B) |
|---|---:|---:|---:|---:|---:|
| `wlan1_only` · `AdaptiveZ_static` | `0.67%` | `16.00%` | `8` | `0.8 s` | `49.75×` |
| `wlan1_only` · `AdaptiveZ_rolling` | `0.67%` | `32.33%` | `9` | `0.8 s` | `45.09×` |
| `wlan1_only` · `EWMA` | `0.67%` | `19.67%` | `4` | `1.2 s` | `57.18×` |
| `wlan1_only` · `CUSUM` | `0.33%` | **`40.67%`** | `4` | `1.4 s` | `95.04×` |
| `wlan1_only` · `PCA` | `1.00%` | `21.67%` | `13` | `0.8 s` | `11377.89×` |
| `wlan1_only` · `IsolationForest` | `0.67%` | `14.00%` | `11` | `0.8 s` | `1.21×` |
| `wifi_only` · `AdaptiveZ_rolling` | `1.00%` | `74.67%` | `12` | `0.2 s` | `33.25×` |
| `wifi_only` · `CUSUM` | `0.33%` | **`92.33%`** | `2` | `0.4 s` | `93.70×` |
| `wifi_plus_webcube` · tutti | Identico a `wifi_only` (`38` attive su `54`) | Identico a `wifi_only` | — | — | — |
| `webcube_only` | `0.00%` (`0` attive) | `0.00%` | `0` | — | — |

### Feature più discriminanti e cautela metodologica
* Le feature fisiche reali che separano maggiormente A e B sono **`w0_rx_mcs`** (`KS=0.725`), le varianze mobili per catena e sbilanciamento (**`w0_c1_var`**, **`w0_c_diff_var`**, **`w1_c_diff_var`**, **`w0_c0_var`**, **`w1_c1_var`** con rapporti di varianza da `219×` a `6647×` e `KS=0.47–0.77`), **`w0_c0_c1_corr`**, **`w1_rx_mcs`** e **`w1_ack_var`**.
* `zte_rssi` e `zte_ecio` compaiono in cima al ranking puramente per uno step statico inter-sessione di `1 dB` (con varianza interna `0.0`), confermando che **non vanno usate come feature di movimento senza normalizzazione/rimozione dello step lento**.
* **Limite di validazione:** questi risultati provengono da **una singola coppia A/B (`run1`)**; pertanto il rilevamento di presenza **non è ancora dichiarato validato**. È necessario ripetere la procedura con `--run-id run2`, `--run-id run3` in sessioni separate per verificare la generalizzazione su coppie addestramento/validazione indipendenti.


---

## 9. Validazione cieca cross-run a 3 condizioni (`run2` ordine ABC e `run3` ordine CBA)

Sono state eseguite due ulteriori campagne complete a 3 condizioni (`60 s @ 5 Hz = 300` campioni per fase, `15 s` preparazione prima di ogni fase, hardware/canali/probing invariati, **senza introdurre nuovi modelli** e **senza ricalibrare le soglie**):
* **`run2` (ordine `A -> B -> C`):** [static_empty.json](evidence/campaigns/run2/static_empty.json) · [dynamic_movement.json](evidence/campaigns/run2/dynamic_movement.json) · [static_occupied.json](evidence/campaigns/run2/static_occupied.json) · [blind_validation.json](evidence/campaigns/run2/blind_validation.json) · [comparison_abc.png](evidence/campaigns/run2/comparison_abc.png)
* **`run3` (ordine inverso `C -> B -> A`):** [static_occupied.json](evidence/campaigns/run3/static_occupied.json) · [dynamic_movement.json](evidence/campaigns/run3/dynamic_movement.json) · [static_empty.json](evidence/campaigns/run3/static_empty.json) · [blind_validation.json](evidence/campaigns/run3/blind_validation.json) · [comparison_abc.png](evidence/campaigns/run3/comparison_abc.png)
* **Sintesi cross-run:** [cross_run_summary.json](evidence/campaigns/cross_run_summary.json) · [cross_run_summary.png](evidence/campaigns/cross_run_summary.png)
* **Validatore:** [validate_blind.py](poc/validate_blind.py) — tutti i rilevatori rapidi usano **solo feature Wi-Fi** (`wlan0_only`, `wlan1_only`, `wifi_only`), **escludendo le metriche cellulari** (`zte_*`) pur conservandole nei JSON.

### 9.1 Analisi per catena MIMO, campioni mancanti e outlier (`run1` / `run2` / `run3`)

| Catena | Condizione | `missing_rate` (`run1`/`r2`/`r3`) | Varianza `dB²` (`run1`/`r2`/`r3`) | Outlier MAD (`run1`/`r2`/`r3`) |
|---|---|---|---|---|
| `wlan0_chain0` | `STATIC_EMPTY` | `0% / 0% / 0%` | `0.703 / 0.233 / 0.254` | `0 / 0 / 0` |
| `wlan0_chain0` | `STATIC_OCCUPIED` | `— / 0% / 0%` | `— / 0.262 / 0.291` | `— / 0 / 0` |
| `wlan0_chain0` | `DYNAMIC_MOVEMENT` | `0% / 0% / 0%` | **`7.991 / 2.967 / 4.293`** | `23 / 11 / 10` |
| `wlan0_chain1` | `STATIC_EMPTY` | **`33.3% / 31.7% / 29.3%`** | `0.035 / 0.000 / 0.000` | `0 / 0 / 0` |
| `wlan0_chain1` | `STATIC_OCCUPIED` | `— / 28.7% / 35.7%` | `— / 0.065 / 0.129` | `— / 0 / 1` (`-50`) |
| `wlan0_chain1` | `DYNAMIC_MOVEMENT` | `22.3% / 31.3% / 33.3%` | **`6.574 / 2.767 / 9.006`** | `29 / 10 / 20` |
| `wlan1_chain0` | `STATIC_EMPTY` | `0% / 0% / 0%` | `0.858 / 0.416 / 0.051` | `3 / 1 / 0` |
| `wlan1_chain0` | `STATIC_OCCUPIED` | `— / 0% / 0%` | `— / 0.281 / 0.245` | `— / 0 / 0` |
| `wlan1_chain0` | `DYNAMIC_MOVEMENT` | `0% / 0% / 0%` | **`2.830 / 2.483 / 1.287`** | `2 / 5 / 8` |
| `wlan1_chain1` | `STATIC_EMPTY` | `0% / 0% / 0%` | `0.628 / 0.363 / 0.182` | `1 / 1 / 1` |
| `wlan1_chain1` | `STATIC_OCCUPIED` | `— / 0% / 0%` | `— / 0.426 / 0.568` | `— / 1 (-65) / 1 (-70)` |
| `wlan1_chain1` | `DYNAMIC_MOVEMENT` | `0% / 0% / 0%` | **`12.589 / 2.535 / 1.371`** | `3 (-89..-93) / 0 / 1 (-65)` |

* **Campioni mancanti:** `wlan0_chain1` manca sistematicamente nel **`22%–36%`** dei campioni in *tutte* le condizioni (frame `1-SS`), mentre `wlan1` ha `0%` mancanze (`300/300`).
* **Ripetibilità incremento di varianza (`B/A` e `B/C`):** confermata in **tutte e tre le campagne** indipendentemente dall'ordine `ABC` o `CBA`:
  * `B/A` su `wlan0_chain0`: `11.38×` (`run1`), `12.76×` (`run2`), `16.94×` (`run3`).
  * `B/A` su `wlan1_chain0`: `3.30×` (`run1`), `5.97×` (`run2`), `25.13×` (`run3`).
  * `B/A` su `wlan1_chain1`: `20.05×` (`run1`), `6.99×` (`run2`), `7.55×` (`run3`).
  * `B/C` (`DYNAMIC_MOVEMENT / STATIC_OCCUPIED`): `11.31× / 14.74×` (`wlan0_c0`), `8.83× / 5.26×` (`wlan1_c0`), `5.95× / 2.42×` (`wlan1_c1`).

### 9.2 Generalizzazione cieca: Intel vs Netgear vs Fusione (`wifi_only`), calibrati SOLO su `run1/STATIC_EMPTY`

| Modalità · Rilevatore | `run2 A` (vuota) | `run2 C` (immobile) | `run2 B` (movimento) | `run3 C` (immobile) | `run3 B` (movimento) | `run3 A` (vuota) | `baseline_train` FPR | `baseline_val` FPR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`wifi_only` · `AdaptiveZ_rolling`** | `0.33%` (`1` ep) | `0.00%` (`0` ep) | **`23.67%`** (`9` ep) | `4.00%` (`2` ep) | **`45.33%`** (`8` ep) | `0.67%` (`2` ep) | `4.33%` (`8` ep) | `81.00%` (`9` ep) |
| **`wifi_only` · `EWMA`** | `0.00%` (`0` ep) | `0.00%` (`0` ep) | **`33.33%`** (`8` ep) | `8.67%` (`2` ep) | **`40.33%`** (`6` ep) | `2.67%` (`1` ep) | `19.33%` (`8` ep) | `81.67%` (`3` ep) |
| **`wifi_only` · `CUSUM`** | `0.00%` (`0` ep) | `0.00%` (`0` ep) | **`54.67%`** (`5` ep) | `17.00%` (`2` ep) | **`67.00%`** (`4` ep) | `2.00%` (`1` ep) | `39.33%` (`4` ep) | `90.67%` (`2` ep) |
| **`wifi_only` · `IsolationForest`** | `0.33%` (`1` ep) | `0.00%` (`0` ep) | **`20.33%`** (`20` ep) | `1.00%` (`2` ep) | **`15.33%`** (`8` ep) | `0.00%` (`0` ep) | `1.67%` (`3` ep) | `40.67%` (`21` ep) |
| `wlan0_only` · `EWMA` | `0.00%` (`0` ep) | `0.00%` (`0` ep) | `26.00%` (`5` ep) | `4.00%` (`1` ep) | `40.00%` (`5` ep) | `0.00%` (`0` ep) | `29.33%` (`12` ep) | `77.33%` (`3` ep) |
| `wlan1_only` · `EWMA` | `0.00%` (`0` ep) | `0.00%` (`0` ep) | `14.33%` (`6` ep) | `4.67%` (`1` ep) | `7.00%` (`4` ep) | `3.00%` (`1` ep) | `4.67%` (`2` ep) | `27.67%` (`12` ep) |
| `wlan1_only` · `AdaptiveZ_rolling` | `1.00%` (`2` ep) | `0.33%` (`1` ep) | `8.33%` (`10` ep) | `4.00%` (`1` ep) | `3.33%` (`6` ep) | `1.33%` (`1` ep) | `6.00%` (`5` ep) | **`8.00%`** (`11` ep) |

### 9.3 Persistenza e recupero di `CUSUM` nelle transizioni reali
* **`run2` (`B -> C`, `DYNAMIC_MOVEMENT -> STATIC_OCCUPIED`):** `wifi_only` entra in `C` a `49.27×` soglia e rientra sotto soglia in **`9.2 s`** (`wlan0_only`: `10.6 s`; `wlan1_only`: `0.0 s`); tasso di allarme nella seconda metà di `C` = **`0.0%`**.
* **`run3` (`B -> A`, `DYNAMIC_MOVEMENT -> STATIC_EMPTY`):** `wifi_only` entra in `A` a `45.49×` soglia e rientra sotto soglia in **`7.8 s`** (`wlan0_only`: `8.6 s`; `wlan1_only`: `0.0 s`); tasso di allarme nella seconda metà di `A` = **`0.0%`**.

### 9.4 Sintesi scientifica onesta (limiti e capacità dimostrate)
1. **Rilevamento del movimento (`DYNAMIC_MOVEMENT`) — dimostrato e ripetibile su 3 campagne (`ABC` e `CBA`) a soglie fisse:** la fusione `wifi_only` supera nettamente la singola scheda `wlan1_only` in sensibilità cieca (`15.3%–67.0%` vs `3.3%–16.3%` in `run3`; `sess_ge10% = True` su `6/6` rilevatori in `run2` e `run3`), mantenendo `0.0%–2.7%` FPR su `STATIC_EMPTY` nelle campagne controllate.
2. **Sensibilità alla deriva di lungo periodo su `wlan0`:** su una baseline statica più distante nel tempo (`baseline_val_60s`, dove `wlan0` aveva subito uno shift di `-3.78 dB`), i rilevatori non adattivi su `wlan0`/`wifi_only` salgono a `41%–91%` FPR, mentre `wlan1_only` + `AdaptiveZ_rolling` resta a `8.0%`. Per esercizio continuativo serve quindi ri-ancoraggio periodico lento o gestione separata della deriva di `wlan0`.
3. **Presenza statica (`STATIC_OCCUPIED` vs `STATIC_EMPTY`) — NON risolta in modo affidabile:** benché `wlan1_chain1` e `wlan0_chain0` mostrino in `run2` e `run3` un lieve shift medio coerente (`~1–1.5 dB`), tale variazione rientra ampiamente nella deriva naturale inter-sessione (`-3.78 dB`) e non attiva in modo affidabile i rilevatori (`0%–4%` su `AdaptiveZ_rolling`/`IsolationForest`). Il sistema rileva **movimento fisico nel campo multipath**, non presenza umana immobile.
