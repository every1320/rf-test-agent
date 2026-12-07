"""Measurement routines (common + amplifiers). Each routine returns (metrics, data, conditions[, checks]); Ctx.run() wraps them in a Result.
checks = [(spec key, values, frequencies, [limits])] -> PASS/FAIL only when the datasheet conditions match.
Frequency Hz, power dBm, voltage V, current A, temperature °C. Parameter None = proposal from the part profile.
"""
from __future__ import annotations

import numpy as np

from ..sim import rf
from .context import Ctx, MeasurementError, Param as P, power_path_cal, routine
from .safety import gain_max_est, pin_recommended

GHz = 1e9
VNA_R = dict(lo=10e6, hi=43.5e9, unit="Hz")
SG_R = dict(lo=10e6, hi=44e9, unit="Hz")


def _db(x):
    return rf.db20(x)


def _edges(f, y, level):
    """Edge frequencies (linear interpolation) of the contiguous region with y >= level that contains the maximum."""
    i0 = int(np.argmax(y))
    lo = i0
    while lo > 0 and y[lo - 1] >= level:
        lo -= 1
    hi = i0
    while hi < y.size - 1 and y[hi + 1] >= level:
        hi += 1

    def cross(i, j):
        if y[i] == y[j]:
            return f[i]
        return f[i] + (level - y[i]) * (f[j] - f[i]) / (y[j] - y[i])
    fl = cross(lo - 1, lo) if lo > 0 else f[0]
    fh = cross(hi, hi + 1) if hi < y.size - 1 else f[-1]
    return fl, fh


# ---------------------------------------------------------------- proposals (from the part profile)
def f_spec_lo(p):
    return float(p.cond.get("f", p.band)[0])


def f_spec_hi(p):
    return float(p.cond.get("f", p.band)[1])


def f_spec_mid(p):
    lo, hi = p.cond.get("f", p.band)
    if hi <= lo:
        return float(lo)
    r = hi / max(lo, 1)
    if r > 20:  # ultra-wideband: arithmetic centre (rounded GHz)
        return float(round((lo + hi) / 2 / 1e9) * 1e9)
    return float(np.sqrt(lo * hi) if r > 3 else (lo + hi) / 2)


def band_lo(p):
    return max(float(p.band[0]), 10e6)


def band_hi(p):
    return min(float(p.band[1]), 43.5e9)


def sweep_lo(p):
    return max(10e6, p.band[0] * 0.7)


def sweep_hi(p):
    return min(43.5e9, p.band[1] * 1.3)


def _gain(p):
    return p.spec_value("gain_db") or 15.0


def _psat(p):
    return p.spec_value("psat_dbm") or ((p.spec_value("op1db_dbm") or 15) + (2.5 if p.category == "pa" else 3.0))


def pin_hi_amp(p):
    """Up to near saturation (Psat - gain + 4 dB), within the recommended max, on a 0.5 dB grid."""
    v = min(_psat(p) - _gain(p) + (4.0 if p.category == "pa" else 2.0), pin_recommended(p))
    return float(np.floor(v * 2) / 2)


def pin_lo_amp(p):
    return float(pin_hi_amp(p) - 25.0)


def vdd_nom(p):
    dp = p.drain_pin
    return float(p.supplies[dp]["nom"]) if dp else None


def vna_power(p):
    if p.category in ("pa", "lna"):
        return float(min(-20.0, -10.0 - _gain(p) + 0.0, pin_hi_amp(p) - 30))
    return -10.0


# ============================================================ calibration and common
@routine("cal_vna", "any", "VNA calibration (ECal 2/4-port)", ["VNA calibration"], ["VNA", "SW", "TUNER"],
         start=P(1e9, desc="start", key=True, auto=sweep_lo, **VNA_R), stop=P(20e9, desc="stop", key=True, auto=sweep_hi, **VNA_R),
         points=P(401, "pts", lo=2, hi=100001), nports=P(2, desc="number of calibrated ports", choices=(2, 4)))
def cal_vna(ctx: Ctx, start, stop, points, nports):
    """ECal at the DUT port reference planes for the current routing."""
    ctx.st.cal.pop("vna", None)
    ctx.ensure_vna_cal(start, stop, points, nports=nports)
    return {"calibrated_GHz": [start / GHz, stop / GHz], "points": points, "ports": nports}, {}, {}


@routine("cal_power_path", "any", "Power-path loss calibration (power meter, SA)", ["Path loss calibration"], ["SG", "PM", "SA", "SW", "TUNER"],
         start=P(1e9, key=True, auto=band_lo, **SG_R), stop=P(20e9, key=True, auto=band_hi, **SG_R), points=P(9, "pts", lo=1, hi=401),
         pad=P(1, desc="output pad 1=none 2=20 dB 3=40 dB", choices=(1, 2, 3)), booster=P(False, desc="use the input booster amplifier", choices=(True, False)))
def cal_power_path(ctx: Ctx, start, stop, points, pad, booster):
    """With THRU + input coupler sensor, measure input loss (SG->DUT) and output loss (DUT->power meter/SA) vs frequency."""
    f = np.linspace(start, stop, int(points)) if points > 1 else np.array([start])
    ctx.tuner_band(f)
    ctx.route(H=2 if booster else 1)
    power_path_cal(ctx, f, pad)
    tbl = [ctx.st.cal["power"][ctx._cal_key(pad, x)] for x in f]
    d = {"f": f, "l_in": np.array([t["l_in"] for t in tbl]), "l_out_PM": np.array([t["l_out_PM"] for t in tbl]),
         "l_out_SA": np.array([t["l_out_SA"] for t in tbl])}
    k = len(f) // 2
    return {"l_in_dB@mid": d["l_in"][k], "l_out_PM_dB@mid": d["l_out_PM"][k], "l_out_SA_dB@mid": d["l_out_SA"][k]}, d, {}


@routine("dc_bias", "pa|lna|phase_shifter|switch|attenuator", "Bias on & DC current", ["DC current (quiescent)", "Bias sequencing"],
         ["PSU"], vdd=P(None, "V", "drain/main supply (nominal if empty)", auto=vdd_nom), vgg=P(None, "V", "gate voltage (gate devices; nominal or tuned value if empty)"))
def dc_bias(ctx: Ctx, vdd, vgg):
    """Apply bias in profile order (depletion mode: gate pinch-off -> drain -> gate nominal) and read voltage and current per pin."""
    part = ctx.require_part()
    ctx.rf_off()
    ov = {}
    if vdd is not None and part.drain_pin:
        ov[part.drain_pin] = vdd
    if part.gate_pin:
        g = vgg if vgg is not None else ctx.st.cal.get(("vg_tuned", part.pn, ctx.serial))
        if g is not None:
            ov[part.gate_pin] = g
    ctx.bias_on(ov)
    m, checks = {}, []
    ptot = 0.0
    for pin in part.supplies:
        v, i = ctx.supply(pin)
        m[f"{pin}_V"], m[f"{pin}_mA"] = v, i * 1e3
        ptot += abs(v * i)
    m["P_dc_mW"] = ptot * 1e3
    if part.drain_pin:
        checks.append(("idq_ma", m[f"{part.drain_pin}_mA"], None))
    return m, {}, {}, checks


@routine("amp_bias_tune", "pa|lna", "Gate-bias tuning (target Idq)", ["Idq vs Vgg", "Gate voltage for target Idq"], ["PSU"],
         idq_ma=P(None, "mA", "target quiescent current", key=True, auto=lambda p: p.spec_value("idq_ma"), lo=0.1, hi=5000),
         tol_pct=P(1.0, "%", lo=0.1, hi=10))
def amp_bias_tune(ctx: Ctx, idq_ma, tol_pct):
    """Gate devices: raise Vgg from pinch-off and bisect to the target Idq (compensates per-unit Vp spread). The resulting Vgg is used by later measurements."""
    part = ctx.require_part()
    g = part.gate_pin
    if g is None:
        raise MeasurementError(f"{part.pn} is self-biased and has no gate bias (no tuning needed)")
    ctx.rf_off()
    s = part.supplies[g]
    lo, hi = s["vp"] * 1.15 - 0.3, min(s.get("max", 0.0), s["nom"] * 0.4)
    lo = max(lo, s.get("min", lo))
    ctx.bias_on({g: lo})
    ch = s["ch"]
    trace = []
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        ctx.st.write("PSU", f"VOLT {mid:.4f},(@{ch})")
        ctx.st.wait(0.05)
        i = ctx.supply()[1] * 1e3
        trace.append((mid, i))
        if abs(i - idq_ma) <= idq_ma * tol_pct / 100:
            break
        if i < idq_ma:
            lo = mid
        else:
            hi = mid
    ctx.bias_state[g] = mid
    ctx.st.cal[("vg_tuned", part.pn, ctx.serial)] = mid
    tr = np.array(sorted(trace))
    return {"Vgg_V": mid, "Idq_mA": trace[-1][1], "target_mA": idq_ma, "iterations": len(trace)}, \
        {"Vgg_V": tr[:, 0], "Idq_mA": tr[:, 1]}, {}, [("idq_ma", trace[-1][1], None)]


def _amp_bias(ctx, vdd=None):
    part = ctx.require_part()
    ov = {}
    if vdd is not None and part.drain_pin:
        ov[part.drain_pin] = vdd
    if part.gate_pin:
        g = ctx.st.cal.get(("vg_tuned", part.pn, ctx.serial))
        if g is None:
            ctx.run("amp_bias_tune")
            g = ctx.st.cal.get(("vg_tuned", part.pn, ctx.serial))
        ov[part.gate_pin] = g
    return ctx.bias_on(ov)


# ============================================================ amplifier: small signal
@routine("amp_sparams", "pa|lna", "Small-signal S-parameters & stability", ["Gain", "Gain flatness", "Input/Output return loss", "Isolation", "Stability (K, μ)"],
         ["VNA", "PSU", "SW"], start=P(None, key=True, auto=sweep_lo, **VNA_R), stop=P(None, key=True, auto=sweep_hi, **VNA_R),
         points=P(401, "pts", lo=11, hi=100001), power=P(None, "dBm", "VNA port power", auto=vna_power, lo=-60, hi=0),
         vdd=P(None, "V", auto=vdd_nom))
def amp_sparams(ctx: Ctx, start, stop, points, power, vdd):
    """After bias, 4 S-parameters -> gain, flatness (operating band), match, isolation, stability (K, μ)."""
    part = ctx.require_part()
    ctx.rf_off()
    _amp_bias(ctx, vdd)
    d = ctx.vna_measure(start, stop, points, 1e3, power)
    f = d["f"]
    s11, s21, s12, s22 = d["S11"], d["S21"], d["S12"], d["S22"]
    delta = s11 * s22 - s12 * s21
    k = (1 - abs(s11) ** 2 - abs(s22) ** 2 + abs(delta) ** 2) / (2 * abs(s12 * s21))
    mu = (1 - abs(s11) ** 2) / (abs(s22 - delta * np.conj(s11)) + abs(s12 * s21))
    lo, hi = part.band
    band = (f >= lo) & (f <= hi)
    g = _db(s21)
    m = {"gain_dB@spec_mid": float(np.interp(f_spec_mid(part), f, g)), "gain_min_dB": g[band].min(), "gain_max_dB": g[band].max(),
         "gain_flatness_dB": g[band].max() - g[band].min(), "S11_worst_dB": _db(s11)[band].max(),
         "S22_worst_dB": _db(s22)[band].max(), "isolation_dB": -_db(s12)[band].max(), "K_min": k.min(), "mu_min": mu.min(),
         "unconditionally_stable": bool(mu.min() > 1)}
    if not m["unconditionally_stable"]:
        ctx.warn(f"μ min {mu.min():.2f} < 1 (conditionally stable) -> risk of oscillation under source/load mismatch (load-pull)")
    data = {"f": f, "S11_dB": _db(s11), "S21_dB": g, "S12_dB": _db(s12), "S22_dB": _db(s22), "K": k, "mu": mu}
    checks = [("gain_db", g, f), ("s11_db", _db(s11), f)]
    return m, data, {}, checks


# ============================================================ amplifier: noise
def _nf_point(ctx, f, do_cal=True):
    s = ctx.st
    a = 4 if f < 1.0e9 else 2
    if do_cal:
        s.write("SA", f"CONF:NFIG;:NFIG:FREQ {f:.0f};:NFIG:BAND 4MHz;:INP:GAIN:STAT ON;:INP:ATT 0;:AVER:COUN 16")
        s.write("SA", "NFIG:CORR:ENR:AUTO ON")
        ctx.route(A=a, B=1, D=2, E=1)
        s.write("SA", "NFIG:CAL:INIT")
        s.check("SA")
    ctx.route(A=a, B=1, D=1, C=1)
    lb = float(s.query("SW", f"ROUT:PATH:LOSS? A,{a},{f:.0f}"))
    s.write("SA", f"NFIG:CORR:LOSS:BEF {lb:.3f}")
    nf, g = s.query_values("SA", "READ:NFIG?")
    s.check("SA")
    return nf, g, lb


@routine("amp_nf", "pa|lna", "Noise figure (Y-factor)", ["Noise figure", "Gain (noise mode)"], ["SA", "NS/NS2", "PSU", "SW"],
         start=P(None, key=True, auto=f_spec_lo, lo=10e6, hi=40e9, unit="Hz"), stop=P(None, key=True, auto=f_spec_hi, lo=10e6, hi=40e9, unit="Hz"),
         points=P(7, "pts", lo=1, hi=101), vdd=P(None, "V", auto=vdd_nom))
def amp_nf(ctx: Ctx, start, stop, points, vdd):
    """Smart noise source (low-band 346B class below 1 GHz) with ENR table, two-stage THRU calibration, input-loss compensation -> NF and gain."""
    f = np.linspace(start, stop, int(points)) if points > 1 else np.array([start])
    ctx.check_band(f)
    ctx.rf_off()
    ctx.tuner_band(f)
    ctx.st.write("TUNER", "TUN1:INIT;:TUN2:INIT")
    ctx.st.opc("TUNER")
    _amp_bias(ctx, vdd)
    nf, g = [], []
    for fi in f:
        a, b, _ = _nf_point(ctx, fi)
        nf.append(a)
        g.append(b)
    nf, g = np.array(nf), np.array(g)
    k = int(np.argmin(np.abs(f - f_spec_mid(ctx.part))))
    return {"NF_dB@spec_mid": nf[k], "NF_max_dB": nf.max(), "NF_min_dB": nf.min(), "gain_dB@spec_mid": g[k]}, \
        {"f": f, "NF_dB": nf, "gain_dB": g}, {"noise_source": "346B (10 MHz–18 GHz)" if f.max() < 1e9 else "346CK01 (1–50 GHz)"}, \
        [("nf_db", nf, f)]


@routine("amp_noise_params", "lna", "Noise parameters (source-pull)", ["Fmin", "Γopt", "Rn", "NF contours"], ["SA", "NS", "TUNER", "PSU", "SW"],
         freq=P(None, key=True, auto=f_spec_mid, lo=0.4e9, hi=40e9, unit="Hz"), rings=P(3, "", "number of |Γs| rings (0.15 spacing)", lo=1, hi=5),
         angles=P(8, "", lo=4, hi=24), vdd=P(None, "V", auto=vdd_nom))
def amp_noise_params(ctx: Ctx, freq, rings, angles, vdd):
    """NF on a Γs grid with the source tuner (LOW/HIGH set by band) -> least squares F·Gs = a·Gs + Rn|Ys|² + c·Bs + d -> Fmin, Γopt, Rn."""
    s = ctx.st
    ctx.rf_off()
    ctx.tuner_band(freq)
    _amp_bias(ctx, vdd)
    s.write("TUNER", f"TUN1:FREQ {freq:.0f};:TUN2:FREQ {freq:.0f};:TUN1:INIT;:TUN2:INIT")
    s.opc("TUNER")
    _nf_point(ctx, freq)
    pts = [0j] + [rf.polar(0.15 * k, a) for k in range(1, rings + 1) for a in np.linspace(0, 360, angles, endpoint=False)]
    gam, nfs = [], []
    for g in pts:
        s.write("TUNER", f"TUN1:GAMM {abs(g):.3f},{np.degrees(np.angle(g)):.1f}")
        s.opc("TUNER")
        mag, ang = s.query_values("TUNER", "TUN1:GAMM?")
        nf, _, _ = _nf_point(ctx, freq, do_cal=False)
        gam.append(rf.polar(mag, ang))
        nfs.append(nf)
    s.write("TUNER", "TUN1:INIT")
    s.opc("TUNER")
    gam, nfs = np.array(gam), np.array(nfs)
    Fl = 10 ** (nfs / 10)
    y = (1 - gam) / (1 + gam) / rf.Z0
    Gs, Bs = y.real, y.imag
    A = np.column_stack([Gs, Gs ** 2 + Bs ** 2, Bs, np.ones_like(Gs)])
    a, rn, c, dd = np.linalg.lstsq(A, Fl * Gs, rcond=None)[0]
    bopt = -c / (2 * rn)
    gopt_ = np.sqrt(max(dd / rn - bopt ** 2, 1e-12))
    fmin = a + 2 * rn * gopt_
    yopt = gopt_ + 1j * bopt
    gopt = (1 / rf.Z0 - yopt) / (1 / rf.Z0 + yopt)
    m = {"Fmin_dB": 10 * np.log10(fmin), "Rn_ohm": rn, "Gamma_opt_mag": abs(gopt), "Gamma_opt_deg": np.degrees(np.angle(gopt)),
         "NF_50ohm_dB": nfs[0]}
    return m, {"gamma": gam, "NF_dB": nfs}, {}


# ============================================================ amplifier: large signal
def _pm_setup(ctx, f):
    s = ctx.st
    coup = float(s.query("PM", "COUP:FACT?"))
    s.write("PM", f"SENS1:FREQ {f:.0f};:SENS2:FREQ {f:.0f}")
    return coup


@routine("amp_power_sweep", "pa|lna", "CW power sweep (P1dB, Psat, PAE)", ["Gain", "P1dB", "Psat", "PAE", "Drain efficiency", "Idd vs Pout"],
         ["SG", "PM", "PSU", "SW", "TUNER", "booster (auto)", "pad (auto)"], _risk=3,
         freq=P(None, key=True, auto=f_spec_mid, **SG_R), pin_start=P(None, "dBm", "DUT input start", key=True, auto=pin_lo_amp, lo=-60, hi=40),
         pin_stop=P(None, "dBm", "DUT input stop", key=True, auto=pin_hi_amp, lo=-60, hi=40), step=P(0.5, "dB", key=True, lo=0.05, hi=5),
         vdd=P(None, "V", auto=vdd_nom), stop_compression=P(6.0, "dB", "stop early at this compression (DUT protection)", lo=1, hi=10))
def amp_power_sweep(ctx: Ctx, freq, pin_start, pin_stop, step, vdd, stop_compression):
    """CW power sweep referenced to the DUT input plane. Input = coupler sensor, output = power meter (auto pad), PAE/DE from PSU current.
    If the SG maximum output is not enough, the booster amplifier is inserted automatically."""
    part = ctx.require_part()
    s = ctx.st
    if pin_stop <= pin_start:
        raise MeasurementError("pin_stop must be greater than pin_start")
    ctx.check_band([freq])
    ctx.rf_off()
    ctx.tuner_band(freq)
    s.write("TUNER", "TUN1:INIT;:TUN2:INIT")
    s.opc("TUNER")
    cfg = ctx.plan_drive(freq, pin_stop, "PM")
    ctx.ensure_power_cal([freq], ctx.route_state["E"])
    ctx.route(D=1, C=1)
    _amp_bias(ctx, vdd)
    ctx.route(A=1, B=2)
    coup = _pm_setup(ctx, freq)
    lout = ctx.l_out(freq, "PM")
    rows, g0 = [], None
    for pin in np.arange(pin_start, pin_stop + 1e-9, step):
        ctx.sg_drive(freq, pin, "PM")
        p_in = float(s.query("PM", "READ2?")) + coup
        p_out = float(s.query("PM", "READ1?")) + lout
        v, i = ctx.supply()
        g = p_out - p_in
        g0 = g if g0 is None else g0
        pae = (rf.dbm2w(p_out) - rf.dbm2w(p_in)) / max(v * i, 1e-9) * 100
        de = rf.dbm2w(p_out) / max(v * i, 1e-9) * 100
        rows.append((p_in, p_out, g, i, pae, de))
        if g0 - g > stop_compression:
            ctx.warn(f"Gain compression {g0 - g:.1f} dB reached -> sweep stopped early (DUT protection)")
            break
    ctx.rf_off()
    s.check("PM", ignore=("over range",))
    r = np.array(rows)
    pin_m, pout, gain, idd, pae, de = r.T
    gss = float(np.mean(gain[:3]))
    comp = gss - gain

    def at_comp(x):
        if comp.max() < x:
            return None, None
        k = int(np.argmax(comp >= x))
        if k == 0:
            return pin_m[0], pout[0]
        t = (x - comp[k - 1]) / (comp[k] - comp[k - 1])
        return pin_m[k - 1] + t * (pin_m[k] - pin_m[k - 1]), pout[k - 1] + t * (pout[k] - pout[k - 1])
    ip1, op1 = at_comp(1.0)
    ip3, op3 = at_comp(3.0)
    m = {"gain_ss_dB": gss, "IP1dB_dBm": ip1, "OP1dB_dBm": op1, "OP3dB_dBm": op3, "Pout_max_dBm": pout.max(),
         "PAE_max_pct": pae.max(), "DE_at_Pout_max_pct": de[np.argmax(pout)], "Idd_q_mA": idd[0] * 1e3}
    if op1 is None:
        ctx.warn("1 dB compression not reached -> raise the input upper limit (within guardrail and SG/booster limits)")
    if comp.max() < 2.5:
        ctx.warn(f"Max compression {comp.max():.1f} dB -> Pout_max is a lower-bound estimate of Psat")
    ilim = (part.supplies.get(part.drain_pin) or {}).get("i_lim")
    if ilim and idd.max() >= 0.98 * ilim:
        ctx.warn(f"Drain current reached the PSU current limit ({ilim:g} A, CC mode) -> output near saturation is limited by the supply, "
                 "not the DUT. Raise the limit (within the part rating) for a true Psat/P1dB")
    data = {"Pin_dBm": pin_m, "Pout_dBm": pout, "gain_dB": gain, "Idd_mA": idd * 1e3, "PAE_pct": pae, "DE_pct": de}
    checks = [("gain_db", gss, freq)]
    if op1 is not None:
        checks.append(("op1db_dbm", op1, freq))
    if comp.max() >= 2.5:
        checks += [("psat_dbm", pout.max(), freq), ("pae_pct", pae.max(), freq)]
    return m, data, cfg, checks


@routine("amp_amam_ampm", "pa", "AM-AM / AM-PM (VNA power sweep)", ["AM-AM", "AM-PM"], ["VNA", "PSU", "SW", "pad (auto)"], _risk=2,
         freq=P(None, key=True, auto=f_spec_mid, **VNA_R), p_start=P(None, "dBm", "DUT input start", key=True, auto=pin_lo_amp, lo=-60, hi=13),
         p_stop=P(None, "dBm", "DUT input stop", key=True, auto=lambda p: min(pin_hi_amp(p), 8.0), lo=-60, hi=13),
         step=P(1.0, "dB", lo=0.2, hi=5), vdd=P(None, "V", auto=vdd_nom))
def amp_amam_ampm(ctx: Ctx, freq, p_start, p_stop, step, vdd):
    """Raise VNA source power (input-plane referenced, path calibrated) and track S21 magnitude/phase change vs small signal. Limited by VNA source max (+13/+10 dBm)."""
    part = ctx.require_part()
    span = 2e6
    ctx.rf_off()
    pad = ctx.guard.choose_pad(part, p_stop, "VNA")
    ctx.guard.rf_drive(part, p_stop, None, None, True, pad)
    ctx.route(E=pad, H=1)
    ctx.ensure_power_cal([freq], pad)
    _amp_bias(ctx, vdd)
    lin = ctx.l_in(freq, pad) or 0.0
    lin_vna = lin - 0.1  # loss difference between the SG path and the VNA P1 path (characterized)
    ctx.tuner_band(freq)
    ctx.route(D=1, C=1)
    ctx.ensure_vna_cal(freq - span / 2, freq + span / 2, 3, 1e3, p_start + lin_vna)
    ctx.route(A=3, B=3)
    ctx.vna_setup(freq - span / 2, freq + span / 2, 3, 1e3, max(p_start + lin_vna, -60))
    rows = []
    for p in np.arange(p_start, p_stop + 1e-9, step):
        port = p + lin_vna
        if port > 10.0:
            ctx.warn(f"VNA source max reached -> points at {p:.1f} dBm and above skipped")
            break
        ctx.guard.rf_drive(part, p, "VNA", ctx.l_out(freq, "PM", pad), True, pad)
        ctx.st.write("VNA", f"SOUR:POW {port:g}")
        d = ctx.vna_sweep(("S21",))
        rows.append((p, d["S21"][1]))
    s21 = np.array([r[1] for r in rows])
    pw = np.array([r[0] for r in rows])
    am = _db(s21) - _db(s21[0])
    pm = np.degrees(np.unwrap(np.angle(s21) - np.angle(s21[0])))
    k = int(np.argmax(am <= -1)) if (am <= -1).any() else None
    m = {"gain_ss_dB": _db(s21[0]), "Pin_at_1dB_comp_dBm": pw[k] if k else None,
         "AM_PM_at_1dB_comp_deg": pm[k] if k else None, "AM_PM_max_deg": pm[np.argmax(np.abs(pm))]}
    return m, {"Pin_dBm": pw, "AM_AM_dB": am, "AM_PM_deg": pm}, {"pad_dB": [0, 20, 40][pad - 1]}


@routine("amp_freq_sweep", "pa|lna", "Gain & high-drive output vs frequency", ["Gain vs frequency", "Pout(high drive) vs frequency"],
         ["SG", "PM", "PSU", "SW", "booster (auto)", "pad (auto)"], _risk=3,
         start=P(None, key=True, auto=band_lo, **SG_R), stop=P(None, key=True, auto=band_hi, **SG_R), points=P(7, "pts", lo=2, hi=41),
         pin_ss=P(None, "dBm", "small-signal input", auto=lambda p: pin_hi_amp(p) - 20, lo=-60, hi=30),
         pin_sat=P(None, "dBm", "high-drive input", key=True, auto=pin_hi_amp, lo=-40, hi=40), vdd=P(None, "V", auto=vdd_nom))
def amp_freq_sweep(ctx: Ctx, start, stop, points, pin_ss, pin_sat, vdd):
    """Measure small-signal gain and high-drive output (near saturation) at each frequency."""
    s = ctx.st
    f = np.linspace(start, stop, int(points))
    ctx.check_band(f)
    ctx.rf_off()
    ctx.tuner_band(f)
    cfg = ctx.plan_drive(f, pin_sat, "PM")
    ctx.ensure_power_cal(f, ctx.route_state["E"])
    ctx.route(D=1, C=1)
    _amp_bias(ctx, vdd)
    ctx.route(A=1, B=2)
    g, ps = [], []
    for fi in f:
        coup = _pm_setup(ctx, fi)
        lout = ctx.l_out(fi, "PM")
        ctx.sg_drive(fi, pin_ss, "PM")
        g.append(float(s.query("PM", "READ1?")) + lout - (float(s.query("PM", "READ2?")) + coup))
        ctx.sg_drive(fi, pin_sat, "PM")
        ps.append(float(s.query("PM", "READ1?")) + lout)
    ctx.rf_off()
    g, ps = np.array(g), np.array(ps)
    return {"gain_min_dB": g.min(), "gain_max_dB": g.max(), "gain_flatness_dB": g.max() - g.min(),
            "Pout_hd_min_dBm": ps.min(), "Pout_hd_max_dBm": ps.max()}, {"f": f, "gain_dB": g, "Pout_hd_dBm": ps}, cfg, \
        [("gain_db", g, f)]


@routine("amp_harmonics", "pa|lna", "Harmonics", ["2nd harmonic", "3rd harmonic"], ["SG", "SA", "PSU", "SW", "pad (auto)"], _risk=3,
         freq=P(None, key=True, auto=f_spec_mid, **SG_R), pin=P(None, "dBm", "DUT input", key=True, auto=lambda p: pin_hi_amp(p) - 4, lo=-60, hi=40),
         n_harm=P(3, lo=2, hi=5), vdd=P(None, "V", auto=vdd_nom))
def amp_harmonics(ctx: Ctx, freq, pin, n_harm, vdd):
    """SA harmonic mode. Orders above the SA range (67 GHz) are 'not measurable'. Harmonic path loss is extrapolated from the calibration as a+b√f."""
    s = ctx.st
    ctx.rf_off()
    ctx.tuner_band(freq)
    cfg = ctx.plan_drive(freq, pin, "SA")
    pad = ctx.route_state["E"]
    fc = np.linspace(max(freq * 0.7, 10e6), min(freq * 1.3, 44e9), 5)
    ctx.ensure_power_cal(np.r_[fc, freq], pad)
    ctx.route(D=1, C=1)
    _amp_bias(ctx, vdd)
    ctx.route(A=1, B=1)
    s.write("SA", f"CONF:HARM;:FREQ:CENT {freq:.0f};:BAND 100kHz;:HARM:NUMB {n_harm};:INP:ATT 10;:INP:GAIN:STAT OFF")
    ctx.sg_drive(freq, pin, "SA")
    r = s.query_values("SA", "READ:HARM?")
    ctx.rf_off()
    lout = ctx.l_out(freq, "SA")
    keys = [k for k in ctx.st.cal["power"] if k[:3] == (pad, ctx.route_state["T"], ctx.route_state["H"])]
    fk = np.array(sorted(k[3] for k in keys))
    lk = np.array([ctx.st.cal["power"][(pad, ctx.route_state["T"], ctx.route_state["H"], x)]["l_out_SA"] for x in fk])
    b, a = np.polyfit(np.sqrt(fk / GHz), lk, 1)
    m = {"Pout_fund_dBm": r[0] + lout}
    hs = {}
    for n, v in zip(range(2, n_harm + 1), r[1:]):
        fn = n * freq
        if v > 1e30:
            m[f"H{n}_dBc"] = None
            ctx.warn(f"H{n} ({fn/GHz:.1f} GHz) is above the SA range (67 GHz) -> not measurable")
            continue
        l_est = a + b * np.sqrt(fn / GHz)
        m[f"H{n}_dBc"] = v + (l_est - lout)
        hs[n] = m[f"H{n}_dBc"]
    if hs:
        ctx.warn("Harmonic path loss is extrapolated from the fundamental-band calibration as a+b√f (about ±1 dB uncertainty)")
    return m, {"harmonic_order": list(hs), "dBc": list(hs.values())}, cfg


def _imd(ctx, freq, spacing, pin_start, pin_stop, step, vdd):
    s = ctx.st
    ctx.rf_off()
    ctx.tuner_band(freq)
    cfg = ctx.plan_drive(freq, pin_stop, "SA")
    ctx.ensure_power_cal([freq], ctx.route_state["E"])
    ctx.route(D=1, C=1)
    if ctx.part.category in ("pa", "lna"):
        _amp_bias(ctx, vdd)
    elif ctx.part.supplies:
        ctx.bias_on()
    ctx.route(A=1, B=1)
    lout = ctx.l_out(freq, "SA")
    s.write("SA", f"CONF:TOI;:FREQ:CENT {freq:.0f};:FREQ:SPAN {6 * spacing:g};:BAND {spacing / 1000:g};:INP:ATT 20")
    s.write("SG", f"RAD:TTON:SPAC {spacing:g};:RAD:TTON ON")
    rows = []
    for pin in np.arange(pin_start, pin_stop + 1e-9, step):
        ctx.sg_drive(freq, pin, "SA")
        tl, tu, il, iu, toi = s.query_values("SA", "READ:TOI?")
        tone = (tl + tu) / 2 + lout
        im3 = max(il, iu) + lout
        rows.append((pin, tone, im3, tone - im3, tone + (tone - im3) / 2))
    ctx.rf_off()
    s.write("SG", "RAD:TTON OFF")
    s.check("SA", ignore=("IF OVLD",))
    r = np.array(rows)
    pin_m, tone, im3, dbc, oip3 = r.T
    slope = np.diff(im3) / np.maximum(np.diff(tone), 1e-6)
    good = np.zeros(len(rows), bool)
    for k, sl in enumerate(slope):
        if 2.5 <= sl <= 3.5 and dbc[k] > 15:
            good[k] = good[k + 1] = True
    if good.any():
        oip3_ss = float(np.median(oip3[good]))
    else:
        oip3_ss = float(oip3[np.argmax(dbc)])
        ctx.warn("No 3:1 IM3 slope region found (noise floor or saturation) -> adjust the drive range")
    g = tone[0] - (pin_m[0] - 3)
    return {"OIP3_dBm": oip3_ss, "IIP3_dBm": oip3_ss - g, "IM3_dBc@max_drive": dbc[-1], "gain_dB": g}, \
        {"Pin_total_dBm": pin_m, "Pout_per_tone_dBm": tone, "IM3_dBm": im3, "IM3_dBc": dbc, "OIP3_dBm": oip3}, cfg


@routine("amp_imd3", "pa|lna", "Two-tone IMD (IMD3, OIP3, IIP3)", ["IMD3", "OIP3", "IIP3"], ["SG", "SA", "PSU", "SW", "pad (auto)"], _risk=2,
         freq=P(None, key=True, auto=f_spec_mid, **SG_R), spacing=P(10e6, "Hz", "tone spacing", key=True, lo=100e3, hi=200e6),
         pin_start=P(None, "dBm", "two-tone total input start", key=True, auto=lambda p: pin_hi_amp(p) - 30, lo=-60, hi=40),
         pin_stop=P(None, "dBm", "two-tone total input stop", key=True, auto=lambda p: pin_hi_amp(p) - 10, lo=-60, hi=40),
         step=P(2.0, "dB", lo=0.5, hi=5), vdd=P(None, "V", auto=vdd_nom))
def amp_imd3(ctx: Ctx, freq, spacing, pin_start, pin_stop, step, vdd):
    """Raise two-tone drive, read tones and IM3 -> extrapolate OIP3/IIP3 from the 3:1 IM3 slope region."""
    m, d, c = _imd(ctx, freq, spacing, pin_start, pin_stop, step, vdd)
    return m, d, c, [("oip3_dbm", m["OIP3_dBm"], freq)]


@routine("amp_evm_aclr", "pa", "Modulated (EVM, ACLR, OFDM)", ["EVM", "ACLR", "Max Pout @ EVM spec"], ["SG", "SA", "PSU", "SW", "pad (auto)"], _risk=3,
         freq=P(None, key=True, auto=f_spec_mid, **SG_R), modulation=P("QAM64", key=True, choices=("QPSK", "QAM16", "QAM64", "QAM256")),
         bw=P(None, "Hz", "channel bandwidth", key=True, auto=lambda p: float(min(100e6, (p.band[1] - p.band[0]) / 4)), lo=1e6, hi=800e6),
         pin_start=P(None, "dBm", "average input start", auto=lambda p: pin_hi_amp(p) - 24, lo=-60, hi=40),
         pin_stop=P(None, "dBm", "average input stop", auto=lambda p: pin_hi_amp(p) - 4, lo=-60, hi=40), step=P(2.0, "dB", lo=0.5, hi=5),
         evm_spec=P(8.0, "%", "EVM limit (NR 64QAM 8 %)", key=True, lo=0.1, hi=30), vdd=P(None, "V", auto=vdd_nom))
def amp_evm_aclr(ctx: Ctx, freq, modulation, bw, pin_start, pin_stop, step, evm_spec, vdd):
    """Sweep OFDM (CP+WOLA) average input -> EVM, ACLR and the max output that meets the EVM limit (interpolated)."""
    s = ctx.st
    ctx.rf_off()
    ctx.tuner_band(freq)
    cfg = ctx.plan_drive(freq, pin_stop + 8, "SA", p_avg_max=pin_stop)  # pad chosen with PAPR margin (+8 dB)
    ctx.ensure_power_cal([freq], ctx.route_state["E"])
    ctx.route(D=1, C=1)
    _amp_bias(ctx, vdd)
    ctx.route(A=1, B=1)
    lout = ctx.l_out(freq, "SA")
    s.write("SG", f"RAD:MOD:TYPE {modulation};:RAD:MOD:BAND {bw:g};:RAD:MOD ON")
    s.write("SA", f"FREQ:CENT {freq:.0f};:EVM:MOD {modulation};:ACP:CARR:BAND {0.95 * bw:g};:ACP:OFFS {bw:g};:INP:ATT 10")
    rows = []
    for pin in np.arange(pin_start, pin_stop + 1e-9, step):
        ctx.sg_drive(freq, pin, "SA")
        evm, evm_pk, mer, p = s.query_values("SA", "READ:EVM?")
        main, lo, hi = s.query_values("SA", "READ:ACP?")
        rows.append((pin, p + lout, evm, max(lo, hi)))
    ctx.rf_off()
    s.write("SG", "RAD:MOD OFF")
    s.check("SA", ignore=("IF OVLD",))
    r = np.array(rows)
    pin_m, pout, evm, aclr = r.T
    ok = evm <= evm_spec
    pmax = None
    if ok.any() and not ok.all():
        k = int(np.argmax(~ok))
        if k > 0:
            t = (evm_spec - evm[k - 1]) / (evm[k] - evm[k - 1])
            pmax = pout[k - 1] + t * (pout[k] - pout[k - 1])
    elif ok.all():
        ctx.warn("EVM limit met at every drive level -> max output is above the sweep upper limit")
        pmax = pout[-1]
    m = {"EVM_min_pct": evm.min(), "Pout_max_at_EVM_spec_dBm": pmax, "ACLR_at_low_drive_dBc": aclr[0],
         "ACLR_at_Pout_max_dBc": float(np.interp(pmax, pout, aclr)) if pmax is not None else None}
    return m, {"Pin_dBm": pin_m, "Pout_dBm": pout, "EVM_pct": evm, "ACLR_dBc": aclr}, cfg


@routine("amp_loadpull", "pa", "Load-pull (Pout & PAE contours)", ["Load-pull Pout contour", "Load-pull PAE contour", "Γopt (power/PAE)"],
         ["SG", "PM", "TUNER", "PSU", "SW", "pad (auto)"], _risk=3,
         freq=P(None, key=True, auto=f_spec_mid, lo=0.4e9, hi=44e9, unit="Hz"), pin=P(None, "dBm", key=True, auto=lambda p: pin_hi_amp(p) - 3, lo=-40, hi=40),
         rings=P(4, "", "number of |Γ| rings (0.15 spacing)", lo=1, hi=5), angles=P(12, "", lo=4, hi=36), vdd=P(None, "V", auto=vdd_nom))
def amp_loadpull(ctx: Ctx, freq, pin, rings, angles, vdd):
    """Pout, Idd and PAE on a load-tuner Γ grid. Tuner loss (LOSS?) corrects to the DUT plane. Optimum Γ from a quadratic surface fit."""
    part = ctx.require_part()
    s = ctx.st
    ctx.rf_off()
    ctx.tuner_band(freq)
    cfg = ctx.plan_drive(freq, pin + 1, "PM")
    ctx.ensure_power_cal([freq], ctx.route_state["E"])
    ctx.route(D=1, C=1)
    _amp_bias(ctx, vdd)
    ctx.route(A=1, B=2)
    s.write("TUNER", f"TUN1:FREQ {freq:.0f};:TUN2:FREQ {freq:.0f};:TUN1:INIT;:TUN2:INIT")
    s.opc("TUNER")
    loss0 = float(s.query("TUNER", "TUN2:LOSS?"))
    coup = _pm_setup(ctx, freq)
    lout = ctx.l_out(freq, "PM")
    pts = [0j] + [rf.polar(0.15 * k, a) for k in range(1, rings + 1) for a in np.linspace(0, 360, angles, endpoint=False)]
    rows = []
    for g in pts:
        ctx.rf_off()
        ctx.guard.tuner(part, abs(g), pin)
        s.write("TUNER", f"TUN2:GAMM {abs(g):.3f},{np.degrees(np.angle(g)):.1f}")
        s.opc("TUNER")
        mag, ang = s.query_values("TUNER", "TUN2:GAMM?")
        dl = float(s.query("TUNER", "TUN2:LOSS?")) - loss0
        ctx.sg_drive(freq, pin, "PM")
        p_in = float(s.query("PM", "READ2?")) + coup
        p_out = float(s.query("PM", "READ1?")) + lout + dl
        v, i = ctx.supply()
        pae = (rf.dbm2w(p_out) - rf.dbm2w(p_in)) / max(v * i, 1e-9) * 100
        rows.append((rf.polar(mag, ang), p_out, pae, i))
    ctx.rf_off()
    s.write("TUNER", "TUN2:INIT")
    s.opc("TUNER")
    gam = np.array([r[0] for r in rows])
    pout = np.array([r[1] for r in rows])
    pae = np.array([r[2] for r in rows])
    ip, ie = int(np.argmax(pout)), int(np.argmax(pae))

    def vertex(z):
        x, y = gam.real, gam.imag
        A = np.column_stack([np.ones_like(x), x, y, x * x, y * y, x * y])
        c = np.linalg.lstsq(A, z, rcond=None)[0]
        H = np.array([[2 * c[3], c[5]], [c[5], 2 * c[4]]])
        try:
            v = np.linalg.solve(H, -c[1:3])
        except np.linalg.LinAlgError:
            return None
        gg = complex(v[0], v[1])
        return [abs(gg), np.degrees(np.angle(gg))] if abs(gg) < 0.8 and np.all(np.linalg.eigvalsh(H) < 0) else None
    m = {"Pout_max_dBm": pout[ip], "Gamma_opt_power_grid": [abs(gam[ip]), np.degrees(np.angle(gam[ip]))],
         "Gamma_opt_power_fit": vertex(pout), "PAE_max_pct": pae[ie],
         "Gamma_opt_PAE_grid": [abs(gam[ie]), np.degrees(np.angle(gam[ie]))], "Gamma_opt_PAE_fit": vertex(pae),
         "Pout_50ohm_dBm": pout[0], "improvement_vs_50ohm_dB": pout[ip] - pout[0]}
    return m, {"gamma": gam, "Pout_dBm": pout, "PAE_pct": pae, "Idd_mA": np.array([r[3] for r in rows]) * 1e3}, cfg


# ============================================================ temperature and spectrum
@routine("set_temperature", "any", "Set chamber temperature & soak", ["Chamber control", "Thermal soak"], ["CHAMBER", "DUTCTRL"],
         temp=P(25.0, "°C", key=True, lo=-40, hi=85), tol=P(0.5, "°C", "settling tolerance", lo=0.1, hi=3),
         soak=P(300.0, "s", "time to stay within tolerance", lo=0, hi=3600), timeout=P(5400.0, "s", lo=60, hi=14400))
def set_temperature(ctx: Ctx, temp, tol, soak, timeout):
    """Set the chamber target -> wait (virtual time) until the board thermocouple stays within tol for the soak time."""
    ctx.guard.temperature(temp)
    s = ctx.st
    r = s.query("CHAMBER", f"TEMP, S{temp:.1f}")
    if not r.startswith("OK"):
        raise MeasurementError(f"chamber: {r}")
    s.query("CHAMBER", "MODE, CONSTANT")
    t0, stable_since, trace = s.now(), None, []
    while s.now() - t0 < timeout:
        s.wait(30.0)
        tb = float(s.query("DUTCTRL", "TEMP:BOARD?"))
        tc = float(s.query("CHAMBER", "TEMP?").split(",")[0])
        trace.append((s.now() - t0, tc, tb))
        if abs(tb - temp) <= tol:
            stable_since = stable_since if stable_since is not None else s.now()
            if s.now() - stable_since >= soak:
                break
        else:
            stable_since = None
    else:
        raise MeasurementError(f"temperature {temp} °C did not settle within {timeout:.0f} s")
    tr = np.array(trace)
    return {"board_temp_C": tr[-1, 2], "settle_time_min": tr[-1, 0] / 60}, \
        {"t_s": tr[:, 0], "chamber_C": tr[:, 1], "board_C": tr[:, 2]}, {}


@routine("temp_sweep", "any", "Temperature sweep (repeat another item)", ["Temperature dependence of any item"], ["CHAMBER", "DUTCTRL", "+ target routine instruments"],
         temps=P((-40.0, 25.0, 85.0), "°C", "temperature list", key=True), target=P(None, desc="routine to repeat", key=True),
         target_params=P(None, desc="target routine parameters (dict)"), soak=P(300.0, "s", lo=0, hi=3600))
def temp_sweep(ctx: Ctx, temps, target, target_params, soak):
    """At each temperature run set_temperature then the target routine; collect metrics per temperature. Returns to 25 °C at the end."""
    if not target or target in ("temp_sweep", "set_temperature"):
        raise MeasurementError("target must be a regular measurement routine")
    for t in temps:
        ctx.guard.temperature(float(t))
    table = []
    for t in temps:
        ctx.run("set_temperature", temp=float(t), soak=soak)
        r = ctx.run(target, **(target_params or {}))
        table.append({"temp_C": float(t), **{k: v for k, v in r.metrics.items() if isinstance(v, (int, float, np.floating)) and not isinstance(v, bool)}})
    ctx.run("set_temperature", temp=25.0, soak=0.0)
    keys = [k for k in table[0] if k != "temp_C"]
    data = {"temp_C": np.array([row["temp_C"] for row in table])}
    for k in keys:
        data[k] = np.array([row.get(k, np.nan) for row in table], dtype=float)
    m = {f"{k}_delta_over_temp": float(np.nanmax(data[k]) - np.nanmin(data[k])) for k in keys[:6]}
    tt = data["temp_C"]
    for k in keys:
        if k.startswith(("gain_ss", "gain_dB", "gain_min")) and len(tt) > 1:
            m["gain_tc_dB_per_C"] = float(np.polyfit(tt, data[k], 1)[0])
            break
    m["table"] = table
    return m, data, {"target": target}


@routine("spectrum", "any", "Spectrum capture", ["Spectrum trace", "Peak frequency/level"], ["SA", "SG", "SW"],
         center=P(None, key=True, auto=f_spec_mid, lo=2, hi=67e9, unit="Hz"), span=P(100e6, "Hz", lo=0, hi=67e9),
         rbw=P(100e3, "Hz", lo=1, hi=8e6), sg_freq=P(None, "Hz", "SG frequency (RF off if empty)"),
         pin=P(-30.0, "dBm", "DUT input power", lo=-120, hi=30), points=P(1001, lo=101, hi=100001))
def spectrum(ctx: Ctx, center, span, rbw, sg_freq, pin, points):
    """Capture the mounted DUT output on the SA (optionally with SG CW drive). Nominal bias is applied automatically."""
    s = ctx.st
    ctx.rf_off()
    if ctx.part is not None:
        ctx.route(D=1, C=1)
        pad = ctx.guard.choose_pad(ctx.part, pin, "SA") if sg_freq else 1
        ctx.route(E=pad)
        if ctx.part.supplies:
            _amp_bias(ctx) if ctx.part.active else ctx.bias_on()
    else:
        ctx.route(D=2)
    ctx.route(A=1, B=1)
    s.write("SA", f"CONF:SAN;:FREQ:CENT {center:.0f};:FREQ:SPAN {span:g};:BAND {rbw:g};:SWE:POIN {int(points)};:INP:ATT 10")
    if sg_freq:
        ctx.ensure_power_cal([sg_freq], ctx.route_state["E"])
        ctx.sg_drive(sg_freq, pin, "SA")
    s.write("SA", "INIT")
    s.opc("SA")
    y = s.query_values("SA", "TRAC? TRACE1")
    x = s.query_values("SA", "TRAC:X? TRACE1")
    ctx.rf_off()
    s.check("SA", ignore=("IF OVLD",))
    i = int(np.argmax(y))
    return {"peak_freq_GHz": x[i] / GHz, "peak_dBm_SAplane": y[i], "noise_floor_dBm": float(np.median(y))}, {"f": x, "dBm": y}, {}


from . import routines_ctrl  # noqa: E402,F401  (filters, phase shifters, switches, attenuators, dividers)
