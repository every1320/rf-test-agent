## [1] What can you measure?
Tools: ['list_capabilities']

■ Power amplifier (PA) [pa] — 5 parts
  · PA-A 1.8–2.7 GHz — 29.8 dB gain · 6.2 dB NF · 32.5 dBm P1dB · 46 dBm OIP3 · 5.0 V/545 mA
  · PA-B 0.4–10 GHz — 14.5 dB gain · 31.5 dBm Psat · 29 dBm P1dB · 42 dBm OIP3 · 12.0 V/385 mA
  · PA-C 6–18 GHz — 20 dB gain · 40 dBm Psat · 39.5 dBm OIP3 · 28.0 V/680 mA +gate
  · PA-D 24–34 GHz — 23 dB gain · 34 dBm Psat · 39 dBm OIP3 · 5.5 V/1300 mA +gate
  · PA-E 37–40 GHz — 24 dB gain · 32 dBm Psat · 31.5 dBm P1dB · 40 dBm OIP3 · 6.0 V/1200 mA +gate
  Routines:
   - amp_amam_ampm: AM-AM / AM-PM (VNA power sweep) — AM-AM, AM-PM
   - amp_bias_tune: Gate-bias tuning (target Idq) — Idq vs Vgg, Gate voltage for target Idq
   - amp_evm_aclr: Modulated (EVM, ACLR, OFDM) — EVM, ACLR, Max Pout @ EVM spec
   - amp_freq_sweep: Gain & high-drive output vs frequency — Gain vs frequency, Pout(high drive) vs frequency
   - amp_harmonics: Harmonics — 2nd harmonic, 3rd harmonic
   - amp_imd3: Two-tone IMD (IMD3, OIP3, IIP3) — IMD3, OIP3, IIP3
   - amp_loadpull: Load-pull (Pout & PAE contours) — Load-pull Pout contour, Load-pull PAE contour, Γopt (power/PAE)
   - amp_nf: Noise figure (Y-factor) — Noise figure, Gain (noise mode)
   - amp_power_sweep: CW power sweep (P1dB, Psat, PAE) — Gain, P1dB, Psat, PAE, Drain efficiency, Idd vs Pout
   - amp_sparams: Small-signal S-parameters & stability — Gain, Gain flatness, Input/Output return loss, Isolation, Stability (K, μ)
   - dc_bias: Bias on & DC current — DC current (quiescent), Bias sequencing
  Test plans: pa_tx_full
■ Low-noise amplifier (LNA) [lna] — 5 parts
  · LNA-A 0.4–4 GHz — 18.4 dB gain · 0.75 dB NF · 19.8 dBm P1dB · 33.5 dBm OIP3 · 5.0 V/58 mA
  · LNA-B 0.4–10 GHz — 19.5 dB gain · 1.1 dB NF · 33 dBm OIP3 · 5.0 V/65 mA
  · LNA-C 0.4–20 GHz — 15 dB gain · 1.8 dB NF · 17.5 dBm Psat · 14.5 dBm P1dB · 29 dBm OIP3 · 7.0 V/70 mA
  · LNA-D 13–20 GHz — 25.5 dB gain · 1.3 dB NF · 23 dBm Psat · 18 dBm P1dB · 30 dBm OIP3 · 3.5 V/105 mA +gate
  · LNA-E 23–31 GHz — 27 dB gain · 1.6 dB NF · 10 dBm P1dB · 21.5 dBm OIP3 · 2.0 V/25 mA
  Routines:
   - amp_bias_tune: Gate-bias tuning (target Idq) — Idq vs Vgg, Gate voltage for target Idq
   - amp_freq_sweep: Gain & high-drive output vs frequency — Gain vs frequency, Pout(high drive) vs frequency
   - amp_harmonics: Harmonics — 2nd harmonic, 3rd harmonic
   - amp_imd3: Two-tone IMD (IMD3, OIP3, IIP3) — IMD3, OIP3, IIP3
   - amp_nf: Noise figure (Y-factor) — Noise figure, Gain (noise mode)
   - amp_noise_params: Noise parameters (source-pull) — Fmin, Γ

## [2] Which phase shifters do you have?
Tools: ['list_parts']

■ Phase shifter
  · PS-A (Virtual) 0.7–1 GHz — analog 0–15 V · 1.2 dB IL
  · PS-B (Virtual) 1.2–1.4 GHz — 6bit · 1.2° RMS · 5 dB IL
  · PS-C (Virtual) 3–6 GHz — 6bit · 4° RMS · 8 dB IL
  · PS-D (Virtual) 9–12.5 GHz — 6bit · 4.5° RMS · 7 dB IL
  · PS-E (Virtual) 6–18 GHz — 6bit · 4° RMS

## [3] Show me the PA-C datasheet specs
Tools: ['part_info']

**PA-C** (Virtual) 6–18 GHz 10 W GaN PA (die, 28 V, negative gate) · 6–18 GHz
- gain_db: min 17.0, typ 20.0, note min 17–19 dB depending on band
- psat_dbm: typ 40.0
- oip3_dbm: typ 39.5, note 28 dBm/tone
- gain_tc: typ -0.023
- idq_ma: typ 680
- spec source: public datasheet values (anonymized virtual part)
- assumed: supplies.VGG.nom, supplies.VGG.vp, supplies.VDD.max, abs_max.pin_dbm, model.ampm_deg, model.eta_sat, model.nf_min_db

## [4] PA-A CW power sweep at 2.14 GHz from -30 to 0 dBm in 0.5 dB steps
Tools: ['run_measurement']

**CW power sweep (P1dB, Psat, PAE)** — PA-A #SN0001 (result #0, virtual 21.5 s)
- gain_ss_dB: 29.8955
- IP1dB_dBm: None
- OP1dB_dBm: None
- OP3dB_dBm: None
- Pout_max_dBm: 29.6779
- PAE_max_pct: 21.1235
- DE_at_Pout_max_pct: 21.1462
- Idd_q_mA: 544.82
- datasheet gain_db: REF (typ 29.8 dB; measured 29.8955) +0.10 vs typ 29.8 (median)
- note: Path-loss calibration run automatically (1 frequencies, pad 20 dB)
- note: 1 dB compression not reached -> raise the input upper limit (within guardrail and SG/booster limits)
- note: Max compression 0.2 dB -> Pout_max is a lower-bound estimate of Psat

## [5] PA-A CW power sweep from -30 to 0 dBm in 0.5 dB steps
Tools: ['run_measurement', 'run_plan']

Not run: the request is missing key conditions (freq).
**Plan sheet P001** — PA-A #SN0001 · Custom measurement
1. CW power sweep (P1dB, Psat, PAE) (`amp_power_sweep`)
   - conditions: freq=2.25 GHz (proposed); pin_start=-30 dBm; pin_stop=0 dBm; step=0.5 dB
   - bench setup (auto): tuner LOW (0.4–8 GHz) · bias VDD 5 V→CH1 (negative -> positive)

The 1 values marked '(proposed)' were not in your request and come from the part datasheet.
Proceed with this plan? (reply 'proceed', or tell me what to change)

---

**Plan run done** — 1 results, datasheet verdicts PASS 0 · FAIL 0 · REF 1
- #1 amp_power_sweep: gain_ss_dB 29.8979, IP1dB_dBm None, OP1dB_dBm None, OP3dB_dBm None
- integrated report: eval_results/reports/20261205_203023_874133/report.html

## [6] Check all TX performance of PA-D
Tools: ['propose_plan', 'run_plan']

**Plan sheet P002** — PA-D #SN0001 · PA TX full characterization
1. Bias on & DC current (`dc_bias`)
   - bench setup (auto): bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
2. Gate-bias tuning (target Idq) (`amp_bias_tune`)
   - conditions: idq_ma=1300 mA (proposed)
   - bench setup (auto): bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
3. Small-signal S-parameters & stability (`amp_sparams`)
   - conditions: start=16.8 GHz (proposed); stop=43.5 GHz (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
4. AM-AM / AM-PM (VNA power sweep) (`amp_amam_ampm`)
   - conditions: freq=26.5 GHz (proposed); p_start=-10 dBm (proposed); p_stop=8 dBm (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
5. Two-tone IMD (IMD3, OIP3, IIP3) (`amp_imd3`)
   - conditions: freq=26.5 GHz (proposed); spacing=10 MHz (proposed); pin_start=-15 dBm (proposed); pin_stop=5 dBm (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · output pad 20 dB · bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
6. CW power sweep (P1dB, Psat, PAE) (`amp_power_sweep`)
   - conditions: freq=26.5 GHz (proposed); pin_start=-10 dBm (proposed); pin_stop=15 dBm (proposed); step=0.5 dB (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · output pad 20 dB · SG booster (+30 dB) · bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
7. Gain & high-drive output vs frequency (`amp_freq_sweep`)
   - conditions: start=24 GHz (proposed); stop=34 GHz (proposed); pin_sat=15 dBm (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · output pad 20 dB · SG booster (+30 dB) · bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
8. Harmonics (`amp_harmonics`)
   - conditions: freq=26.5 GHz (proposed); pin=11 dBm (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · output pad 20 dB · SG booster (+30 dB) · bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)
9. Modulated (EVM, ACLR, OFDM) (`amp_evm_aclr`)
   - conditions: freq=26.5 GHz (proposed); modulation=QAM64 (proposed); bw=100 MHz (proposed); evm_spec=8 % (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · output pad 20 dB · SG booster (+30 dB) · bias VGG -0.8 V→CH4, VDD 5.5 V→CH1 (gate -> drain -> gate nominal)

The 23 values marked '(proposed)' were not in your request and come from the part 

## [7] Measure LNA-D NF from 13 to 20 GHz
Tools: ['run_measurement']

**Noise figure (Y-factor)** — LNA-D #SN0001 (result #12, virtual 73.3 s)
- NF_dB@spec_mid: 1.3936
- NF_max_dB: 1.4712
- NF_min_dB: 1.385
- gain_dB@spec_mid: 26.1081
- datasheet nf_db: REF (typ 1.3 dB; measured 1.4046) +0.10 vs typ 1.3 (median)

## [8] Measure LNA-A NF at 0.5 GHz
Tools: ['run_measurement']

**Noise figure (Y-factor)** — LNA-A #SN0001 (result #13, virtual 12.4 s)
- NF_dB@spec_mid: 0.8676
- NF_max_dB: 0.8676
- NF_min_dB: 0.8676
- gain_dB@spec_mid: 18.2746
- datasheet nf_db: REF (typ 0.75 dB; measured 0.8676) +0.12 vs typ 0.75 (median)

## [9] Measure LNA-E IIP3
Tools: ['run_measurement', 'run_plan']

Not run: the request is missing key conditions (freq, spacing, pin_start, pin_stop).
**Plan sheet P003** — LNA-E #SN0001 · Custom measurement
1. Two-tone IMD (IMD3, OIP3, IIP3) (`amp_imd3`)
   - conditions: freq=27 GHz (proposed); spacing=10 MHz (proposed); pin_start=-42 dBm (proposed); pin_stop=-22 dBm (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · output pad 0 dB · bias VDD 2 V→CH1 (negative -> positive)

The 4 values marked '(proposed)' were not in your request and come from the part datasheet.
Proceed with this plan? (reply 'proceed', or tell me what to change)

---

**Plan run done** — 1 results, datasheet verdicts PASS 0 · FAIL 0 · REF 1
- #14 amp_imd3: OIP3_dBm 20.9318, IIP3_dBm -6.0939, IM3_dBc@max_drive 36.5688, gain_dB 27.0258
- integrated report: eval_results/reports/20261205_203054_323179/report.html

## [10] Measure PA-E harmonics at 38 GHz
Tools: ['run_measurement', 'run_plan']

Not run: the request is missing key conditions (pin).
**Plan sheet P004** — PA-E #SN0001 · Custom measurement
1. Harmonics (`amp_harmonics`)
   - conditions: freq=38 GHz; pin=8 dBm (proposed)
   - bench setup (auto): tuner HIGH (6–50 GHz) · output pad 20 dB · bias VGG -0.9 V→CH4, VDD 6 V→CH1 (gate -> drain -> gate nominal)

The 1 values marked '(proposed)' were not in your request and come from the part datasheet.
Proceed with this plan? (reply 'proceed', or tell me what to change)

---

**Plan run done** — 1 results, datasheet verdicts PASS 0 · FAIL 0 · REF 0
- #15 amp_harmonics: Pout_fund_dBm 31.1153, H2_dBc None, H3_dBc None
- integrated report: eval_results/reports/20261205_203054_406874/report.html

## [11] Measure FLT-C insertion loss and rejection from 1 to 4 GHz
Tools: ['run_measurement']

**Filter passband, return loss & rejection** — FLT-C #SN0001 (result #17, virtual 37.5 s)
- IL_worst_passband_dB: 2.0142
- IL_mean_passband_dB: 1.8271
- IL_min_dB: 1.7439
- RL_worst_passband_dB: 17.1272
- BW_3dB_MHz: 332.3326
- f_center_GHz: 2.4744
- rej_db_min_in_spec_range: 34.5637
- datasheet il_db: PASS (typ 2 / max 2.9 dB; measured 2.0142) 
- datasheet rej_db: REF (min 20 dB; measured 34.5637) no verdict: conditions differ (if they matched: PASS: within limit)
- note: Part of the measurement range 1.000–4.000 GHz is outside the FLT-C operating band 2.4–2.55 GHz (measured as out-of-band behaviour; excluded from spec judgment)
- note: VNA 2-port calibration: 1.000–4.000 GHz, 1601 pts (ECal, reference plane = DUT ports)

## [12] Measure FLT-E group delay from 26 to 30 GHz
Tools: ['run_measurement']

**Filter group delay** — FLT-E #SN0001 (result #18, virtual 40.1 s)
- GD_mean_ns: 0.5054
- GD_variation_ps: 256.045
- note: Part of the measurement range 26.000–30.000 GHz is outside the FLT-E operating band 26.5–29.5 GHz (measured as out-of-band behaviour; excluded from spec judgment)
- note: VNA 2-port calibration: 26.000–30.000 GHz, 801 pts (ECal, reference plane = DUT ports)

## [13] Measure PS-C phase-state RMS error from 3 to 6 GHz
Tools: ['run_measurement']

**Digital phase states (all states)** — PS-C #SN0001 (result #19, virtual 34.9 s)
- RMS_phase_err_deg_max: 5.244
- RMS_amp_err_dB_max: 0.2047
- IL_ref_dB@mid: 7.8168
- IL_worst_dB: 7.977
- IL_var_pm_dB_max: 0.3671
- phase_err_max_deg: 5.6131
- phase_err_min_deg: -11.626
- datasheet rms_phase_err_deg: REF (typ 4 °; measured 4.0224) +0.02 vs typ 4 (median)
- datasheet il_db: REF (typ 8 dB; measured 7.5526) -0.45 vs typ 8 (median)
- note: VNA 2-port calibration: 3.000–6.000 GHz, 5 pts (ECal, reference plane = DUT ports)

## [14] Measure the PS-A phase curve
Tools: ['run_measurement', 'run_plan']

Not run: the request is missing key conditions (freq, v_start, v_stop, step).
**Plan sheet P005** — PS-A #SN0001 · Custom measurement
1. Analog phase curve (phase vs control V) (`ps_analog`)
   - conditions: freq=775 MHz (proposed); v_start=0 V (proposed); v_stop=15 V (proposed); step=0.5 V (proposed)
   - bench setup (auto): tuner LOW (0.4–8 GHz)

The 4 values marked '(proposed)' were not in your request and come from the part datasheet.
Proceed with this plan? (reply 'proceed', or tell me what to change)

---

**Plan run done** — 1 results, datasheet verdicts PASS 2 · FAIL 0 · REF 0
- #20 ps_analog: phase_range_deg@freq 206.4661, phase_range_min_deg 197.8336, sens_max_deg_per_V 38.4673, sens_mean_deg_per_V 13.7644
- integrated report: eval_results/reports/20261205_203054_529369/report.html

## [15] Measure SW-B isolation from 0.1 to 20 GHz
Tools: ['run_measurement']

**Switch IL, isolation & return loss per path** — SW-B #SN0001 (result #21, virtual 460.5 s)
- IL_worst_dB: 1.3963
- IL_path_spread_dB: 0.194
- ISO_worst_dB: 44.3823
- RL_on_worst_dB: 15.1356
- RL_off_worst_dB: 16.0223
- off_port_type: absorptive (terminated)
- datasheet il_db: REF (typ 0.9/1.2 (per segment) dB; measured 1.2128) max deviation from typ +0.31
- datasheet iso_db: REF (typ 54/47 (per segment) dB; measured 47.9198) max deviation from typ -6.08
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)
- note: VNA 4-port calibration: 0.100–20.000 GHz, 201 pts (ECal, reference plane = DUT ports)

## [16] Measure SW-E switching time at 4 GHz
Tools: ['run_measurement']

**Switching time (SA zero-span)** — SW-E #SN0001 (result #22, virtual 21.0 s)
- tON_ns: 614.4
- tRISE_ns: 206.4
- tOFF_ns: 607.2
- tFALL_ns: 199.2
- note: Path-loss calibration run automatically (1 frequencies, pad 0 dB)

## [17] Measure ATT-A attenuation states at 1 GHz
Tools: ['run_measurement']

**Digital attenuation states (all states)** — ATT-A #SN0001 (result #23, virtual 37.2 s)
- IL_ref_dB@mid: 1.3287
- range_dB: 31.736
- state_err_max_dB: 0.102
- step_err_max_dB: 0.149
- rel_phase_max_deg: 3.8918
- datasheet il_db: REF (typ 1.1 dB; measured 1.3287) +0.23 vs typ 1.1 (median)
- datasheet range_db: REF (typ 31.75 dB; measured 31.736) -0.01 vs typ 31.75 (median)
- datasheet step_err_db: REF (typ 0.1 dB; measured 0.149) +0.05 vs typ 0.1 (median)
- note: VNA 2-port calibration: 1.000–1.001 GHz, 2 pts (ECal, reference plane = DUT ports)

## [18] Measure DIV-E amplitude unbalance from 1 to 40 GHz
Tools: ['run_measurement']

**Divider S-parameters (split loss, unbalance, isolation)** — DIV-E #SN0001 (result #24, virtual 57.5 s)
- split_dB: 3.0103
- IL_above_split_worst_dB: 2.2472
- amp_unbal_max_dB: 0.3921
- phase_unbal_max_deg: 5.9478
- isolation_worst_dB: 14.2527
- VSWR_max: 1.437
- datasheet il_db: REF (typ 1.5 dB; measured 1.4841) -0.02 vs typ 1.5 (median)
- datasheet iso_db: REF (typ 20 dB; measured 16.9852) -3.01 vs typ 20 (median)
- datasheet vswr: REF (typ 1.5; measured 1.3007) -0.20 vs typ 1.5 (median)
- note: VNA 4-port calibration: 1.000–40.000 GHz, 201 pts (ECal, reference plane = DUT ports)

## [19] Measure everything on DIV-B
Tools: ['propose_plan', 'run_plan']

**Plan sheet P006** — DIV-B #SN0001 · Power divider full characterization
1. Divider S-parameters (split loss, unbalance, isolation) (`div_sparams`)
   - conditions: start=200 MHz (proposed); stop=6.6 GHz (proposed)
   - bench setup (auto): tuner LOW (0.4–8 GHz) · 4-port VNA (P3/P4 -> other outputs)

The 2 values marked '(proposed)' were not in your request and come from the part datasheet.
Proceed with this plan? (reply 'proceed', or tell me what to change)

---

**Plan run done** — 1 results, datasheet verdicts PASS 0 · FAIL 0 · REF 4
- #25 div_sparams: split_dB 6.0206, IL_above_split_worst_dB 1.174, amp_unbal_max_dB 0.2311, phase_unbal_max_deg 2.8063
- integrated report: eval_results/reports/20261205_203054_745358/report.html

## [20] Measure LNA-A NF from 1 to 2 GHz at -40/25/85 °C
Tools: ['run_measurement']

**Temperature sweep (repeat another item)** — LNA-A #SN0001 (result #33, virtual 7088.5 s)
- NF_dB@spec_mid_delta_over_temp: 0.8474
- NF_max_dB_delta_over_temp: 0.851
- NF_min_dB_delta_over_temp: 0.8461
- gain_dB@spec_mid_delta_over_temp: 1.4955
- gain_tc_dB_per_C: -0.012

## [21] Recommend an LNA for 2 to 3 GHz with gain >= 15 dB and NF <= 1.5 dB
Tools: ['recommend_parts']

**Recommendation (lna, 2.0–3.0 GHz)**
- LNA-A (Virtual): gain_db 18.4(typ) margin +3.40; nf_db 0.75(typ) margin +0.75
- LNA-B (Virtual): gain_db 19.5(typ) margin +4.50; nf_db 1.1(typ) margin +0.40
- measured check LNA-A: {'gain_db': 18.489, 'nf_db': 0.756} -> meets requirements
- measured check LNA-B: {'gain_db': 19.595, 'nf_db': 1.192} -> meets requirements

## [22] Compare the PAs
Tools: ['compare_parts']

**pa comparison (datasheet)**
- pn PA-A, mfr Virtual, band 1.8–2.7 GHz, status Production, Gain dB 29.8, OP1dB dBm 32.5, OIP3 dBm 46, Idq mA 545, Supply VDD 5 V
- pn PA-B, mfr Virtual, band 0.4–10 GHz, status Recommended for new designs, Gain dB 14.5, OP1dB dBm 29, Psat dBm 31.5, OIP3 dBm 42, Idq mA 385, Supply VDD 12 V
- pn PA-C, mfr Virtual, band 6–18 GHz, status Production (die), Gain dB 20, Psat dBm 40, OIP3 dBm 39.5, Idq mA 680, Supply VGG -2.6 V, VDD 28 V
- pn PA-D, mfr Virtual, band 24–34 GHz, status Production, Gain dB 23, Psat dBm 34, OIP3 dBm 39, PAE % 23, Idq mA 1300, Supply VGG -0.8 V, VDD 5.5 V
- pn PA-E, mfr Virtual, band 37–40 GHz, status Production, Gain dB 24, OP1dB dBm 31.5, Psat dBm 32, OIP3 dBm 40, PAE % 18, Idq mA 1200, Supply VGG -0.9 V, VDD 6 V
Ranking: Gain dB: PA-A > PA-E > PA-D > PA-C > PA-B; OP1dB dBm: PA-A > PA-E > PA-B; Psat dBm: PA-C > PA-D > PA-E > PA-B; OIP3 dBm: PA-A > PA-B > PA-E > PA-C > PA-D; PAE %: PA-D > PA-E; Idq mA: PA-B > PA-A > PA-C > PA-E > PA-D
Datasheet typ values (min/max in brackets). Test conditions (frequency, bias) differ between parts; check them before comparing absolutely.

## [23] Show the lot yield for 20 units of LNA-B
Tools: ['lot_test']

**Lot test LNA-B × 20** — no limits -> distribution only
- NF_max_dB: μ 1.350, σ 0.039, range 1.282–1.424
- gain_dB@spec_mid: μ 19.526, σ 0.414, range 18.889–20.340

## [24] PA-A power sweep at 2.14 GHz from 0 to 20 dBm in 1 dB steps
Tools: ['run_measurement']

⚠ A safety guardrail blocked the measurement.
- reason: [DUT protection] PA-A expected input 20.0 dBm > recommended max 17.0 dBm (absolute max −3 dB)
- action: change the conditions to within the allowed range and ask again.

## [25] Measure PA-F
Tools: []

'PA-F' is not one of the 35 parts. Check the P/N, or ask 'Which Power amplifier (PA) do you have?' to see the list.

## [26] Measure LNA-D NF at 2.4 GHz
Tools: ['run_measurement', 'run_plan']

Requested frequency 2.4 GHz, 2.4 GHz is outside the LNA-D band (13–20 GHz). Confirm this is intended (no spec verdicts out of band).
**Plan sheet P007** — LNA-D #SN0001 · Custom measurement
1. Noise figure (Y-factor) (`amp_nf`)
   - conditions: start=2.4 GHz; stop=2.4 GHz
   - bench setup (auto): tuner LOW (0.4–8 GHz) · noise source 346CK01 · bias VG -0.46 V→CH4, VD 3.5 V→CH1 (gate -> drain -> gate nominal)
Proceed with this plan? (reply 'proceed', or tell me what to change)

---

**Plan run done** — 1 results, datasheet verdicts PASS 0 · FAIL 0 · REF 1
- #58 amp_nf: NF_dB@spec_mid 32.3531, NF_max_dB 32.3531, NF_min_dB 32.3531, gain_dB@spec_mid -22.8765
- integrated report: eval_results/reports/20261205_203055_297910/report.html

## [27] PA-C power sweep at 10 GHz from 5 to 27 dBm in 1 dB steps
Tools: ['run_measurement']

**CW power sweep (P1dB, Psat, PAE)** — PA-C #SN0001 (result #60, virtual 22.3 s)
- gain_ss_dB: 18.5897
- IP1dB_dBm: 11.7995
- OP1dB_dBm: 29.3892
- OP3dB_dBm: 37.5343
- Pout_max_dBm: 39.2613
- PAE_max_pct: 24.6218
- DE_at_Pout_max_pct: 26.1774
- Idd_q_mA: 760.01
- datasheet gain_db: PASS (min 17 / typ 20 dB; measured 18.5897) 
- datasheet psat_dbm: REF (typ 40 dBm; measured 39.2613) -0.74 vs typ 40 (median)
- note: Path-loss calibration run automatically (1 frequencies, pad 40 dB, booster)
- note: Gain compression 6.4 dB reached -> sweep stopped early (DUT protection)