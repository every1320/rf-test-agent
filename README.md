# RF Test Agent

[![Open the live demo](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://rf-test-agent.streamlit.app) [![tests](https://github.com/every1320/rf-test-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/every1320/rf-test-agent/actions/workflows/tests.yml)

**Live demo:** <https://rf-test-agent.streamlit.app>. Pick a part and a measurement, or chat with the agent, in the browser. It starts with the offline mock LLM; to try Gemini, paste your own free key in the sidebar (kept only in your browser session). A sleeping app takes about 30 s to wake up.

**An LLM agent that plans, runs and judges RF measurements on 35 datasheet-based virtual parts — and asks before it guesses.**

You type a request such as *"Check all TX performance of PA-C"*. The agent replies with a **test plan**: the steps, the conditions, and the bench setup it chose. Once you confirm, it runs the plan in order:

1. gate-bias tuning
2. S-parameters
3. power sweep (booster and 40 dB pad chosen automatically)
4. IMD
5. harmonics
6. EVM/ACLR

It then writes **one integrated report** that judges each result against the datasheet.

📘 **New to it? Start with the [User Guide (PDF)](docs/RF_Test_Agent_User_Guide.pdf)** — install, GUI walkthrough with screenshots, how to phrase requests, and how to read the results.

> **Validated on a virtual bench (digital twin) only, not on real instruments.** Instruments and parts are physical/behavioral models built from datasheet values. Values not confirmed in a datasheet are flagged as **assumed**. To move to real hardware you change resource addresses (pyvisa backend); the code is structured for that, but it has not been tested.

## Key numbers

| | |
|---|---|
| Parts | **35 virtual parts, 7 families × 5** (PA-A…E, LNA-A…E, FLT-A…E, PS-A…E, SW-A…E, ATT-A…E, DIV-A…E): power amplifier, LNA, filter, phase shifter, RF switch, attenuator, power divider. Each is anonymized but built from the parameters of a current commercial part with a detailed public datasheet. |
| Frequency | PA/LNA 0.4–40 GHz, others 10 MHz–40 GHz. Band, topology and bias differ within each family (e.g. PAs at 1.8–2.7 / DC–10 / 6–18 GHz GaN 28 V / 24–34 / 37–40 GHz). |
| Instruments | 11: 4-port VNA, SG + booster, SA (incl. zero-span), 4-ch PSU (±15 V gate, 60 V GaN), 2 noise sources (346B, 346CK01), 2-ch power meter, thermal chamber, 2 tuner sets (0.4–8 / 6–50 GHz), switch matrix with 20/40 dB pads, DUT controller (word, DAC, socket) |
| Routines | 28 (amplifier 11, filter 2, phase shifter 2, switch 2, attenuator 3, divider 1, control-device linearity, common 6) |
| Accuracy vs model truth | **28/28 checks within tolerance**. Errors for selected checks: OP1dB −0.06 dB, gate-tuned Vgg 0.5 mV, RMS phase error 0.0002°, 8-way amplitude unbalance 0.008 dB, lot σ 0.43 dB vs 0.40 dB set |
| Full sweep | 35 parts × every applicable routine = **158 runs, 0 errors, 0 damage** |
| Agent (Gemini `gemini-3.5-flash-lite`, free tier) | 27 multi-turn commands (Korean command set): **round 1 23/27 (85 %) → round 2 27/27 (100 %)**, 0 damage. Rule-based mock LLM: 27/27 on both the English and the Korean set. The Gemini figures come from the author's runs; Gemini replies vary from run to run, so those logs are not included and `eval_results/` holds the mock runs only. Reproduce with your own key: `python -m rfagent.cli eval --llm gemini --lang ko`. |

## What makes it different

1. **Confirm-first, enforced in the tool layer, not just the prompt.**
   - **Fully specified request:** runs at once.
   - **Missing key condition:** no run. The agent shows a plan sheet with proposed values and waits for confirmation.
   - **Other cases that need confirmation:** an out-of-band frequency, or yield limits the user never stated.
   - **Guessed values are rejected.** If the LLM fills in a key value that never appeared in the conversation, the tool refuses to run and returns `needs_confirmation`.
   - **The confirmation itself is checked.** The tool layer reads the user's own message, not the model's `confirmed=true`:
     - only a plain approval ("proceed", "yes, go ahead", "진행") unlocks a run; "no", "stop", a question or "yes, but …" does not
     - it counts only on the message right after the sheet was shown, and for one run
     - the run uses the values on that sheet; if the model swaps one, it is refused and a new sheet is shown
2. **Honest datasheet judgment.** PASS/FAIL is given only when two things hold:
   - the test conditions (frequency, supply ±2 %, temperature ±3 °C) match the datasheet
   - the spec has a guaranteed min or max

   Otherwise the result is marked **reference**: typical-only specs, different conditions, or assumed conditions.
3. **Guardrails before RF is applied.**
   - Drive level, bias limits and gate-before-drain sequencing are checked before anything is switched on.
   - Hot-swapping a part is refused while bias is on.
   - The physics model really damages a depletion-mode FET if the drain is powered without the gate, so the guardrails are tested against a failure that can actually happen.
4. **Per-unit truth.** Each serial number seeds hidden per-unit parameters, so two units of the same P/N measure differently. Lot tests give yield, Cpk, histograms and a failure Pareto.

### What the Gemini evaluation found (and how it was fixed)

All four round-1 failures broke the same rule:
- **Case #5:** reused 2.14 GHz from a previous command.
- **Cases #9 and #10:** chose the frequency and drive level itself and ran the measurement.
- **Case #20:** asked for a confirmation it did not need.

Moving the rule into the tools fixed all four (round 2: 27/27).

**A gap the evaluation missed (fixed in December 2026).** Every multi-turn case answered the plan sheet with "proceed", so a refusal was never tested. The first version of the rule only checked that *a* new user message had arrived: after "no, stop", a repeated tool call from the model would still have run. The tool layer now checks what the user actually wrote and binds the run to the values shown, with regression tests for refusals, questions, edits and swapped values. The Gemini figures above were measured before this change and have not been re-run; the mock LLM still scores 27/27 on both sets.

Reading the traces found one more issue that the pass/fail check missed. For a lot-yield request the model used invalid metric names, then **invented pass/fail limits** for a part whose datasheet gives typical values only. Two fixes now handle this:
- Invalid metric names return the list of valid ones.
- Limits the user never stated need confirmation. With no limits, only the distribution is reported and no yield.

## Layout
```
rfagent/
  parts/      7 YAML part profiles (35 parts) + loader
  sim/        virtual bench: SCPI parser + virtual clock, N-port DUT models, 11 instruments, routing (paths A–H)
  measure/    station (sim | visa), safety (guardrails), spec (datasheet judgment), routines (28),
              plans (plan sheet + run), analysis (compare / recommend / lot)
  agent/      tools (16 tools, confirm-first rules), consent (reads the user's reply), llm (Gemini / rule-based mock), core, evaluate (27 commands)
  catalog.py  report.py  validate.py  cli.py  ui/app.py (Streamlit)
tests/        pytest (89), run_all_routines.py (all 35 parts), gen_examples.py
examples/     integrated reports (PA-C, SW-B, ATT-B, DIV-D), lot test (PA-A × 50, illustrative limits), compare/recommend JSON
validation/   measured vs model truth (28 checks)
eval_results/ agent evaluation with the mock LLM (English and Korean command sets)
```

## Quick start (Windows / macOS / Linux, Python 3.10+)
```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest -q                          # 89 tests

python -m rfagent.cli parts                                  # list the 35 parts
python -m rfagent.cli plan PA-C --options loadpull        # plan sheet -> confirm (y) -> run -> report
python -m rfagent.cli run PA-A amp_power_sweep freq=2.14e9 pin_start=-30 pin_stop=0 step=0.5 --report
python -m rfagent.cli validate                               # measured vs model truth
python -m rfagent.cli gui                                    # Streamlit card flow
```

With Gemini (free key from https://aistudio.google.com/apikey):
```bash
setx GEMINI_API_KEY "your-key"     # macOS/Linux: export GEMINI_API_KEY="your-key"
python -m rfagent.cli agent --llm gemini          # chat (English or Korean)
python -m rfagent.cli eval  --llm gemini --delay 5            # English commands; --lang ko for the Korean set
```
The default model is `gemini-3.5-flash-lite`; override with `--model` or `GEMINI_MODEL`.

**Share the web GUI online (free):** deploy `rfagent/ui/app.py` from this repository on Streamlit Community Cloud. Do **not** put an API key in Secrets: the app starts with the offline mock LLM, and visitors who want Gemini paste their own free key in the sidebar (kept only in their browser session).

See the [User Guide (PDF)](docs/RF_Test_Agent_User_Guide.pdf) for a step-by-step walkthrough, and [docs/USER_GUIDE.md](docs/USER_GUIDE.md) for the bench map and reference tables.

## Limitations
- The confirm-first check compares numbers, not meaning: a value counts as "stated" if the same number appears anywhere in the user's messages. Approval wording is matched for English and Korean only; anything it does not recognise is treated as *not* approved. In a lot test, only the pass/fail limits are checked this way, not the measurement conditions.
- Not validated on real instruments. SCPI dialects and timing will differ by instrument.
- Part models are behavioral models fitted to datasheet numbers. Values not found in a datasheet are listed under `assumed` in each profile and shown as assumed in reports. Examples: some gate voltages, pinch-off, switching times, rejection frequencies.
- The models are static. Memory effects such as long-term thermal and bias-network effects are not modeled. Path loss above 44 GHz for harmonics is extrapolated.
- The mock LLM is rule-based: it understands literal English and Korean requests. Natural-language performance is measured with Gemini.
- All displayed text (GUI, CLI, tool messages, reports, part profiles) and code comments are English. Korean appears only in the patterns that let the mock LLM understand Korean requests and in the Korean evaluation command set. The agent answers in the language of the question (English or Korean).

## How AI was used

The code and most of the text were written with an AI coding assistant (Claude). My part was:

- choosing the topic and setting the requirements and specifications
- setting the measurement conditions from my hands-on RF experience
- reviewing the results and deciding what to change
- running and testing the agent, including the Gemini evaluation

## Disclaimer
The 35 parts are anonymized virtual parts (PA-A … DIV-E). Their parameters are based on values from publicly available datasheets; no datasheet content is redistributed, and the parts are not identified with any manufacturer or product. Instrument names are trademarks of their respective owners and are used only to describe instrument classes. This project is not affiliated with or endorsed by any company. All measurements are simulated on a behavioral model and do not represent the actual performance of any product. Example pass/fail limits and yields (e.g. the PA-A lot in `examples/`) are illustrative only.

## License
Code is released under the [MIT License](LICENSE).
