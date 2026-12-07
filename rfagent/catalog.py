"""Measurement catalog: parts (7 families x 5), routines, instrument specs and guardrails in one place.

Single source: part profiles (parts/*.yaml) + routine registry (@routine) + instrument table.
catalog.yaml is exported from this module; the CLI, GUI and agent all use build_catalog().
"""
from __future__ import annotations

from pathlib import Path

import yaml

from .measure import routines as _r  # noqa: F401  (registers routines)
from .measure.context import ROUTINES
from .measure.plans import PLANS, _applicable
from .measure.safety import GAMMA_MAX, PADS, RECEIVER_MAX, TEMP_RANGE
from .parts import CATEGORIES, parts_by_category

INSTRUMENTS = {
    "VNA": dict(model="Keysight PNA N5227B class, 4-port", freq="10 MHz – 43.5 GHz", power="−90 … +13 dBm (+10 above 26.5 GHz)",
                other="2/4-port ECal, 2–100,001 pts, IFBW 1 Hz–15 MHz, receiver compression +10 dBm"),
    "SG": dict(model="Keysight VXG class", freq="1 MHz – 44 GHz", power="−120 … +18 dBm (20–40 GHz +15)",
               other="CW / 2-tone / OFDM (QPSK–256QAM, 20–800 MHz). High power via the input booster (0.5–40 GHz, +30 dB, Psat +37 dBm)"),
    "SA": dict(model="R&S FSW67 class", freq="2 Hz – 67 GHz", power="max +30 dBm (damage), mixer +10 dBm",
               other="spectrum, channel power, ACLR, harmonics, TOI, EVM, noise figure, zero-span (external trigger, switching time)"),
    "PSU": dict(model="Keysight N6705C class, 4 modules", freq="-", power="CH1 0–8 V/5 A, CH2 0–30 V/3 A, CH3 0–60 V/3 A, CH4 ±15 V/0.5 A",
                other="pin -> channel wiring from the part profile, gate-first sequence, OVP and CC/CV"),
    "NS": dict(model="346CK01 class (1–50 GHz) + 346B class (10 MHz–18 GHz)", freq="10 MHz – 50 GHz", power="ENR 13–21 dB / ≈15 dB",
               other="ENR table loaded automatically; low-band source selected below 1 GHz"),
    "PM": dict(model="Keysight N1914A + thermocouple sensor class", freq="50 MHz – 50 GHz", power="−35 … +20 dBm (damage +23)",
               other="CH1 = receive path, CH2 = DUT input 20 dB coupler"),
    "CHAMBER": dict(model="ESPEC SU class", freq="-", power="−70 … +180 °C (DUT operation −40 … +85 °C)", other="non-SCPI ASCII protocol"),
    "TUNER": dict(model="Focus automatic tuners, 2 sets (source/load)", freq="LOW 0.4–8 GHz / HIGH 6–50 GHz", power=f"|Γ| ≤ 0.9/0.85 (guardrail {GAMMA_MAX})",
                  other="characterized insertion loss, band chosen automatically"),
    "SW": dict(model="Keysight L4491A class switch matrix", freq="DC – 40 GHz", power="pads 20 dB/10 W, 40 dB/50 W",
               other="A source, B receiver, C DUT output port (1–8), D DUT/THRU, E pad, F/G VNA P3/P4 -> DUT port, T tuner set, H booster"),
    "DUTCTRL": dict(model="DUT board controller", freq="-", power="DAC1 0–15 V, DAC2 −5–0 V",
                    other="8-bit digital word, STEP trigger (zero-span sync), socket part swap, board temperature sensor"),
}


def _fmt_val(v, unit):
    if v is None:
        return "auto (part-based)"
    if isinstance(v, (int, float)) and not isinstance(v, bool) and unit == "Hz":
        return f"{v / 1e9:g} GHz" if abs(v) >= 1e9 else (f"{v / 1e6:g} MHz" if abs(v) >= 1e6 else f"{v / 1e3:g} kHz")
    if isinstance(v, (tuple, list)):
        return ", ".join(str(x) for x in v) + (f" {unit}" if unit else "")
    return f"{v}{(' ' + unit) if unit else ''}"


def build_catalog() -> dict:
    meas = {}
    for name, s in ROUTINES.items():
        params = {}
        for k, p in s.params.items():
            rng = None
            if p.lo is not None or p.hi is not None:
                rng = f"{_fmt_val(p.lo, p.unit)} … {_fmt_val(p.hi, p.unit)}"
            params[k] = {"default": _fmt_val(p.default, p.unit) if p.auto is None else "auto (part-based proposal)", "unit": p.unit,
                         "desc": p.desc, "range": rng, "choices": list(p.choices) if p.choices else None, "key": p.key}
        meas[name] = {"title": s.title, "categories": list(s.cats), "items": s.items, "instruments": s.instruments,
                      "risk": s.risk, "params": params, "doc": s.doc}
    cats = {}
    for c, label in CATEGORIES.items():
        parts = parts_by_category(c)
        rs = sorted({r for r in ROUTINES if any(_applicable(r, p) for p in parts) and "any" not in ROUTINES[r].cats})
        cats[c] = {"label": label, "parts": [p.to_dict(brief=True) for p in parts], "routines": rs,
                   "plans": [k for k, v in PLANS.items() if v["cat"] == c]}
    guard = {"receiver_max_dBm": RECEIVER_MAX, "pads": {f"E{k}": f"{v[0]:g} dB" + (f" / {v[1]:g} dBm" if v[1] else "") for k, v in PADS.items()},
             "temp_range_C": TEMP_RANGE, "tuner_gamma_max": GAMMA_MAX,
             "rules": ["DUT input <= absolute max − 3 dB", "receiver and pad rating protection (automatic pad choice)", "gate devices: gate -> drain order",
                       "no bias change while RF is on", "hot-switching rating −3 dB", "DAC control range"]}
    return {"instruments": INSTRUMENTS, "categories": cats, "measurements": meas, "guardrails": guard}


def render_text(cat: dict, category: str | None = None, detail: bool = False) -> str:
    lines = []
    for c, info in cat["categories"].items():
        if category and c != category:
            continue
        lines.append(f"■ {info['label']} [{c}] — {len(info['parts'])} parts")
        for p in info["parts"]:
            lines.append(f"  · {p['pn']} {p['band']} — {p['key_specs']}")
        lines.append("  Routines:")
        for r in info["routines"]:
            m = cat["measurements"][r]
            lines.append(f"   - {r}: {m['title']} — {', '.join(m['items'])}")
            if detail:
                for k, p in m["params"].items():
                    lines.append(f"       {k}{' *' if p['key'] else ''}: {p['default']}" + (f" [{p['range']}]" if p["range"] else "")
                                 + (f" {p['choices']}" if p["choices"] else "") + (f" — {p['desc']}" if p["desc"] else ""))
        if info["plans"]:
            lines.append(f"  Test plans: {', '.join(info['plans'])}")
    if not category:
        lines.append("■ Common: " + ", ".join(r for r, m in cat["measurements"].items() if "any" in m["categories"]))
        lines.append("■ Instruments")
        for n, s in cat["instruments"].items():
            lines.append(f"  · {n}: {s['model']} | {s['freq']} | {s['power']}")
    if detail:
        lines.append("(* = key condition: if you do not set it, it is shown as a proposed value on the plan sheet)")
    return "\n".join(lines)


def export_yaml(path="catalog.yaml"):
    Path(path).write_text(yaml.safe_dump(build_catalog(), allow_unicode=True, sort_keys=False, width=140), encoding="utf-8")
    return path
