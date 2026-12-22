# RF Test Agent — User Guide

## 1. Install (personal laptop, free)
1. Install Python 3.10 or later.
2. Get the code, create a virtual environment and install the packages:
   ```
   git clone https://github.com/every1320/rf-test-agent.git
   cd rf-test-agent
   python -m venv .venv
   .venv\Scripts\activate          (macOS/Linux: source .venv/bin/activate)
   pip install -r requirements.txt
   ```
3. Check the install:
   - `pytest -q` — 88 tests should pass.
   - `python tests/run_all_routines.py` — every routine on all 35 parts; all 158 runs should finish without error.

## 2. Parts and measurements
- `python -m rfagent.cli parts` lists the 35 parts in 7 families (PA-A … DIV-E) with band and key specs.
- `python -m rfagent.cli catalog --category switch --detail` lists routines and their parameters with unit, allowed range and whether the parameter is a key condition (*).
- Part profiles are in `rfagent/parts/*.yaml`:
  - `specs` — datasheet specs (min/typ/max)
  - `cond` — datasheet test conditions
  - `ds_rev` — spec source (public datasheet values; parts are anonymized)
  - `assumed` — values not found in the datasheet and assumed in the model
  - `sigma` — unit-to-unit spread

## 3. Confirm-first policy
The agent never fills in an unclear condition on its own. The rules are enforced by the tools, so they hold even if the LLM tries to skip them.

| Request | Behavior |
|---|---|
| All key conditions given (e.g. "PA-A power sweep at 2.14 GHz, −30 to 0 dBm in 0.5 dB steps") | Runs immediately |
| A key condition missing (e.g. no frequency) | Shows a plan sheet; missing items are filled with *(proposed)* values → user replies "proceed" or edits |
| A value the user never stated appears in the call | Refused with `needs_confirmation`; shown as a proposal |
| The user replies "no" or "stop" to a plan sheet | Nothing runs, even if the LLM calls the tool again |
| "Measure everything" | Shows a test-plan sheet; runs the whole plan after confirmation → one integrated report |
| Out-of-band frequency | Asks to confirm intent before running |
| Lot yield without stated limits | Proposes limits and asks; with no limits, reports the distribution only |
| Guardrail exceeded (e.g. above recommended max input) | Blocked before any RF is applied, with the reason and a safe alternative |
| Anomaly during a run (quiescent current off by more than ±50 %) | Stops at once (RF and bias off) and asks |

A confirmation counts only on the user's message right after the sheet, and only if it is a plain approval ("proceed", "yes", "진행"). After "no" or "stop" nothing runs; after a question or an edit the sheet is shown again. The run uses exactly the values on the sheet. The plan sheet also shows the bench setup the agent chose (tuner band, 20/40 dB output pad, SG booster, bias order).

## 4. Using it
### CLI
```
python -m rfagent.cli plan PA-C --options loadpull temperature
python -m rfagent.cli run LNA-D amp_nf start=13e9 stop=20e9 points=8 --report
python -m rfagent.cli agent [--llm gemini] [--model gemini-3.5-flash-lite]
```

### Example requests
| Request | What the agent does |
|---|---|
| Which phase shifters do you have? | Lists the 5 parts |
| Check all TX performance of PA-D → proceed | Gate tuning → S-parameters → AM-AM/PM → IMD → power sweep → frequency sweep → harmonics → EVM/ACLR → integrated report |
| SW-B isolation, 0.1–20 GHz | 4-port VNA measures per-path IL and off-path isolation in one pass |
| SW-E switching time at 4 GHz | SA zero-span triggered by the DUT controller STEP → tON, tOFF, rise/fall |
| Recommend an LNA: 2–3 GHz, gain ≥ 15 dB, NF ≤ 1.5 dB | Datasheet screen → margin ranking → verifies the top candidates by measurement |
| Lot yield for 20 × LNA-B | Proposes limits → after confirmation measures 20 units → distribution, yield, Cpk |
| LNA-A NF, 1–2 GHz, at −40/25/85 °C | Chamber settling → NF at each temperature (low-band noise source chosen automatically below 1 GHz) |

Questions can be in English or Korean; the agent answers in the same language.

### GUI
`python -m rfagent.cli gui` (Streamlit). A step-by-step walkthrough with screenshots is in [RF_Test_Agent_User_Guide.pdf](RF_Test_Agent_User_Guide.pdf).
- **Part select & measure** — card flow: family → part → tick items and enter conditions (inputs limited to instrument ranges) → plan sheet → confirm and run.
- **Agent chat** — plain-language requests.
- **Compare / recommend** — datasheet ranking and requirement-based picks.
- **Lot test** — histogram, Cpk, failure Pareto.
- **Results & reports** — download reports, view the SCPI log.

## 5. Reading datasheet verdicts
- **PASS/FAIL:** given only if two things hold:
  - The test conditions match the datasheet: frequency within range, supply within ±2 %, temperature within ±3 °C.
  - The spec has a guaranteed min or max.
- **Reference:** the measured value is reported with no verdict when:
  - the spec is typical-only (the deviation from typ is reported)
  - the conditions differ (shown as "PASS/FAIL if conditions matched")
  - the spec's test condition is assumed

## 6. Bench map (switch matrix)
| Group | Positions |
|---|---|
| A source | 1 = SG, 2 = noise source HIGH (346CK01, 1–50 GHz), 3 = VNA P1, 4 = noise source LOW (346B, 10 MHz–18 GHz) |
| B receiver | 1 = SA, 2 = power meter CH1, 3 = VNA P2 |
| C DUT output | k → DUT port k+1 (switch RF1–8, divider outputs 1–8) |
| D | 1 = DUT socket, 2 = THRU (calibration) |
| E output pad | 1 = direct, 2 = 20 dB / 10 W, 3 = 40 dB / 50 W |
| F/G | VNA P3/P4 → DUT port (0 = not connected) |
| T tuner | 1 = HIGH 6–50 GHz, 2 = LOW 0.4–8 GHz |
| H input | 1 = SG direct, 2 = booster (0.4–40 GHz, 30 dB, Psat +37 dBm) |

- **PSU (4 channels)** — wired per each part profile's pin → channel map:
  - CH1: 0–8 V
  - CH2: 0–30 V
  - CH3: 0–60 V (GaN 28 V)
  - CH4: ±15 V (gate / negative supply)
- **DUT controller** — handles:
  - digital word (phase/attenuation state, switch path)
  - DAC1 0–15 V (analog phase)
  - DAC2 −5–0 V (VVA)
  - STEP trigger
  - part swap in the socket (only with bias off)

## 7. Outputs
- `reports/<timestamp>/report.html` — integrated report. It contains:
  - part info with assumed values
  - the plan sheet and confirmation record
  - a datasheet summary
  - plots for each item
  - the source of every condition (user / proposed)
  - the SCPI log
- `examples/` — four example reports, a lot test, and compare/recommend results.
- `validation/validation.md` — measured vs model truth (28/28).
- `eval_results/` — mock-LLM agent evaluation on the English and Korean command sets (`eval_mock.*`, `eval_mock_ko.*`, transcripts). Gemini runs need your own key: `python -m rfagent.cli eval --llm gemini`.

## 8. Moving to real instruments
1. Install pyvisa plus NI-VISA or Keysight IO Libraries.
2. Configure the VISA backend:
   `Station(config={"backend": "visa", "resources": {"VNA": "TCPIP0::<IP>::inst0::INSTR", ...}})`
3. Adapt the following to your hardware:
   - instrument SCPI dialects (e.g. SA measurement modes)
   - ECal commands
   - the chamber protocol
   - switch-matrix channel numbers
   - DUT board control (SPI/GPIO)
4. Check or replace the assumed values (`assumed`) with real datasheet values.

## 9. Common messages
- **"Path-loss calibration run automatically"** — normal. A new combination of frequency, pad, booster and tuner is calibrated first with THRU and a coupler sensor.
- **"Rise time below 3× SA zero-span resolution"** — nanosecond switching hits the SA RBW limit (80 MHz, about 4.4 ns). The true value may be shorter; use a detector and an oscilloscope.
- **"1 dB compression not reached"** — the requested input range stops below P1dB. Widen it, staying within the recommended max input.
- **Gemini 404 "model no longer available"** — pass a current model with `--model` (default `gemini-3.5-flash-lite`).
- **Gemini 429** — free-tier rate limit. The agent waits and retries; use `--delay 5` for `eval`.
