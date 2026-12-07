"""Datasheet spec judgment.

Rule: PASS/FAIL only when the test conditions (frequency, supply, temperature) match the datasheet conditions and the spec
has a min/max limit. Typical-only specs, different conditions or assumed spec conditions give 'REF' (deviation only).
"""
from __future__ import annotations

import numpy as np

UNITS = {"db": "dB", "dbm": "dBm", "deg": "°", "ns": "ns", "ma": "mA", "pct": "%", "hz": "Hz"}


def _unit(key, spec):
    if spec.get("unit"):
        return spec["unit"]
    return UNITS.get(key.rsplit("_", 1)[-1], "")


def spec_str(key, spec):
    u = _unit(key, spec)
    parts = []
    for w in ("min", "typ", "max"):
        if w in spec:
            v = spec[w]
            if isinstance(v, list):
                v = "/".join(f"{x[2]:g}" for x in v) + " (per segment)"
            else:
                v = f"{v:g}"
            parts.append(f"{w} {v}")
    if "formula" in spec:
        a, b = spec["formula"]
        parts.append(f"±({a:g} dB + {b:g}%)")
    return " / ".join(parts) + (f" {u}" if u else "")


def judge(part, key, values, f=None, cond=None, limit_override=None) -> dict | None:
    """key: spec key. values: scalar or array (same length as f). cond: {'vdd':, 'temp':, ...} test conditions."""
    spec = part.specs.get(key)
    if spec is None:
        return None
    cond = cond or {}
    vals = np.atleast_1d(np.asarray(values, float))
    fa = None if f is None else np.atleast_1d(np.asarray(f, float))
    reasons = []
    # ---- frequency condition
    f_rng = spec.get("f") or part.cond.get("f") or part.band
    lo, hi = float(f_rng[0]), float(f_rng[1])
    if fa is not None:
        if fa.size == vals.size:
            sel = (fa >= lo * 0.999 - 1e6) & (fa <= hi * 1.001 + 1e6)
            if sel.any():
                vals_in, f_in = vals[sel], fa[sel]
            else:
                reasons.append(f"measurement frequency ({fa.min()/1e9:g}–{fa.max()/1e9:g} GHz) outside the spec condition ({lo/1e9:g}–{hi/1e9:g} GHz)")
                vals_in, f_in = vals, fa
        else:
            vals_in, f_in = vals, fa
            if not ((fa >= lo * 0.999 - 1e6) & (fa <= hi * 1.001 + 1e6)).any():
                reasons.append(f"measurement frequency outside the spec condition ({lo/1e9:g}–{hi/1e9:g} GHz)")
    else:
        vals_in, f_in = vals, None
    vals_in = vals_in[np.isfinite(vals_in)]
    if vals_in.size == 0:
        return {"key": key, "spec": spec_str(key, spec), "measured": None, "verdict": "REF", "reason": "no measured value"}
    # ---- bias and temperature conditions
    for ck, tol in (("vdd", 0.02), ("vee", 0.05), ("vr", 0.05)):
        if ck in part.cond and ck in cond and cond[ck] is not None:
            ref = part.cond[ck]
            if abs(cond[ck] - ref) > abs(ref) * tol + 1e-6:
                reasons.append(f"supply {cond[ck]:g} V ≠ spec condition {ref:g} V")
    t_ref = part.cond.get("temp", 25)
    if cond.get("temp") is not None and abs(cond["temp"] - t_ref) > 3:
        reasons.append(f"temperature {cond['temp']:.1f} °C ≠ spec condition {t_ref} °C")
    for ck in ("pin_dbm", "pout_dbm"):
        if ck in spec and ck in cond and abs(cond[ck] - spec[ck]) > 1.0:
            reasons.append(f"{ck} {cond[ck]:g} ≠ spec condition {spec[ck]:g}")
    if part.is_assumed(f"specs.{key}") or part.is_assumed(f"specs.{key}.f"):
        reasons.append("part of the spec condition is assumed (not confirmed in the datasheet)")
    # ---- verdict
    has_lim = ("min" in spec) or ("max" in spec) or ("formula" in spec) or limit_override is not None
    worst = None
    verdict = "REF"
    detail = ""
    if limit_override is not None:  # (values, limits) form: |value| <= limit
        lim = np.atleast_1d(limit_override)
        ok = np.abs(vals_in) <= lim[: vals_in.size] + 1e-9 if lim.size >= vals_in.size else np.abs(vals_in) <= lim[0]
        worst = float(vals_in[np.argmax(np.abs(vals_in) - (lim[: vals_in.size] if lim.size >= vals_in.size else lim[0]))])
        verdict = "PASS" if ok.all() else "FAIL"
        detail = f"{int((~ok).sum())}/{ok.size} states over the limit" if not ok.all() else "all states within limit"
    elif has_lim:
        fails = []
        if "min" in spec:
            mn = spec["min"] if not isinstance(spec["min"], list) else min(x[2] for x in spec["min"])
            w = float(vals_in.min())
            worst = w
            if w < mn:
                fails.append(f"lowest {w:.3g} < min {mn:g}")
        if "max" in spec:
            mx = spec["max"] if not isinstance(spec["max"], list) else max(x[2] for x in spec["max"])
            w = float(vals_in.max())
            worst = w if worst is None or "min" not in spec else worst
            if w > mx:
                fails.append(f"highest {w:.3g} > max {mx:g}")
        verdict = "FAIL" if fails else "PASS"
        detail = "; ".join(fails)
    else:
        typ = spec.get("typ")
        if isinstance(typ, list) and f_in is not None:
            ref = np.array([part.spec_value(key, "typ", x) for x in f_in])
            dev = vals_in - ref
            k = int(np.argmax(np.abs(dev)))
            worst = float(vals_in[k])
            detail = f"max deviation from typ {dev[k]:+.2f}"
        elif typ is not None:
            worst = float(np.median(vals_in))
            detail = f"{worst - typ:+.2f} vs typ {typ:g} (median)"
        reasons.insert(0, "no guaranteed min/max in the datasheet — typ comparison only")
    if reasons and verdict in ("PASS", "FAIL"):
        detail = f"no verdict: conditions differ (if they matched: {verdict}: {detail or 'within limit'})"
        verdict = "REF"
    return {"key": key, "spec": spec_str(key, spec), "measured": worst, "unit": _unit(key, spec), "verdict": verdict,
            "detail": detail, "reason": "; ".join(reasons), "note": spec.get("note", "")}
