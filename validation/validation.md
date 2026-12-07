# Measured vs model truth

- **28 of 28 checks pass**  (tolerances set at practical measurement-uncertainty level)
- Truth: computed directly from the DUT model / measured: SCPI → virtual instruments → path calibration → routine

| Group | Check | Truth | Measured | Error | Tolerance | Result |
|---|---|---|---|---|---|---|
| Calibration | Input path loss SG→DUT (2.14 GHz, low-band tuner) | 1.3892 dB | 1.4497 dB | +0.060 | ±0.2 | ✅ |
| PA PA-A | Small-signal gain @ 2.25 GHz | 29.6023 dB | 29.6229 dB | +0.021 | ±0.1 | ✅ |
| PA PA-A | OP1dB @2.14 GHz | 32.8645 dBm | 32.8144 dBm | -0.050 | ±0.35 | ✅ |
| PA PA-A | OIP3 (model 3rd-order term) | 46.8036 dBm | 46.7344 dBm | -0.069 | ±1.0 | ✅ |
| PA PA-C | Gate tuning Vgg (per-unit pinch-off spread) | -2.6 V | -2.6005 V | -0.001 | ±0.01 | ✅ |
| PA PA-C | Idq after tuning | 680.0 mA | 679.3046 mA | -0.695 | ±6.8 | ✅ |
| PA PA-C | Max output (booster drive, 40 dB pad) | 39.4042 dBm | 39.5584 dBm | +0.154 | ±0.4 | ✅ |
| LNA LNA-A | NF @ 0.8 GHz (346B noise source) | 0.7861 dB | 0.7483 dB | -0.038 | ±0.25 | ✅ |
| LNA LNA-D | NF @ 16 GHz (after gate tuning) | 1.2911 dB | 1.3083 dB | +0.017 | ±0.25 | ✅ |
| Filter FLT-D | IL @ 28.5 GHz (LTCC) | 1.8127 dB | 1.8131 dB | +0.001 | ±0.1 | ✅ |
| Filter FLT-E | Rejection @ 24 GHz (cavity, deep stopband) | 70.0499 dB | 71.0697 dB | +1.020 | ±1.5 | ✅ |
| Phase PS-D | RMS phase error @ 10.75 GHz | 4.0139 ° | 4.0156 ° | +0.002 | ±0.3 | ✅ |
| Phase PS-A | Analog phase range (0–15 V) | 202.4011 ° | 202.4069 ° | +0.006 | ±1.0 | ✅ |
| Switch SW-C | Path 1 IL @ 6 GHz | 2.4038 dB | 2.3769 dB | -0.027 | ±0.1 | ✅ |
| Switch SW-C | Worst isolation @ 6 GHz (8 paths × 7) | 30.435 dB | 30.129 dB | -0.306 | ±1.0 | ✅ |
| Switch SW-C | tON (SA zero-span) | 141.1721 ns | 140.4 ns | -0.772 | ±4.0 | ✅ |
| Atten ATT-B | Max state error @ 4 GHz | 0.4401 dB | 0.446 dB | +0.006 | ±0.05 | ✅ |
| Atten ATT-D | VVA range (0 → −3 V) | 31.8931 dB | 31.9114 dB | +0.018 | ±0.3 | ✅ |
| Divider DIV-D | Amplitude unbalance @ 22 GHz (8 outputs) | 0.1933 dB | 0.1921 dB | -0.001 | ±0.05 | ✅ |
| Divider DIV-D | Worst measured-pair isolation @ 22 GHz | 20.1862 dB | 20.1569 dB | -0.029 | ±0.5 | ✅ |
| Guardrail | PA overdrive blocked (recommended max 17 dBm) | 1  | 1  | +0.000 | ±0.5 | ✅ |
| Guardrail | Drain ON without gate bias blocked | 1  | 1  | +0.000 | ±0.5 | ✅ |
| Physics model | Drain without gate → DUT damage reproduced | 1  | 1  | +0.000 | ±0.5 | ✅ |
| Guardrail | Part swap refused while bias is ON | 1  | 1  | +0.000 | ±0.5 | ✅ |
| Spec judgment | Spec under assumed conditions → 'REF', not FAIL | 1  | 1  | +0.000 | ±0.5 | ✅ |
| Spec judgment | Matching conditions + above max → FAIL | 1  | 1  | +0.000 | ±0.5 | ✅ |
| Spec judgment | Temperature mismatch → 'REF' (no verdict) | 1  | 1  | +0.000 | ±0.5 | ✅ |
| Lot | PA-A gain σ (profile σ 0.4 dB) | 0.4 dB | 0.4002 dB | +0.000 | ±0.15 | ✅ |