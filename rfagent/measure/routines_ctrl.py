"""Measurement routines: filters, phase shifters, RF switches, attenuators, power dividers + control-device linearity and switching time."""
from __future__ import annotations

import numpy as np

from ..sim import rf
from .context import Ctx, MeasurementError, Param as P, routine
from .routines import (GHz, SG_R, VNA_R, _db, _edges, _imd, _pm_setup, f_spec_hi, f_spec_lo, f_spec_mid, sweep_hi,
                       sweep_lo)
from .safety import pin_recommended


def _filter_range(p):
    lo, hi = p.band
    sh = p.model.get("shape")
    rej = [s["f"] for k, s in p.specs.items() if k.startswith("rej") and "f" in s]
    flo = min([lo] + [r[0] for r in rej])
    fhi = max([hi] + [r[1] for r in rej])
    if sh == "lpf":
        return 10e6, min(43.5e9, max(fhi, 2.5 * p.model["fp"]))
    if sh == "hpf":
        return 10e6, min(43.5e9, max(fhi, 1.5 * hi))
    return max(10e6, min(flo, p.model["f0"] - 3 * p.model["bw"])), min(43.5e9, max(fhi, p.model["f0"] + 3 * p.model["bw"]))


def _bias_if_needed(ctx):
    if ctx.part.supplies:
        ctx.bias_on()


# ============================================================ common: 2-port S-parameters
@routine("sparams", "filter|phase_shifter|switch|attenuator|divider", "S-parameters (2-port view)", ["S11", "S21", "S22", "VSWR", "Insertion loss"],
         ["VNA", "SW", "PSU", "DUTCTRL"], start=P(None, key=True, auto=sweep_lo, **VNA_R), stop=P(None, key=True, auto=sweep_hi, **VNA_R),
         points=P(401, "pts", lo=11, hi=100001), out=P(1, desc="DUT output port number", lo=1, hi=8), state=P(None, desc="control word (reference state if empty)"))
def sparams(ctx: Ctx, start, stop, points, out, state):
    """2-port S between the input and the chosen output port. Fixed attenuators get attenuation and VSWR verdicts."""
    part = ctx.require_part()
    ctx.rf_off()
    _bias_if_needed(ctx)
    if part.control.get("type") == "digital" or part.category == "switch":
        ctx.set_word(state if state is not None else (out if part.category == "switch" else 0))
    d = ctx.vna_measure(start, stop, points, 1e3, -10, ("S11", "S21", "S22"), out=out)
    f, s21, s11, s22 = d["f"], _db(d["S21"]), _db(d["S11"]), _db(d["S22"])
    vswr = (1 + np.abs(d["S11"])) / (1 - np.minimum(np.abs(d["S11"]), 0.999))
    lo, hi = part.band
    b = (f >= lo) & (f <= hi)
    m = {"S21_min_dB": s21[b].min(), "S21_max_dB": s21[b].max(), "S11_worst_dB": s11[b].max(), "S22_worst_dB": s22[b].max(),
         "VSWR_max": vswr[b].max()}
    checks = [("atten_db", -s21, f), ("vswr", vswr, f)]
    return m, {"f": f, "S21_dB": s21, "S11_dB": s11, "S22_dB": s22}, {}, checks


# ============================================================ filters
@routine("filter_sparams", "filter", "Filter passband, return loss & rejection", ["Insertion loss", "Return loss", "Cutoff/bandwidth", "Rejection"],
         ["VNA", "SW"], start=P(None, key=True, auto=lambda p: _filter_range(p)[0], **VNA_R),
         stop=P(None, key=True, auto=lambda p: _filter_range(p)[1], **VNA_R), points=P(1601, "pts", lo=11, hi=100001),
         ifbw=P(300.0, "Hz", lo=1, hi=15e6))
def filter_sparams(ctx: Ctx, start, stop, points, ifbw):
    """IL (passband worst and mean), 3 dB cutoff/bandwidth, worst passband return loss, rejection per spec segment."""
    part = ctx.require_part()
    d = ctx.vna_measure(start, stop, points, ifbw, -10, ("S11", "S21", "S22"))
    f, s21, s11 = d["f"], _db(d["S21"]), _db(d["S11"])
    lo, hi = part.spec_freq("il_db")
    pb = (f >= lo) & (f <= hi)
    m = {"IL_worst_passband_dB": -s21[pb].min(), "IL_mean_passband_dB": -s21[pb].mean(), "IL_min_dB": -s21.max(),
         "RL_worst_passband_dB": -s11[pb].max()}
    f3l, f3h = _edges(f, s21, s21.max() - 3)
    sh = part.model.get("shape")
    if sh == "lpf":
        m["fc_3dB_GHz"] = f3h / GHz
    elif sh == "hpf":
        m["fc_3dB_GHz"] = f3l / GHz
    else:
        m["BW_3dB_MHz"] = (f3h - f3l) / 1e6
        m["f_center_GHz"] = (f3l + f3h) / 2 / GHz
    checks = [("il_db", -s21[pb], f[pb]), ("rl_db", -s11[pb], f[pb])]
    if "fc_3db_hz" in part.specs:
        checks.append(("fc_3db_hz", (f3h if sh == "lpf" else f3l), None))
    for k, sv in part.specs.items():
        if k.startswith("rej") and "f" in sv:
            a, b = sv["f"]
            sel = (f >= a) & (f <= b)
            if sel.any():
                m[f"{k}_min_in_spec_range"] = -s21[sel].max()
                checks.append((k, -s21[sel], f[sel]))
            else:
                ctx.warn(f"{k} spec segment ({a/GHz:g}–{b/GHz:g} GHz) is outside the measured range")
    return m, {"f": f, "S21_dB": s21, "S11_dB": s11, "S22_dB": _db(d["S22"])}, {}, checks


@routine("filter_group_delay", "filter", "Filter group delay", ["Group delay", "Group delay variation"], ["VNA", "SW"],
         start=P(None, key=True, auto=lambda p: max(10e6, p.band[0] * 0.95), **VNA_R), stop=P(None, key=True, auto=lambda p: min(43.5e9, p.band[1] * 1.05), **VNA_R),
         points=P(801, "pts", lo=11, hi=100001), aperture=P(5, "pts", "group-delay smoothing aperture", lo=1, hi=101))
def filter_group_delay(ctx: Ctx, start, stop, points, aperture):
    """Differentiate S21 phase -> group delay; mean and variation (max−min) in the passband."""
    part = ctx.require_part()
    d = ctx.vna_measure(start, stop, points, 100.0, -10, ("S21",))
    f = d["f"]
    gd = -np.gradient(np.unwrap(np.angle(d["S21"])), 2 * np.pi * f)
    if aperture > 1:
        gd = np.convolve(gd, np.ones(aperture) / aperture, mode="same")
    lo, hi = part.band
    sel = (f >= lo) & (f <= hi)
    return {"GD_mean_ns": gd[sel].mean() * 1e9, "GD_variation_ps": (gd[sel].max() - gd[sel].min()) * 1e12}, \
        {"f": f, "GD_ns": gd * 1e9}, {}


# ============================================================ phase shifters
@routine("ps_states", "phase_shifter", "Digital phase states (all states)", ["Relative phase per state", "RMS phase error", "RMS amplitude error",
         "Insertion loss", "IL variation"], ["VNA", "PSU", "DUTCTRL", "SW"],
         start=P(None, key=True, auto=f_spec_lo, **VNA_R), stop=P(None, key=True, auto=f_spec_hi, **VNA_R), points=P(5, "pts", lo=1, hi=201))
def ps_states(ctx: Ctx, start, stop, points):
    """S21 for every digital state -> phase relative to state 0, error vs ideal (RMS and max), RMS amplitude error, IL and IL variation."""
    part = ctx.require_part()
    if part.control.get("type") != "digital":
        raise MeasurementError(f"{part.pn} is an analog phase shifter -> use ps_analog")
    ctx.rf_off()
    ctx.bias_on()
    n = int(part.control["bits"])
    lsb = float(part.control["lsb_deg"])
    pts = int(points) if start < stop else 1
    s21 = []
    for w in range(2 ** n):
        ctx.set_word(w)
        d = ctx.vna_measure(start, stop if pts > 1 else start + 1e6, max(pts, 2), 1e3, -10, ("S21",))
        s21.append(d["S21"][:pts] if pts > 1 else d["S21"][:1])
    f = d["f"][:pts] if pts > 1 else d["f"][:1]
    s21 = np.array(s21)
    rel = -np.degrees(np.angle(s21 / s21[0]))
    rel = np.mod(rel + 180 - np.arange(2 ** n)[:, None] * lsb, 360) - 180 + np.arange(2 ** n)[:, None] * lsb
    err = rel - np.arange(2 ** n)[:, None] * lsb
    amp = _db(s21) - _db(s21[0])
    rms_ph = np.sqrt(np.mean(err ** 2, axis=0))
    rms_amp = np.sqrt(np.mean((amp - amp.mean(axis=0)) ** 2, axis=0))
    il = -_db(s21[0])
    il_all = -_db(s21)
    ilvar = (il_all.max(axis=0) - il_all.min(axis=0)) / 2
    k = len(f) // 2
    m = {"RMS_phase_err_deg_max": rms_ph.max(), "RMS_amp_err_dB_max": rms_amp.max(), "IL_ref_dB@mid": il[k],
         "IL_worst_dB": il_all.max(), "IL_var_pm_dB_max": ilvar.max(), "phase_err_max_deg": err.max(), "phase_err_min_deg": err.min()}
    checks = [("rms_phase_err_deg", rms_ph, f), ("rms_amp_err_db", rms_amp, f), ("il_db", il_all.mean(axis=0), f),
              ("il_var_db", ilvar, f), ("phase_err_deg", np.r_[err.max(axis=0), err.min(axis=0)], np.r_[f, f])]
    return m, {"f": f, "state": np.arange(2 ** n), "rel_phase_deg": rel, "phase_err_deg": err, "amp_dB": amp,
               "rms_phase_err_deg": rms_ph, "rms_amp_err_dB": rms_amp}, {"states": 2 ** n}, checks


@routine("ps_analog", "phase_shifter", "Analog phase curve (phase vs control V)", ["Phase range", "Phase sensitivity (°/V)", "IL vs Vctl"],
         ["VNA", "DUTCTRL", "SW"], freq=P(None, key=True, auto=f_spec_mid, **VNA_R), v_start=P(0.0, "V", key=True, lo=0, hi=15),
         v_stop=P(15.0, "V", key=True, lo=0, hi=15), step=P(0.5, "V", key=True, lo=0.05, hi=5), points=P(5, "pts", "frequency points (band)", lo=1, hi=101))
def ps_analog(ctx: Ctx, freq, v_start, v_stop, step, points):
    """Raise DAC1 voltage and read S21 phase/magnitude -> phase range, max/mean sensitivity (°/V), IL range. Also measures the phase range at the band edges."""
    part = ctx.require_part()
    if part.control.get("type") != "analog":
        raise MeasurementError(f"{part.pn} is a digital phase shifter -> use ps_states")
    ctx.rf_off()
    lo, hi = part.spec_freq()
    fb = np.linspace(lo, hi, int(points)) if points > 1 else np.array([freq])
    vs = np.arange(v_start, v_stop + 1e-9, step)
    s21 = []
    for v in vs:
        ctx.set_dac(part.control["dac"], v)
        d = ctx.vna_measure(float(fb.min()), float(fb.max()) if fb.size > 1 else float(fb.min()) + 1e6, max(fb.size, 2), 1e3, -10, ("S21",))
        s21.append(d["S21"][: fb.size])
    ctx.set_dac(part.control["dac"], 0.0)
    s21 = np.array(s21)
    ph = np.degrees(np.unwrap(-np.angle(s21 / s21[0]), axis=0))
    rng = ph.max(axis=0) - ph.min(axis=0)
    k = int(np.argmin(np.abs(fb - freq)))
    sens = np.gradient(ph[:, k], vs)
    il = -_db(s21)
    m = {"phase_range_deg@freq": rng[k], "phase_range_min_deg": rng.min(), "sens_max_deg_per_V": sens.max(),
         "sens_mean_deg_per_V": rng[k] / (v_stop - v_start), "IL_min_dB": il.min(), "IL_max_dB": il.max()}
    checks = [("phase_range_deg", rng, fb), ("il_db", il.max(axis=0), fb)]
    return m, {"V": vs, "phase_deg": ph[:, k], "IL_dB": il[:, k], "f": fb, "range_deg": rng}, {}, checks


# ============================================================ RF switches
@routine("sw_sparams", "switch", "Switch IL, isolation & return loss per path", ["Insertion loss per path", "Isolation (off paths)", "Return loss (on/off)"],
         ["VNA (4-port)", "PSU", "DUTCTRL", "SW"], start=P(None, key=True, auto=sweep_lo, **VNA_R), stop=P(None, key=True, auto=sweep_hi, **VNA_R),
         points=P(201, "pts", lo=2, hi=100001))
def sw_sparams(ctx: Ctx, start, stop, points):
    """Turn each path on; the 4-port VNA measures on-path IL (S21) and isolation to other outputs (S31/S41) at the same time."""
    part = ctx.require_part()
    ctx.rf_off()
    ctx.bias_on()
    n = part.n_out
    il, iso, rl_on, rl_off = [], [], [], []
    for k in range(1, n + 1):
        ctx.set_word(k)
        others = [j for j in range(1, n + 1) if j != k]
        groups = [others[i:i + 2] for i in range(0, len(others), 2)] or [[]]
        for gi, grp in enumerate(groups):
            f3 = grp[0] if len(grp) > 0 else 0
            f4 = grp[1] if len(grp) > 1 else 0
            ps = ["S11", "S21", "S22"] + (["S31", "S33"] if f3 else []) + (["S41"] if f4 else [])
            d = ctx.vna_measure(start, stop, points, 1e3, -10, tuple(ps), out=k, f3=f3, f4=f4)
            if gi == 0:
                il.append(-_db(d["S21"]))
                rl_on.append(-_db(d["S11"]))
            if f3:
                iso.append(-_db(d["S31"]))
                rl_off.append(-_db(d["S33"]))
            if f4:
                iso.append(-_db(d["S41"]))
    f = d["f"]
    il, iso = np.array(il), np.array(iso) if iso else np.full((1, len(f)), np.nan)
    lo, hi = part.band
    b = (f >= lo) & (f <= hi)
    m = {"IL_worst_dB": il[:, b].max(), "IL_path_spread_dB": (il[:, b].max(axis=0) - il[:, b].min(axis=0)).max(),
         "ISO_worst_dB": np.nanmin(iso[:, b]), "RL_on_worst_dB": np.array(rl_on)[:, b].min()}
    if rl_off:
        m["RL_off_worst_dB"] = np.array(rl_off)[:, b].min()
        m["off_port_type"] = "reflective (|Γ|≈1)" if m["RL_off_worst_dB"] < 3 else "absorptive (terminated)"
    checks = [("il_db", il.max(axis=0), f), ("iso_db", np.nanmin(iso, axis=0), f)]
    return m, {"f": f, "IL_dB": il, "ISO_dB": iso}, {"paths": n}, checks


@routine("sw_switching_time", "switch|attenuator", "Switching time (SA zero-span)", ["tON (50% ctrl → 90% RF)", "tOFF", "Rise/Fall time (10–90%)", "Settling"],
         ["SG", "SA", "PSU", "DUTCTRL", "SW"], freq=P(None, key=True, auto=f_spec_mid, **SG_R), pin=P(0.0, "dBm", lo=-30, hi=20),
         from_word=P(None, desc="state before switching", auto=lambda p: 2 if p.category == "switch" else 0),
         to_word=P(None, desc="state after switching", auto=lambda p: 1 if p.category == "switch" else (2 ** int(p.control.get("bits", 1)) - 1)),
         sweep_time=P(None, "s", "SA time span", auto=lambda p: float(min(max(p.model.get("ton_ns", 100) * 1e-9 * 8, 200e-9), 50e-6)), lo=20e-9, hi=1.0))
def sw_switching_time(ctx: Ctx, freq, pin, from_word, to_word, sweep_time):
    """Use the DUT controller STEP event as the SA external trigger and time the RF envelope in zero-span, for both ON and OFF transitions."""
    part = ctx.require_part()
    s = ctx.st
    ctx.rf_off()
    if part.supplies:
        ctx.bias_on()
    ctx.tuner_band(freq)
    ctx.route(E=1, H=1)
    ctx.ensure_power_cal([freq], 1)
    ctx.route(D=1, C=1, A=1, B=1)
    s.write("SA", f"CONF:SAN;:FREQ:CENT {freq:.0f};:FREQ:SPAN 0;:BAND 80MHz;:SWE:TIME {sweep_time:g};:SWE:POIN 2001;:INP:ATT 10;:TRIG:SOUR EXT")
    ctx.set_word(from_word)
    ctx.sg_drive(freq, pin, "SA")
    res = {}
    for tag, (w0, w1) in (("on", (from_word, to_word)), ("off", (to_word, from_word))):
        s.write("DUTCTRL", f"CTRL:STEP {w0},{w1}")
        ctx.word = w1
        s.write("SA", "INIT")
        s.opc("SA")
        y = s.query_values("SA", "TRAC? TRACE1")
        t = s.query_values("SA", "TRAC:X? TRACE1") - 0.1 * sweep_time
        lin = 10 ** (y / 20)
        a0, a1 = np.median(lin[t < 0]), np.median(lin[t > 0.8 * t.max()])
        x = (lin - a0) / (a1 - a0 if a1 != a0 else 1)
        def cross(level):
            idx = np.nonzero((x >= level) if a1 > a0 or tag == "on" else (x >= level))[0]
            idx = idx[t[idx] > 0]
            return float(t[idx[0]]) if idx.size else np.nan
        res[tag] = {"t10": cross(0.1), "t50": cross(0.5), "t90": cross(0.9), "trace": (t, y)}
    ctx.rf_off()
    on, off = res["on"], res["off"]
    m = {"tON_ns": on["t90"] * 1e9, "tRISE_ns": (on["t90"] - on["t10"]) * 1e9, "tOFF_ns": off["t90"] * 1e9,
         "tFALL_ns": (off["t90"] - off["t10"]) * 1e9}
    res_ns = 0.35 / 80e6 * 1e9
    if m["tRISE_ns"] < 3 * res_ns:
        ctx.warn(f"Rise time {m['tRISE_ns']:.1f} ns is below 3x the SA zero-span resolution (RBW 80 MHz -> ≈{res_ns:.1f} ns) -> "
                 "the true value may be shorter (a detector + oscilloscope is recommended)")
    if m["tON_ns"] > 0.7 * sweep_time * 1e9 or not np.isfinite(m["tON_ns"]):
        ctx.warn("Transition near the end of the SA time span -> increase sweep_time and measure again")
    checks = [("ton_ns", m["tON_ns"], freq), ("trise_ns", m["tRISE_ns"], freq), ("settle_ns", m["tON_ns"], freq)]
    return m, {"t_on_s": on["trace"][0], "P_on_dBm": on["trace"][1], "t_off_s": off["trace"][0], "P_off_dBm": off["trace"][1]}, \
        {"from_word": from_word, "to_word": to_word}, checks


# ============================================================ control-device linearity (P0.1dB/P1dB, IIP3)
@routine("ctrl_linearity", "switch|phase_shifter|attenuator", "Control-device linearity (P0.1dB, P1dB, IIP3)", ["Input P0.1dB", "Input P1dB", "IIP3"],
         ["SG", "PM", "SA", "PSU", "DUTCTRL", "SW", "booster (auto)", "pad (auto)"], _risk=3,
         freq=P(None, key=True, auto=f_spec_mid, **SG_R), state=P(None, desc="control state (switch = path, attenuator/phase = word)", auto=lambda p: 1 if p.category == "switch" else 0),
         pin_start=P(None, "dBm", key=True, auto=lambda p: float(np.floor(pin_recommended(p))) - 20, lo=-30, hi=40),
         pin_stop=P(None, "dBm", key=True, auto=lambda p: float(np.floor(pin_recommended(p))), lo=-30, hi=40),
         step=P(1.0, "dB", lo=0.1, hi=5), spacing=P(10e6, "Hz", "IIP3 tone spacing", lo=100e3, hi=200e6))
def ctrl_linearity(ctx: Ctx, freq, state, pin_start, pin_stop, step, spacing):
    """CW power sweep (power meter) for input P0.1dB/P1dB, two-tone (SA) for IIP3. Booster and pad chosen automatically for high input, within the recommended max input."""
    part = ctx.require_part()
    s = ctx.st
    ctx.rf_off()
    if part.supplies:
        ctx.bias_on()
    if part.control.get("type") == "digital" or part.category == "switch":
        ctx.set_word(state)
    ctx.tuner_band(freq)
    cfg = ctx.plan_drive(freq, pin_stop, "PM")
    ctx.ensure_power_cal([freq], ctx.route_state["E"])
    ctx.route(D=1, C=1, A=1, B=2)
    coup = _pm_setup(ctx, freq)
    lout = ctx.l_out(freq, "PM")
    rows = []
    for pin in np.arange(pin_start, pin_stop + 1e-9, step):
        ctx.sg_drive(freq, pin, "PM")
        p_in = float(s.query("PM", "READ2?")) + coup
        p_out = float(s.query("PM", "READ1?")) + lout
        rows.append((p_in, p_out - p_in))
    ctx.rf_off()
    r = np.array(rows)
    pin_m, g = r.T
    comp = np.mean(g[:3]) - g

    def at(x):
        if comp.max() < x:
            return None
        k = int(np.argmax(comp >= x))
        return float(pin_m[k - 1] + (x - comp[k - 1]) / (comp[k] - comp[k - 1]) * (pin_m[k] - pin_m[k - 1])) if k else float(pin_m[0])
    p01, p1 = at(0.1), at(1.0)
    m = {"IP0.1dB_dBm": p01, "IP1dB_dBm": p1, "max_compression_dB": comp.max(), "IL_small_signal_dB": -np.mean(g[:3])}
    if p01 is None:
        ctx.warn(f"No 0.1 dB compression up to the recommended max input ({pin_stop:.1f} dBm) -> P0.1dB > {pin_stop:.1f} dBm")
    mi, di, _ = _imd(ctx, freq, spacing, pin_stop - 16, pin_stop - 4, 2.0, None)
    m["IIP3_dBm"] = mi["IIP3_dBm"]
    m["IM3_dBc@max_drive"] = mi["IM3_dBc@max_drive"]
    checks = [("iip3_dbm", mi["IIP3_dBm"], freq)]
    for key, val in (("p01db_dbm", p01), ("ip01db_dbm", p01), ("ip1db_dbm", p1)):
        if val is not None:
            checks.append((key, val, freq))
    return m, {"Pin_dBm": pin_m, "gain_dB": g, "compression_dB": comp, **{f"imd_{k}": v for k, v in di.items()}}, cfg, checks


# ============================================================ attenuators
@routine("att_states", "attenuator", "Digital attenuation states (all states)", ["Attenuation per state", "State error", "Step error", "Relative phase", "Insertion loss"],
         ["VNA", "PSU", "DUTCTRL", "SW"], start=P(None, key=True, auto=f_spec_lo, **VNA_R), stop=P(None, key=True, auto=f_spec_hi, **VNA_R),
         points=P(5, "pts", lo=1, hi=201))
def att_states(ctx: Ctx, start, stop, points):
    """S21 for all states -> attenuation relative to reference, state error vs ideal (max), step error between adjacent states, relative phase, reference IL."""
    part = ctx.require_part()
    if part.control.get("type") != "digital":
        raise MeasurementError(f"{part.pn} is not a digital attenuator (use att_vva / sparams)")
    ctx.rf_off()
    ctx.bias_on()
    n, lsb = int(part.control["bits"]), float(part.control["lsb_db"])
    pts = int(points)
    s21 = []
    for w in range(2 ** n):
        ctx.set_word(w)
        d = ctx.vna_measure(start, stop if pts > 1 else start + 1e6, max(pts, 2), 1e3, -10, ("S21",))
        s21.append(d["S21"][:pts])
    f = d["f"][:pts]
    s21 = np.array(s21)
    ideal = np.arange(2 ** n)[:, None] * lsb
    att = -(_db(s21) - _db(s21[0]))
    err = att - ideal
    step = np.diff(att, axis=0) - lsb
    relph = -np.degrees(np.angle(s21 / s21[0]))
    il = -_db(s21[0])
    form = (part.specs.get("state_err_db") or {}).get("formula")
    lim = (form[0] + form[1] / 100 * ideal) if form else None
    m = {"IL_ref_dB@mid": il[len(f) // 2], "range_dB": att[-1].min(), "state_err_max_dB": np.abs(err).max(),
         "step_err_max_dB": np.abs(step).max(), "rel_phase_max_deg": np.abs(relph).max()}
    checks = [("il_db", il, f), ("range_db", att[-1], f), ("step_err_db", np.abs(step).max(axis=0), f),
              ("rel_phase_deg", np.abs(relph).max(axis=0), f)]
    if lim is not None:
        worst_state = np.abs(err).max(axis=1)
        checks.append(("state_err_db", worst_state, None, lim[:, 0]))
        m["states_over_limit"] = int((worst_state > lim[:, 0]).sum())
    return m, {"f": f, "state": np.arange(2 ** n), "atten_dB": att, "state_err_dB": err, "step_err_dB": step, "rel_phase_deg": relph}, \
        {"states": 2 ** n}, checks


@routine("att_vva", "attenuator", "VVA curve (attenuation vs control V)", ["Attenuation range", "Slope (dB/V)", "Phase vs attenuation"],
         ["VNA", "DUTCTRL", "SW"], freq=P(None, key=True, auto=f_spec_mid, **VNA_R), v_start=P(0.0, "V", key=True, lo=-5, hi=0),
         v_stop=P(-3.0, "V", key=True, lo=-5, hi=0), step=P(-0.1, "V", key=True, lo=-1, hi=-0.01))
def att_vva(ctx: Ctx, freq, v_start, v_stop, step):
    """Sweep DAC2 voltage and read S21 -> attenuation range, max slope (dB/V), phase change vs attenuation."""
    part = ctx.require_part()
    if part.control.get("type") != "analog":
        raise MeasurementError(f"{part.pn} is not a VVA")
    vs = np.arange(v_start, v_stop + step / 2, step)
    s21 = []
    for v in vs:
        ctx.set_dac(part.control["dac"], float(v))
        d = ctx.vna_measure(freq - 0.5e6, freq + 0.5e6, 3, 1e3, -10, ("S21",))
        s21.append(d["S21"][1])
    ctx.set_dac(part.control["dac"], 0.0)
    s21 = np.array(s21)
    il = -_db(s21)
    att = il - il.min()
    slope = np.gradient(att, vs)
    ph = -np.degrees(np.unwrap(np.angle(s21 / s21[np.argmin(il)])))
    m = {"IL_min_dB": il.min(), "range_dB": att.max(), "slope_max_dB_per_V": np.abs(slope).max(), "phase_shift_max_deg": np.abs(ph).max()}
    return m, {"V": vs, "atten_dB": att, "IL_dB": il, "phase_deg": ph}, {}, [("range_db", att.max(), freq), ("il_db", il.min(), freq)]


# ============================================================ power dividers
@routine("div_sparams", "divider", "Divider S-parameters (split loss, unbalance, isolation)", ["Insertion loss above split", "Amplitude unbalance",
         "Phase unbalance", "Isolation", "VSWR"], ["VNA (4-port)", "SW"],
         start=P(None, key=True, auto=lambda p: max(10e6, p.band[0] * 0.8), **VNA_R), stop=P(None, key=True, auto=lambda p: min(43.5e9, p.band[1] * 1.1), **VNA_R),
         points=P(201, "pts", lo=2, hi=100001))
def div_sparams(ctx: Ctx, start, stop, points):
    """4-port VNA: P1 = sum port, P2/P3/P4 = outputs in groups of 3; measure S21/S31/S41 (transfer) and S32/S42/S43 (output-to-output isolation) -> combine all outputs."""
    part = ctx.require_part()
    n = part.n_out
    split = 10 * np.log10(n) if part.model["kind"] == "wilkinson" else 6.0
    outs = list(range(1, n + 1))
    groups = [outs[i:i + 3] for i in range(0, n, 3)]
    if len(groups[-1]) < 3 and n >= 3:
        groups[-1] = outs[-3:]
    T, ISO, RL = {}, [], []
    for g in groups:
        o2 = g[0]
        o3 = g[1] if len(g) > 1 else 0
        o4 = g[2] if len(g) > 2 else 0
        ps = ["S11", "S21", "S22"] + (["S31", "S32", "S33"] if o3 else []) + (["S41", "S42", "S43", "S44"] if o4 else [])
        d = ctx.vna_measure(start, stop, points, 1e3, -10, tuple(ps), out=o2, f3=o3, f4=o4)
        T[o2] = d["S21"]
        RL += [d["S11"], d["S22"]]
        if o3:
            T[o3] = d["S31"]
            ISO.append(d["S32"])
            RL.append(d["S33"])
        if o4:
            T[o4] = d["S41"]
            ISO += [d["S42"], d["S43"]]
            RL.append(d["S44"])
    f = d["f"]
    tr = np.array([T[k] for k in outs])
    il = -_db(tr) - split
    amp_unb = _db(tr).max(axis=0) - _db(tr).min(axis=0)
    ph = np.degrees(np.angle(tr / tr[0]))
    ph_unb = ph.max(axis=0) - ph.min(axis=0)
    iso = -_db(np.array(ISO)).max(axis=0) if ISO else -_db(np.abs(tr[0]) * 0 + 0.5)
    vswr = np.array([(1 + np.abs(x)) / (1 - np.minimum(np.abs(x), 0.999)) for x in RL]).max(axis=0)
    lo, hi = part.band
    b = (f >= lo) & (f <= hi)
    m = {"split_dB": split, "IL_above_split_worst_dB": il[:, b].max(), "amp_unbal_max_dB": amp_unb[b].max(),
         "phase_unbal_max_deg": ph_unb[b].max(), "isolation_worst_dB": iso[b].min(), "VSWR_max": vswr[b].max()}
    checks = [("il_db", il.max(axis=0), f), ("amp_unbal_db", amp_unb, f), ("phase_unbal_deg", ph_unb, f), ("iso_db", iso, f),
              ("vswr", vswr, f)]
    return m, {"f": f, "IL_above_split_dB": il, "amp_unbal_dB": amp_unb, "phase_unbal_deg": ph_unb, "isolation_dB": iso, "VSWR": vswr}, \
        {"ways": n, "vna_groups": len(groups)}, checks
