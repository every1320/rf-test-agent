"""DUT factory: part profile + serial number → an instance with hidden true values.

Units of the same P/N differ by σ (sigma) when their serial numbers differ (the basis for lot tests and yield analysis).
Serial 'NOMINAL' is the nominal instance without spread.
"""
from __future__ import annotations

import numpy as np

from ...parts import Part, get_part, serial_seed
from .amplifier import Amplifier
from .base import DUT, Thru
from .control import Divider, PhaseShifter, StepAttenuator, Switch
from .passive import Filter, FixedAttenuator


def _amp_params(part: Part) -> dict:
    sp = part.spec_value
    m = dict(part.model)
    pa = part.category == "pa"
    lo, hi = part.band
    drain = part.supplies[part.drain_pin]
    p = dict(gain_tc=sp("gain_tc") or (-0.02 if pa else -0.012), gain_vdd_slope=0.3 if pa else 0.15, psat_tc=-0.01, nf_tc=0.007,
             delay_ps=60.0, rapp_p=2.0, nf_slope_per_ghz=0.02, s12_db=-45.0)
    p["f_lo3"] = m.pop("f_lo3", lo / 1.3)
    p["f_hi3"] = m.pop("f_hi3", hi * 1.3)
    p["gain_db"] = sp("gain_db")
    op1 = sp("op1db_dbm") or m.pop("op1db_dbm", None)
    psat = sp("psat_dbm") or m.pop("psat_dbm", None) or (op1 + (2.0 if pa else 3.0))
    p["psat_dbm"] = psat
    p["oip3_dbm"] = sp("oip3_dbm") or psat + 8
    p["op1db_target"] = op1
    p["nf50_db"] = sp("nf_db") or m.pop("nf_min_db", 6.0)
    m.pop("nf_min_db", None)
    p["rn_ohm"] = 8.0 if not pa else 20.0
    p["gamma_nopt"] = (0.25, 35.0) if not pa else (0.2, 30.0)
    p["s11_db"] = sp("s11_db") or m.pop("s11_db", -14.0 if pa else -10.0)
    p["s22_db"] = m.pop("s22_db", -12.0 if pa else -14.0)
    p["vdd_nom"] = drain["nom"]
    p["vdd_min"] = 0.6 * drain["nom"]
    p["vdd_abs_max"] = drain.get("max", drain["nom"] * 1.1)
    p["vk"] = 0.08 * drain["nom"]
    p["iq_ma"] = sp("idq_ma") or drain["i_nom"] * 1e3
    pae = sp("pae_pct")
    p["eta_sat"] = m.pop("eta_sat", (pae / 100 * 1.1) if pae else (0.35 if pa else 0.2))
    p["oih2_dbm"] = p["oip3_dbm"] + (12 if pa else 8)
    p["oih3_dbm"] = p["oip3_dbm"] + 6
    p["gamma_popt"] = (0.20, 55.0) if pa else (0.10, 0.0)
    p["ampm_deg"] = m.pop("ampm_deg", 4.0 if pa else 3.0)
    if part.gate_pin:
        g = part.supplies[part.gate_pin]
        p["vg_nom"], p["vp"] = g["nom"], g["vp"]
    p.update(m)
    return p


def _vary(part: Part, p: dict, rng, nominal: bool):
    sig = {} if nominal else part.sigma
    def n(s):
        return rng.normal(0, s)
    for k, s in sig.items():
        if s == 0:
            continue
        if k == "nf_min_db" and "nf50_db" in p:
            p["nf50_db"] += abs(n(s)) * 0.7 + n(s) * 0.3
        elif k == "psat_dbm" and "psat_dbm" in p:
            d = n(s)
            p["psat_dbm"] += d
            if p.get("op1db_target") is not None:
                p["op1db_target"] += d
        elif k == "fp_ppm":
            key = "fp" if "fp" in p else "f0"
            p[key] *= 1 + n(s) * 1e-6
        elif k == "qu_pct":
            p["_qu_scale"] = 1 + n(s) / 100
        elif k == "range_pct":
            p["range_deg"] *= 1 + n(s) / 100
        elif part.category == "switch" and k == "il_db":
            p["il_scale"] = 1 + n(s)
        elif part.category == "switch" and k == "iso_db":
            p["iso_offset_db"] = n(s)
        elif k in ("bit_err_deg", "bit_err_pct", "amp_unbal_db", "phase_unbal_deg"):
            p[k] = max(p[k] + n(s), 0.15 * p[k])
        elif k in p and isinstance(p[k], (int, float)):
            p[k] += n(s)


def make_dut(part: Part | str, serial: str = "SN0001") -> DUT:
    part = get_part(part) if isinstance(part, str) else part
    nominal = serial.upper() == "NOMINAL"
    rng = np.random.default_rng(serial_seed(part.pn, serial))
    c = part.category
    if c in ("pa", "lna"):
        p = _amp_params(part)
        cls = Amplifier
    else:
        p = dict(part.model)
        cls = {"filter": Filter, "phase_shifter": PhaseShifter, "switch": Switch, "divider": Divider,
               "attenuator": FixedAttenuator if p.get("ctrl") == "fixed" else StepAttenuator}[c]
    _vary(part, p, rng, nominal)
    d = cls(part, serial, p, rng=np.random.default_rng(serial_seed(part.pn, serial) + 1))
    if "_qu_scale" in d.p:
        d.p["qu"] *= d.p.pop("_qu_scale")
    return d


__all__ = ["DUT", "Thru", "make_dut", "Amplifier", "Filter", "FixedAttenuator", "PhaseShifter", "StepAttenuator",
           "Switch", "Divider"]
