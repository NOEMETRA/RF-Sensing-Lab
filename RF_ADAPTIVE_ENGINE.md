# RF Adaptive Engine — Motore a doppia scala temporale e fusione adattiva

**Data:** 2026-12-12  
**Perimetro:** ThinkPad X260 (`Intel 8260 wlan0` + `MediaTek MT7925U wlan1` + `ZTE MF17A` escluso dal rilevatore rapido). Nessuna rete neurale; metodi statistici robusti (MAD, normalizzazione differenziale, Huber clipping, EWMA, CUSUM, pesatura adattiva).  
**Avvertenza metodologica:** tutti i confronti numerici riportati in questo documento usano i dataset esistenti (`baseline_train_60s`, `baseline_val_60s`, `run1`, `run2`, `run3`) come **benchmark di sviluppo** rispetto ai rilevatori originali (che restano invariati in [detectors.py](poc/detectors.py)). Questi dataset **non costituiscono prova cieca definitiva** per il nuovo motore: a tale scopo è predisposta la suite holdout separata in Sezione 5.

---

## 1. Architettura del motore (`DualTimescaleAdaptiveEngine`)

Implementato in [adaptive_engine.py](poc/adaptive_engine.py):

### A. Doppia scala temporale & protezione della baseline
* **Rilevatore rapido (`fast_score`):** combina EWMA rapida ($\lambda = 0.35$) e CUSUM rapido a decadimento breve ($\gamma = 0.72$) su feature **invarianti alla deriva DC** (varianza locale trimmed-1 a finestra corta $W=10$, derivata temporale NaN-aware, fluttuazione sbilanciamento $c_0 - c_1$, varianza ACK `wlan1`, calo `rx_mcs`, più contributo differenziale $|x_t - \mu_{slow,t}|/s_{slow,t}$ pesato al ribasso in assenza di varianza dinamica).
* **Rilevatore lento della deriva (`drift_score`):** aggiorna $\mu_{slow,c,t}$ e $s_{slow,c,t}$ ($\alpha_{\mu}=0.04$, $\alpha_s=0.02$) con clipping Huber ($\pm 3.5\,s_{slow}$) e misura la distanza RMS normalizzata rispetto al riferimento iniziale ($\mu_{ref,c}$), segnalando `DRIFT_TRACKING` senza generare allarmi rapidi di movimento.
* **Protezione della baseline (`baseline_frozen`):**
  * Durante `EVENT` (isteresi $\theta_{low} = 0.80\,\theta_{high}$, `recovery_hold=2`), l'aggiornamento di $\mu_{slow}, s_{slow}$ è **congelato** per evitare che il movimento venga assorbito nella baseline.
  * Nei primi campioni di sessione e tramite anti-deadlock dopo `max_freeze_samples = 40` (`8 s`), evita il blocco permanente in presenza di step DC statici tra sessioni distanti.

### B. Qualità dei sensori, gestione mancanze e stato `UNCERTAIN`
* **Zero artefatti da imputazione:** le catene mancanti (es. `wlan0_chain1` assente sul `22%–36%` dei campioni per frame `1-SS`) **non vengono forward-fillate**: derivate e varianze sono calcolate solo su campioni validi adiacenti ($\Delta t \le 1.5\text{ s}$) e il peso della catena assente è azzerato al passo $t$ rinormalizzando sulle catene affidabili.
* **Controllo outlier:** la varianza a finestra corta rimuove il singolo campione più estremo quando $n \ge 5$ (soppressione glitch 1-frame tipo `-95 dBm`), mentre il clipping Huber protegge la baseline lenta.
* **Pesatura adattiva:** $w_{c,t} \propto \text{presence}_{c,t} / \max(s_{slow,c,t}, 0.5)$ sulle sole catene con $\text{presence} \ge 0.30$.
* **Separazione traffico vs RF:** calcola `traffic_confound_score` da `tx/rx_duration_us`, cali `beacon_rx` e transizioni `rx_nss`, attenuando (×0.7) e classificando `TRAFFIC_CONFOUNDED` eventuali picchi confinati a una sola catena durante burst di traffico.
* **Stato `UNCERTAIN`:** se le catene affidabili scendono sotto `min_reliable_chains = 2`, il motore sospende gli aggiornamenti e dichiara `state = "UNCERTAIN"` anziché emettere falsi allarmi o falsi `QUIET`.

---

## 2. Risultati sul benchmark di sviluppo (confronto con i rilevatori originali)

Script: [validate_adaptive.py](poc/validate_adaptive.py) · Dati completi: [adaptive_dev_benchmark.json](evidence/adaptive_dev_benchmark.json) · Grafico: [adaptive_benchmark_comparison.png](evidence/adaptive_benchmark_comparison.png)

### 2.1 Falsi positivi, sensibilità al movimento e ablazione delle feature (calibrazione su `run1_static`)

| Dataset (60 s @ 5 Hz) | Orig `EWMA` (`wifi_only`) | Orig `CUSUM` (`wifi_only`) | Adaptive `raw_rssi_only` | Adaptive `differential_mad` | Adaptive **`full`** |
|---|---:|---:|---:|---:|---:|
| `baseline_train_60s` (statica) | `19.33%` (`8` ep) | `39.33%` (`4` ep) | `8.33%` (`3` ep) | **`0.00%`** (`0` ep) | **`0.00%`** (`0` ep) |
| `baseline_val_60s` (deriva `-3.8 dB` + prox. `wlan0`) | `81.67%` (`3` ep) | `90.67%` (`2` ep) | `60.00%` (`6` ep) | **`0.00%`** (`0` ep) | `64.67%` (`4` ep) |
| `run1_static` (`STATIC_EMPTY`) | `0.67%` (`1` ep) | `0.33%` (`1` ep) | `1.00%` (`1` ep) | **`0.00%`** (`0` ep) | **`0.00%`** (`0` ep) |
| `run2_static` (`STATIC_EMPTY`) | `0.00%` (`0` ep) | `0.00%` (`0` ep) | `0.00%` (`0` ep) | **`0.00%`** (`0` ep) | **`0.00%`** (`0` ep) |
| `run2_occupied` (`STATIC_OCCUPIED`) | `0.00%` (`0` ep) | `0.00%` (`0` ep) | `1.33%` (`1` ep) | **`0.00%`** (`0` ep) | **`0.00%`** (`0` ep) |
| `run3_occupied` (`STATIC_OCCUPIED`) | `8.67%` (`2` ep) | `17.00%` (`2` ep) | `20.67%` (`6` ep) | **`0.00%`** (`0` ep) | **`0.00%`** (`0` ep) |
| `run3_static` (`STATIC_EMPTY`) | `2.67%` (`1` ep) | `2.00%` (`1` ep) | `0.00%` (`0` ep) | **`0.00%`** (`0` ep) | **`0.00%`** (`0` ep) |
| `run1_dynamic` (`DYNAMIC_MOVEMENT`) | `56.67%` | `92.33%` | `25.33%` | `19.67%` | **`43.67%`** (`6` ep) |
| `run2_dynamic` (`DYNAMIC_MOVEMENT`) | `33.33%` | `54.67%` | `12.00%` | `5.00%` | **`22.67%`** (`4` ep) |
| `run3_dynamic` (`DYNAMIC_MOVEMENT`) | `40.33%` | `67.00%` | `11.67%` | `8.00%` | **`20.33%`** (`3` ep) |

* **Riduzione FP:** su **tutte e 6 le sessioni statiche/immobili controllate** (`baseline_train`, `run1_static`, `run2_static`, `run2_occupied`, `run3_occupied`, `run3_static`), `Adaptive full` azzera completamente i falsi positivi (**`0.00%`** su `1.800` campioni), eliminando i `8.67%–39.33%` degli originali su `baseline_train` e `run3_occupied`.
* **Interpretazione di `baseline_val_60s`:** `differential_mad` abbatte la deriva DC a **`0.00%`** (`drift_score_mean = 3.821`), ma riduce la sensibilità sul movimento (`5%–8%`). `Adaptive full` conserva `20.3%–43.7%` sul movimento e scende su `baseline_val_60s` (`64.7%` vs `81.7%`/`90.7%`) perché `baseline_val_60s` contiene reale fluttuazione di varianza su `wlan0` (`std = 4.21 dB` a operatore davanti al PC, mentre su `w1_c0_only` è `0.00%`).

### 2.2 Recupero post-evento e stabilità su 5 minuti di sessioni distanti
* **Tempo di rientro post-evento (`run2 B->C` e `run3 B->A`):**
  * Originale `CUSUM` (`wifi_only`): **`9.2 s`** (`B->C`) e **`7.8 s`** (`B->A`).
  * `DualTimescaleAdaptiveEngine (full)`: **`0.0 s`** in entrambi i casi (`entry_fast_norm = 0.416` e `0.186`, `post_segment_alarm_rate = 0.0%`).
* **Stabilità su 5 minuti concatenati (`base_tr -> base_va -> r1_stat -> r2_stat -> r3_stat`):**
  * `Orig CUSUM`: `41.47%` | `Orig EWMA`: `26.07%` | **`Adaptive full`: `12.87%`** (`0.0%` sui 4 minuti controllati, `drift_score_max = 4.24`).

### 2.3 Contributo individuale delle catene MIMO e robustezza ai campioni mancanti
* **Contributo per catena (`baseline_val` / `run2_static` / `run2_dyn` / `run3_dyn`):**
  * `w0_c0_only`: `48.7% / 0.0% / 13.0% / 13.7%`
  * `w0_c1_only`: `35.7% / 0.0% / 8.0% / 14.0%` (`run3_occupied`: `1.3%`)
  * `w1_c0_only`: `0.0% / 0.0% / 7.7% / 6.0%`
  * `w1_c1_only`: `3.7% / 0.0% / 1.3% / 1.7%`
  * `wlan0_2chains`: `38.3% / 0.0% / 26.3% / 21.7%` | `wlan1_2chains`: `7.3% / 0.0% / 7.0% / 2.3%`
  * `fusion_4chains`: `64.7% / 0.0% / 22.7% / 20.3%` (`0.0%` anche su `run2_occupied` e `run3_occupied`).
* **Stress test campioni mancanti (`run2`):**
  * Dropout `0%`: `static = 0.0%`, `dynamic = 22.7%`, `UNCERTAIN = 0.0%`.
  * Dropout `20%`: `static = 0.67%`, `dynamic = 26.7%`, `UNCERTAIN = 4.3%–6.7%`.
  * Dropout `40%`: `static = 0.0%`, `dynamic = 5.3%`, `UNCERTAIN = 23.0%–28.0%`.
  * Dropout `60%` / `85%`: `static = 0.0%`, **`UNCERTAIN` sale a `67.3%–68.3%` / `99.7%–100%`** evitando falsi allarmi o stime spurie.

---

## 3. Test automatici (`pytest`)

Tutti i **12 test** (`7` esistenti + `5` dedicati al nuovo motore e al valutatore holdout in [test_adaptive_engine.py](tests/test_adaptive_engine.py)) risultano superati (`12 passed in 19.06s`):
* `test_slow_drift_tracked_without_fast_false_alarms`
* `test_baseline_frozen_during_motion_and_fast_recovery`
* `test_missing_samples_no_artifacts_and_uncertain_state`
* `test_single_sample_outlier_does_not_corrupt_baseline`
* `test_holdout_evaluator_separately`

---

## 4. Campagne holdout indipendenti predisposte (separate dallo sviluppo)

Per validare in modo davvero cieco il nuovo motore senza riutilizzare i dati di sviluppo (`run1..run3`), è pronto il protocollo separato in [holdout_eval_protocol.json](campaigns/holdout_eval_protocol.json) e il runner dedicato [run_holdout.py](poc/run_holdout.py) (salva in `evidence/holdout/<holdout_id>/`):

```bash
# Campagna holdout indipendente ABC
python3 poc/run_holdout.py --holdout-id holdout_abc_1 --order ABC

# Campagna holdout inversa CBA
python3 poc/run_holdout.py --holdout-id holdout_cba_1 --order CBA
```
