"""Part comparison, requirement-based recommendation and lot (yield) tests."""
from __future__ import annotations

import numpy as np

from ..parts import Part, get_part, parts_by_category
from .context import MeasurementError, Ctx

# comparison metrics per family: (spec key, label, higher is better?)
COMPARE_KEYS = {
    "pa": [("gain_db", "Gain dB", True), ("op1db_dbm", "OP1dB dBm", True), ("psat_dbm", "Psat dBm", True),
           ("oip3_dbm", "OIP3 dBm", True), ("pae_pct", "PAE %", True), ("idq_ma", "Idq mA", False)],
    "lna": [("nf_db", "NF dB", False), ("gain_db", "Gain dB", True), ("oip3_dbm", "OIP3 dBm", True), ("op1db_dbm", "OP1dB dBm", True),
            ("idq_ma", "Idq mA", False)],
    "filter": [("il_db", "IL dB", False), ("rej_db", "Rejection dB", True), ("rl_db", "RL dB", True)],
    "phase_shifter": [("rms_phase_err_deg", "RMS phase error °", False), ("il_db", "IL dB", False), ("iip3_dbm", "IIP3 dBm", True),
                      ("phase_range_deg", "Phase range °", True)],
    "switch": [("il_db", "IL dB", False), ("iso_db", "Isolation dB", True), ("ton_ns", "tON ns", False), ("p01db_dbm", "P0.1dB dBm", True)],
    "attenuator": [("il_db", "IL dB", False), ("range_db", "Range dB", True), ("step_err_db", "Step error dB", False),
                   ("iip3_dbm", "IIP3 dBm", True)],
    "divider": [("il_db", "Excess loss dB", False), ("iso_db", "Isolation dB", True), ("amp_unbal_db", "Amplitude unbalance dB", False),
                ("phase_unbal_deg", "Phase unbalance °", False)],
}
VERIFY_ROUTINE = {"pa": "amp_power_sweep", "lna": "amp_nf", "filter": "filter_sparams", "phase_shifter": None,
                  "switch": "sw_sparams", "attenuator": None, "divider": "div_sparams"}


def _val(part: Part, key, f=None):
    s = part.specs.get(key)
    if not s:
        return None, ""
    for w in ("typ", "min", "max"):
        if w in s:
            v = s[w]
            if isinstance(v, list):
                v = part.spec_value(key, w, f) if f else (min(x[2] for x in v) if key.startswith("il") else max(x[2] for x in v))
            return float(v), w
    return None, ""


def compare_parts(pns: list[str] | None = None, category: str | None = None, sort_by: str | None = None) -> dict:
    """Datasheet comparison table + ranking per metric. Without pns, the whole family."""
    parts = [get_part(p) for p in pns] if pns else parts_by_category(category)
    if not parts:
        raise ValueError("no parts to compare")
    cats = {p.category for p in parts}
    if len(cats) > 1:
        raise ValueError(f"only parts of the same family can be compared: {sorted(cats)}")
    cat = cats.pop()
    keys = COMPARE_KEYS[cat]
    rows = []
    for p in parts:
        row = {"pn": p.pn, "mfr": p.mfr, "band": p.band_str(), "status": p.status}
        for k, lab, _ in keys:
            v, w = _val(p, k)
            row[lab] = None if v is None else (f"{v:g}" + ("" if w == "typ" else f" ({w})"))
            row["_" + k] = v
        if p.supplies:
            row["Supply"] = ", ".join(f"{k} {s['nom']:g} V" for k, s in p.supplies.items())
        rows.append(row)
    ranks = {}
    for k, lab, hib in keys:
        have = [r for r in rows if r["_" + k] is not None]
        have.sort(key=lambda r: r["_" + k], reverse=hib)
        ranks[lab] = [r["pn"] for r in have]
    if sort_by:
        k = next((x for x in keys if sort_by in (x[0], x[1])), None)
        if k:
            rows.sort(key=lambda r: (r["_" + k[0]] is None, -(r["_" + k[0]] or 0) if k[2] else (r["_" + k[0]] or 0)))
    for r in rows:
        for k in list(r):
            if k.startswith("_"):
                r.pop(k)
    return {"category": cat, "table": rows, "ranking": ranks,
            "note": "Datasheet typ values (min/max in brackets). Test conditions (frequency, bias) differ between parts; check them before comparing absolutely."}


def recommend_parts(category: str, f_lo: float, f_hi: float, req: dict | None = None, verify: bool = False,
                    ctx: Ctx | None = None, top: int = 3) -> dict:
    """Requirements -> datasheet screen (band coverage + specs) -> margin ranking -> (optional) verification by measurement.
    req example: {"gain_db": (">=", 20), "nf_db": ("<=", 1.5), "op1db_dbm": (">=", 15)}"""
    req = req or {}
    cands, rejected = [], []
    for p in parts_by_category(category):
        why = []
        if not (p.band[0] <= f_lo and p.band[1] >= f_hi):
            why.append(f"band {p.band_str()} does not cover the required {f_lo/1e9:g}–{f_hi/1e9:g} GHz")
        margin = 0.0
        notes = []
        for k, (op, lim) in req.items():
            v, w = _val(p, k, (f_lo + f_hi) / 2)
            if v is None:
                why.append(f"{k} not in datasheet")
                continue
            m = (v - lim) if op == ">=" else (lim - v)
            if m < 0:
                why.append(f"{k} {v:g}({w}) {'<' if op == '>=' else '>'} required {lim:g}")
            margin += m / max(abs(lim), 1e-9) * 100
            notes.append(f"{k} {v:g}({w}) margin {m:+.2f}")
        (rejected if why else cands).append({"pn": p.pn, "mfr": p.mfr, "band": p.band_str(), "margin_pct_sum": round(margin, 1),
                                             "detail": notes, **({"reject": why} if why else {})})
    cands.sort(key=lambda c: -c["margin_pct_sum"])
    out = {"category": category, "band_GHz": [f_lo / 1e9, f_hi / 1e9], "requirements": req, "candidates": cands[:top],
           "rejected": rejected, "note": "Screening uses datasheet typ values. Typ is not guaranteed, so verification by measurement is recommended."}
    if verify and ctx is not None and cands:
        out["verification"] = [_verify(ctx, c["pn"], category, f_lo, f_hi, req) for c in cands[:top]]
    return out


def _verify(ctx: Ctx, pn, category, f_lo, f_hi, req):
    ctx.mount(pn, "EVAL-01")
    meas = {}
    try:
        if category in ("pa", "lna"):
            fm = (f_lo + f_hi) / 2
            r = ctx.run("amp_sparams", start=max(10e6, f_lo * 0.9), stop=min(43.5e9, f_hi * 1.1))
            meas["gain_db"] = r.metrics["gain_min_dB"]
            if "nf_db" in req:
                r = ctx.run("amp_nf", start=f_lo, stop=f_hi, points=3)
                meas["nf_db"] = r.metrics["NF_max_dB"]
            if "op1db_dbm" in req or "psat_dbm" in req:
                r = ctx.run("amp_power_sweep", freq=fm)
                meas["op1db_dbm"] = r.metrics["OP1dB_dBm"]
                meas["psat_dbm"] = r.metrics["Pout_max_dBm"]
            if "oip3_dbm" in req:
                meas["oip3_dbm"] = ctx.run("amp_imd3", freq=fm).metrics["OIP3_dBm"]
        elif category == "filter":
            r = ctx.run("filter_sparams")
            meas["il_db"] = r.metrics["IL_worst_passband_dB"]
        elif category == "switch":
            r = ctx.run("sw_sparams", start=f_lo, stop=f_hi, points=41)
            meas["il_db"], meas["iso_db"] = r.metrics["IL_worst_dB"], r.metrics["ISO_worst_dB"]
        elif category == "divider":
            r = ctx.run("div_sparams", start=f_lo, stop=f_hi, points=41)
            meas["il_db"], meas["iso_db"] = r.metrics["IL_above_split_worst_dB"], r.metrics["isolation_worst_dB"]
        elif category == "phase_shifter":
            r = ctx.run("ps_states", start=f_lo, stop=f_hi, points=3) if get_part(pn).control.get("type") == "digital" else ctx.run("ps_analog")
            meas["rms_phase_err_deg"] = r.metrics.get("RMS_phase_err_deg_max")
        elif category == "attenuator":
            p = get_part(pn)
            if p.model.get("ctrl") == "digital":
                r = ctx.run("att_states", start=f_lo, stop=f_hi, points=3)
                meas["step_err_db"] = r.metrics["step_err_max_dB"]
            r = ctx.run("sparams", start=f_lo, stop=f_hi, points=41)
            meas["il_db"] = -r.metrics["S21_min_dB"]
    except Exception as e:
        return {"pn": pn, "error": f"{type(e).__name__}: {e}"}
    finally:
        try:
            ctx.all_supplies_off()
        except Exception:
            pass
    ok = {}
    for k, (op, lim) in req.items():
        if k in meas and meas[k] is not None:
            ok[k] = bool(meas[k] >= lim if op == ">=" else meas[k] <= lim)
    return {"pn": pn, "measured": {k: round(float(v), 3) for k, v in meas.items() if v is not None}, "meets": ok,
            "all_ok": all(ok.values()) if ok else None}


def lot_test(ctx: Ctx, pn: str, n: int, routine: str, metrics: list[str], limits: dict | None = None,
             params: dict | None = None, prefix: str = "LOT") -> dict:
    """Measure n units of the same P/N (serials LOT-001..) under the same conditions -> distribution, yield, Cpk, failure Pareto.
    limits = {metric: [lo, hi]} (None allowed). Without limits, distribution only."""
    limits = limits or {}
    rows, fails = [], {}
    for k in range(1, n + 1):
        sn = f"{prefix}-{k:03d}"
        ctx.mount(pn, sn)
        try:
            r = ctx.run(routine, **(params or {}))
        except Exception as e:
            fails.setdefault(f"measurement error ({type(e).__name__})", []).append(sn)
            continue
        if not rows:  # check metric names on the first unit so the LLM can correct them at once
            avail = [m for m, v in r.metrics.items() if isinstance(v, (int, float, np.floating)) and not isinstance(v, bool)]
            unknown = [m for m in metrics if m not in r.metrics]
            if unknown or not metrics:
                ctx.all_supplies_off()
                raise MeasurementError(f"metrics not in {routine} results: {unknown or '(none given)'}. Available metrics: {avail}")
        row = {"serial": sn}
        bad = []
        for m in metrics:
            v = r.metrics.get(m)
            row[m] = None if v is None else float(v)
            lo, hi = (limits.get(m) or [None, None])
            if v is None:
                bad.append(f"{m} not measurable")
            elif lo is not None and v < lo:
                bad.append(f"{m} < {lo}")
            elif hi is not None and v > hi:
                bad.append(f"{m} > {hi}")
        row["pass"] = not bad
        for b in bad:
            fails.setdefault(b, []).append(sn)
        rows.append(row)
    ctx.all_supplies_off()
    stats = {}
    for m in metrics:
        x = np.array([r[m] for r in rows if r.get(m) is not None], float)
        if x.size == 0:
            continue
        mu, sd = float(x.mean()), float(x.std(ddof=1)) if x.size > 1 else 0.0
        lo, hi = (limits.get(m) or [None, None])
        cpk = None
        if sd > 0 and (lo is not None or hi is not None):
            c = [(hi - mu) / (3 * sd)] if hi is not None else []
            c += [(mu - lo) / (3 * sd)] if lo is not None else []
            cpk = float(min(c))
        stats[m] = {"n": int(x.size), "mean": mu, "std": sd, "min": float(x.min()), "max": float(x.max()), "Cpk": cpk,
                    "limits": [lo, hi], "values": x.tolist()}
    n_ok = sum(r["pass"] for r in rows)
    pareto = sorted(((k, len(v)) for k, v in fails.items()), key=lambda t: -t[1])
    has_lim = any(v is not None for m in metrics for v in (limits.get(m) or []))
    return {"pn": pn, "routine": routine, "n": n, "measured": len(rows),
            "yield_pct": (100 * n_ok / max(len(rows), 1)) if has_lim else None,
            "limits_source": limits.get("_source", "user") if has_lim else "none (no limits -> no yield, distribution only)",
            "stats": stats, "pareto": pareto, "rows": rows,
            "note": "Cpk = min((USL−μ)/3σ, (μ−LSL)/3σ). Metrics without limits get a distribution only."}


def lot_report_png(lot: dict) -> list[tuple[str, bytes]]:
    from ..report import _png, plt
    out = []
    ms = list(lot["stats"])
    if ms:
        fig, axs = plt.subplots(len(ms), 1, figsize=(6.5, 2.4 * len(ms)), squeeze=False)
        for ax, m in zip(axs[:, 0], ms):
            st = lot["stats"][m]
            ax.hist(st["values"], bins=max(5, min(20, st["n"] // 2)), color="C0", alpha=0.8)
            for v, c in zip(st["limits"], ("r", "r")):
                if v is not None:
                    ax.axvline(v, color=c, ls="--", lw=1)
            ax.set_title(f"{m}: μ={st['mean']:.3g}, σ={st['std']:.2g}" + (f", Cpk={st['Cpk']:.2f}" if st["Cpk"] is not None else ""), fontsize=8)
        out.append(("Distribution histogram", _png(fig)))
    if lot["pareto"]:
        fig, ax = plt.subplots(figsize=(6.5, 3))
        labels = [k for k, _ in lot["pareto"]]
        cnt = np.array([v for _, v in lot["pareto"]])
        ax.bar(range(len(cnt)), cnt, color="C3")
        ax.set_xticks(range(len(cnt)))
        ax.set_xticklabels(labels, rotation=20, fontsize=7, ha="right")
        ax2 = ax.twinx()
        ax2.plot(range(len(cnt)), np.cumsum(cnt) / cnt.sum() * 100, "ko-", ms=3)
        ax2.set_ylim(0, 105)
        ax2.set_ylabel("Cumulative %")
        ax.set_title("Failure Pareto")
        out.append(("Pareto", _png(fig)))
    return out
