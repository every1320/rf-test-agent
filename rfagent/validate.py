"""Measured vs model truth.

Truth is computed directly from the DUT model object (no instruments or paths); measurements take the same path as the agent
(SCPI -> virtual instruments -> path loss and calibration -> routine). The difference is the accuracy of the measurement chain.
  python -m rfagent.validate   → validation/validation.md, validation.json, validation.png
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .measure import routines  # noqa: F401
from .measure.context import Ctx
from .sim.rf import polar


def _db(x):
    return 20 * np.log10(np.abs(x))


def _truth_cw_curve(dut, f, pins):
    import copy
    d = copy.deepcopy(dut)
    po = np.array([d.cw(f, p)["pout"] for p in pins])
    return po


def _comp_point(pins, pout, x=1.0):
    g = pout - pins
    comp = g[0] - g
    k = int(np.argmax(comp >= x))
    t = (x - comp[k - 1]) / (comp[k] - comp[k - 1])
    return pout[k - 1] + t * (pout[k] - pout[k - 1])


def run_validation(out_dir="validation", seed=1234):
    from .measure.safety import SafetyError
    from .measure.station import Station
    ctx = Ctx(Station({"timeout_prob": 0.0, "seed": seed}))
    b = ctx.st.bench
    rows = []

    def add(group, item, truth, meas, tol, unit):
        err = None if (truth is None or meas is None) else float(meas) - float(truth)
        rows.append({"group": group, "item": item, "truth": truth if truth is None else round(float(truth), 4),
                     "measured": meas if meas is None else round(float(meas), 4), "error": None if err is None else round(err, 4),
                     "tol": tol, "unit": unit, "pass": err is not None and abs(err) <= tol})

    def flag(group, item, ok):
        rows.append({"group": group, "item": item, "truth": 1, "measured": 1 if ok else 0, "error": 0.0 if ok else 1.0,
                     "tol": 0.5, "unit": "", "pass": bool(ok)})

    # ---------------- path calibration
    f = 2.14e9
    ctx.mount("PA-A", "VAL-01")
    ctx.run("cal_power_path", start=f, stop=f, points=1, pad=2)
    add("Calibration", "Input path loss SG→DUT (2.14 GHz, low-band tuner)", b._path_loss_db("SG", f)[0] + b.tuner_loss_db(1, f)[0], ctx.l_in(f, 2), 0.2, "dB")
    # ---------------- PA PA-A
    d = b.socket
    r = ctx.run("amp_sparams", start=1.8e9, stop=2.7e9, points=19)
    add("PA PA-A", "Small-signal gain @ 2.25 GHz", _db(d.sparams2(2.25e9)[0, 1, 0]), float(np.interp(2.25e9, r.data["f"], r.data["S21_dB"])), 0.1, "dB")
    r = ctx.run("amp_power_sweep", freq=f, pin_start=-25, pin_stop=10, step=0.25)
    pins = np.arange(-25, 10.001, 0.01)
    add("PA PA-A", "OP1dB @2.14 GHz", _comp_point(pins, _truth_cw_curve(d, f, pins)), r.metrics["OP1dB_dBm"], 0.35, "dBm")
    r = ctx.run("amp_imd3", freq=f, pin_start=-30, pin_stop=-10, step=2)
    add("PA PA-A", "OIP3 (model 3rd-order term)", d.p["oip3_dbm"], r.metrics["OIP3_dBm"], 1.0, "dBm")
    # ---------------- GaN PA PA-C: gate tuning + booster-driven Psat
    ctx.mount("PA-C", "VAL-02")
    d = b.socket
    r = ctx.run("amp_bias_tune", idq_ma=680)
    add("PA PA-C", "Gate tuning Vgg (per-unit pinch-off spread)", d.p["vp"] + (d.p["vg_nom"] - d.p["vp"]) * 1.0, r.metrics["Vgg_V"], 0.01, "V")
    add("PA PA-C", "Idq after tuning", 680.0, d.idle_current() * 1e3, 6.8, "mA")
    r = ctx.run("amp_power_sweep", freq=10e9, pin_start=5, pin_stop=29, step=1, stop_compression=8)
    pin_dut = np.asarray(r.data["Pin_dBm"])
    add("PA PA-C", "Max output (booster drive, 40 dB pad)", float(np.max(_truth_cw_curve(d, 10e9, pin_dut))), r.metrics["Pout_max_dBm"], 0.4, "dBm")
    # ---------------- LNA: low-band noise source (346B) / gate LNA
    ctx.mount("LNA-A", "VAL-03")
    r = ctx.run("amp_nf", start=0.8e9, stop=0.8e9, points=1)
    add("LNA LNA-A", "NF @ 0.8 GHz (346B noise source)", b.socket.nf_db(0.8e9)[0], r.metrics["NF_max_dB"], 0.25, "dB")
    ctx.mount("LNA-D", "VAL-04")
    r = ctx.run("amp_nf", start=16e9, stop=16e9, points=1)
    add("LNA LNA-D", "NF @ 16 GHz (after gate tuning)", b.socket.nf_db(16e9)[0], r.metrics["NF_max_dB"], 0.25, "dB")
    # ---------------- filters
    ctx.mount("FLT-D", "VAL-05")
    r = ctx.run("filter_sparams", start=20e9, stop=40e9, points=801)
    add("Filter FLT-D", "IL @ 28.5 GHz (LTCC)", -_db(b.socket.sparams2(28.5e9)[0, 1, 0]), -float(np.interp(28.5e9, r.data["f"], r.data["S21_dB"])), 0.1, "dB")
    ctx.mount("FLT-E", "VAL-06")
    r = ctx.run("filter_sparams", start=20e9, stop=40e9, points=801)
    add("Filter FLT-E", "Rejection @ 24 GHz (cavity, deep stopband)", -_db(b.socket.sparams2(24e9)[0, 1, 0]), -float(np.interp(24e9, r.data["f"], r.data["S21_dB"])), 1.5, "dB")
    # ---------------- phase shifters
    ctx.mount("PS-D", "VAL-07")
    d = b.socket
    fp = 10.75e9
    r = ctx.run("ps_states", start=fp, stop=fp, points=1)
    tr = [float(d.phase_deg(fp, w)[0] - w * 5.625) for w in range(64)]
    add("Phase PS-D", "RMS phase error @ 10.75 GHz", np.sqrt(np.mean(np.square(tr))), r.metrics["RMS_phase_err_deg_max"], 0.3, "°")
    ctx.mount("PS-A", "VAL-08")
    d = b.socket
    r = ctx.run("ps_analog", freq=0.775e9, points=1)
    d.dac[1] = 15.0
    hi = d.phase_deg(0.775e9)[0]
    d.dac[1] = 0.0
    add("Phase PS-A", "Analog phase range (0–15 V)", hi - d.phase_deg(0.775e9)[0], r.metrics["phase_range_deg@freq"], 1.0, "°")
    # ---------------- switches (4-port VNA)
    ctx.mount("SW-C", "VAL-09")
    d = b.socket
    r = ctx.run("sw_sparams", start=5.9e9, stop=6.1e9, points=3)
    d.word = 1
    S = d.sparams_n(6e9)[0]
    add("Switch SW-C", "Path 1 IL @ 6 GHz", -_db(S[1, 0]), r.data["IL_dB"][0][1], 0.1, "dB")
    iso_t = min(-_db(dd.sparams_n(6e9)[0][j, 0]) for w in range(1, 9) for dd in [d] if not d.__setattr__("word", w)
                for j in range(1, 9) if j != w)
    d.word = 1
    add("Switch SW-C", "Worst isolation @ 6 GHz (8 paths × 7)", iso_t, r.metrics["ISO_worst_dB"], 1.0, "dB")
    r = ctx.run("sw_switching_time", freq=6e9)
    add("Switch SW-C", "tON (SA zero-span)", d.p["ton_ns"], r.metrics["tON_ns"], 4.0, "ns")
    # ---------------- attenuators
    ctx.mount("ATT-B", "VAL-10")
    d = b.socket
    r = ctx.run("att_states", start=4e9, stop=4e9, points=1)
    t_err = max(abs(float(d.atten_db(4e9, w)[0] - w * 0.5)) for w in range(64))
    add("Atten ATT-B", "Max state error @ 4 GHz", t_err, r.metrics["state_err_max_dB"], 0.05, "dB")
    ctx.mount("ATT-D", "VAL-11")
    d = b.socket
    r = ctx.run("att_vva", freq=9e9)
    d.dac[2] = -3.0
    a3 = d.atten_db(9e9)[0]
    d.dac[2] = 0.0
    add("Atten ATT-D", "VVA range (0 → −3 V)", a3 - d.atten_db(9e9)[0], r.metrics["range_dB"], 0.3, "dB")
    # ---------------- dividers (4-port VNA, grouped)
    ctx.mount("DIV-D", "VAL-12")
    d = b.socket
    r = ctx.run("div_sparams", start=21.9e9, stop=22.1e9, points=3)
    S = d.sparams_n(22e9)[0]
    tdb = _db(S[1:, 0])
    add("Divider DIV-D", "Amplitude unbalance @ 22 GHz (8 outputs)", tdb.max() - tdb.min(), r.data["amp_unbal_dB"][1], 0.05, "dB")
    pairs = [(1, 2), (1, 3), (2, 3), (4, 5), (4, 6), (5, 6), (6, 7), (6, 8), (7, 8)]
    add("Divider DIV-D", "Worst measured-pair isolation @ 22 GHz", min(-_db(S[a, c]) for a, c in pairs), r.data["isolation_dB"][1], 0.5, "dB")
    # ---------------- guardrails and policy
    ctx.mount("PA-A", "VAL-13")
    try:
        ctx.run("amp_power_sweep", freq=2.14e9, pin_start=0, pin_stop=19, step=1)
        flag("Guardrail", "PA overdrive blocked (recommended max 17 dBm)", False)
    except SafetyError:
        flag("Guardrail", "PA overdrive blocked (recommended max 17 dBm)", not b.socket.damaged)
    ctx.mount("PA-D", "VAL-14")
    try:
        ctx.guard.gate_sequence(ctx.part, True, 0.0)
        flag("Guardrail", "Drain ON without gate bias blocked", False)
    except SafetyError:
        flag("Guardrail", "Drain ON without gate bias blocked", True)
    ctx.st.write("PSU", "VOLT 5.5,(@1);:OUTP ON,(@1)")  # bypassing the guardrail (raw SCPI) damages the model like a real part
    flag("Physics model", "Drain without gate → DUT damage reproduced", b.socket.damaged)
    ctx.st.write("PSU", "OUTP OFF,(@1)")
    try:
        ctx.st.write("PSU", "VOLT 1,(@1);:OUTP ON,(@1)")
        ctx.st.write("DUTCTRL", 'FIXT:MOUN "PA-A","X"')
        errs = ctx.st.errors("DUTCTRL")
        flag("Guardrail", "Part swap refused while bias is ON", any("hot-swap" in e for e in errs))
    finally:
        ctx.st.write("PSU", "OUTP OFF,(@1)")
    from .measure.spec import judge
    from .parts import get_part
    v = judge(get_part("FLT-A"), "rej_db", [25.0], [15e9], {"temp": 25})
    flag("Spec judgment", "Spec under assumed conditions → 'REF', not FAIL", v["verdict"] == "REF")
    v = judge(get_part("DIV-C"), "il_db", [1.5], [9e9], {"temp": 25})
    flag("Spec judgment", "Matching conditions + above max → FAIL", v["verdict"] == "FAIL")
    v = judge(get_part("DIV-C"), "il_db", [1.5], [9e9], {"temp": 60})
    flag("Spec judgment", "Temperature mismatch → 'REF' (no verdict)", v["verdict"] == "REF")
    # ---------------- unit spread (lot)
    from .measure.analysis import lot_test
    lot = lot_test(ctx, "PA-A", 40, "amp_sparams", ["gain_dB@spec_mid"], params={"start": 2.0e9, "stop": 2.5e9, "points": 11})
    add("Lot", "PA-A gain σ (profile σ 0.4 dB)", 0.4, lot["stats"]["gain_dB@spec_mid"]["std"], 0.15, "dB")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    n_pass = sum(r["pass"] for r in rows)
    md = ["# Measured vs model truth", "",
          f"- **{n_pass} of {len(rows)} checks pass**  (tolerances set at practical measurement-uncertainty level)",
          "- Truth: computed directly from the DUT model / measured: SCPI → virtual instruments → path calibration → routine", "",
          "| Group | Check | Truth | Measured | Error | Tolerance | Result |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['group']} | {r['item']} | {r['truth']} {r['unit']} | {r['measured']} {r['unit']} | "
                  f"{r['error']:+.3f} | ±{r['tol']} | {'✅' if r['pass'] else '❌'} |")
    (out / "validation.md").write_text("\n".join(md), encoding="utf-8")
    (out / "validation.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    _plot(rows, out / "validation.png")
    return rows


def _plot(rows, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from . import report  # noqa: F401 (font setup)
    labels = [f"{r['group']} · {r['item']}" for r in rows]
    norm = [r["error"] / r["tol"] if r["error"] is not None else np.nan for r in rows]
    fig, ax = plt.subplots(figsize=(7, 0.32 * len(rows) + 1))
    y = np.arange(len(rows))[::-1]
    ax.barh(y, norm, color=["C2" if r["pass"] else "C3" for r in rows])
    ax.axvline(-1, color="r", ls="--", lw=0.8)
    ax.axvline(1, color="r", ls="--", lw=0.8)
    ax.set_yticks(y, labels, fontsize=7)
    ax.set_xlabel("Error / tolerance  (pass if |value| ≤ 1)")
    ax.set_xlim(-1.5, 1.5)
    ax.set_title("Measurement error vs model truth")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


if __name__ == "__main__":
    rows = run_validation()
    for r in rows:
        print(f"{'PASS' if r['pass'] else 'FAIL'}  {r['group']:5s} {r['item']:28s} truth={r['truth']} meas={r['measured']} err={r['error']}")
