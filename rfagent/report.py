"""Measurement results -> plots (PNG) + self-contained HTML report (mobile friendly) + JSON + SCPI log."""
from __future__ import annotations

import base64
import datetime as dt
import html
import io
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.3, "figure.dpi": 110})
for fam in ("NanumGothic", "Noto Sans CJK KR", "Malgun Gothic", "AppleGothic", "Noto Sans CJK", "Noto Serif CJK"):
    from matplotlib import font_manager
    if any(fam in f.name for f in font_manager.fontManager.ttflist):
        plt.rcParams["font.family"] = fam
        break
plt.rcParams["axes.unicode_minus"] = False


def _smith(ax):
    t = np.linspace(0, 2 * np.pi, 400)
    ax.plot(np.cos(t), np.sin(t), color="0.3", lw=1)
    for r in (0.2, 0.5, 1, 2, 5):
        c, rad = r / (1 + r), 1 / (1 + r)
        ax.plot(c + rad * np.cos(t), rad * np.sin(t), color="0.8", lw=0.6)
    for x in (0.2, 0.5, 1, 2, 5):
        for s in (1, -1):
            cx, cy, rad = 1, s / x, 1 / x
            pts = cx + rad * np.cos(t) + 1j * (cy + rad * np.sin(t))
            pts = pts[np.abs(pts) <= 1.0001]
            ax.plot(pts.real, pts.imag, color="0.85", lw=0.6, ls="none", marker=".", ms=0.5)
    ax.axhline(0, color="0.8", lw=0.6)
    ax.set_aspect("equal")
    ax.set_xlim(-1.05, 1.05)
    ax.set_ylim(-1.05, 1.05)
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _lines(ax, x, Y, labels=None, **kw):
    Y = np.atleast_2d(Y)
    for i, y in enumerate(Y):
        ax.plot(x, y, lw=1.1, label=(labels[i] if labels else None), **kw)


def plot_result(r) -> list[tuple[str, bytes]]:
    d = {k: np.asarray(v) for k, v in r.data.items() if not isinstance(v, (dict, str))}
    out = []
    key = next((k for k in ("Pout_dBm", "NF_dB") if k in d), None)
    if "gamma" in d and key:
        g = d["gamma"].astype(complex)
        two = "PAE_pct" in d
        fig, axs = plt.subplots(1, 2 if two else 1, figsize=(8 if two else 4.5, 4))
        axs = np.atleast_1d(axs)
        for ax, k in zip(axs, [key] + (["PAE_pct"] if two else [])):
            _smith(ax)
            sc = ax.scatter(g.real, g.imag, c=d[k], cmap="viridis_r" if k == "NF_dB" else "viridis", s=28, edgecolor="k", lw=0.3)
            best = np.argmin(d[k]) if k == "NF_dB" else np.argmax(d[k])
            ax.plot(g[best].real, g[best].imag, "r*", ms=12)
            fig.colorbar(sc, ax=ax, shrink=0.75, label=k)
            ax.set_title(f"{k} (★ optimum)")
        out.append(("Smith chart", _png(fig)))
        return out
    if "AM_AM_dB" in d:
        fig, ax = plt.subplots(figsize=(6.5, 3.8))
        ax.plot(d["Pin_dBm"], d["AM_AM_dB"], "o-", ms=3, label="AM-AM (dB)")
        ax.set_xlabel("Pin (dBm, DUT input plane)")
        ax.set_ylabel("ΔS21 (dB)")
        ax2 = ax.twinx()
        ax2.plot(d["Pin_dBm"], d["AM_PM_deg"], "s-", color="C1", ms=3, label="AM-PM (°)")
        ax2.set_ylabel("Δphase (°)")
        ax2.grid(False)
        ax.legend(loc="lower left")
        ax2.legend(loc="upper left")
        out.append(("AM-AM/AM-PM", _png(fig)))
        return out
    if "Pin_dBm" in d and "EVM_pct" in d:
        fig, ax = plt.subplots(figsize=(6.5, 3.8))
        ax.plot(d["Pout_dBm"], d["EVM_pct"], "o-", label="EVM (%)")
        spec = r.conditions.get("evm_spec")
        if spec:
            ax.axhline(spec, color="r", ls="--", lw=1, label=f"EVM limit {spec}%")
        ax.set_xlabel("Pout (dBm, DUT output plane)")
        ax.set_ylabel("EVM (%)")
        ax2 = ax.twinx()
        ax2.plot(d["Pout_dBm"], d["ACLR_dBc"], "s--", color="C1", label="ACLR (dBc)")
        ax2.set_ylabel("ACLR (dBc)")
        ax.legend(loc="upper left")
        ax2.legend(loc="lower right")
        ax.set_title("EVM & ACLR vs output power")
        out.append(("EVM/ACLR", _png(fig)))
        return out
    if "Pin_dBm" in d and "compression_dB" in d:
        fig, ax = plt.subplots(figsize=(6.5, 3.4))
        ax.plot(d["Pin_dBm"], d["compression_dB"], "o-", ms=3)
        ax.axhline(0.1, color="r", ls=":", lw=1)
        ax.axhline(1.0, color="r", ls="--", lw=1)
        ax.set_xlabel("Pin (dBm)")
        ax.set_ylabel("Compression (dB)")
        ax.set_title("Input power vs gain compression (0.1/1 dB lines)")
        out.append(("Linearity", _png(fig)))
        return out
    if "Pin_dBm" in d:
        fig, ax = plt.subplots(figsize=(6.5, 3.8))
        ax.plot(d["Pin_dBm"], d["Pout_dBm"], "o-", ms=3, label="Pout (dBm)")
        ax.plot(d["Pin_dBm"], d["gain_dB"], "s-", ms=3, label="Gain (dB)")
        ax.set_xlabel("Pin (dBm, DUT input plane)")
        if "PAE_pct" in d:
            ax2 = ax.twinx()
            ax2.plot(d["Pin_dBm"], d["PAE_pct"], "^-", color="C2", ms=3, label="PAE (%)")
            ax2.set_ylabel("PAE (%)")
            ax2.legend(loc="lower right")
            ax2.grid(False)
        op1 = r.metrics.get("OP1dB_dBm")
        if op1:
            ax.axhline(op1, color="r", ls=":", lw=1)
            ax.text(d["Pin_dBm"][0], op1 + 0.5, f"OP1dB {op1:.2f} dBm", color="r")
        ax.legend(loc="upper left")
        ax.set_title("Power sweep")
        out.append(("Power sweep", _png(fig)))
        return out
    if "Pin_total_dBm" in d:
        fig, ax = plt.subplots(figsize=(6.5, 3.8))
        ax.plot(d["Pin_total_dBm"], d["Pout_per_tone_dBm"], "o-", label="Tone output (dBm)")
        ax.plot(d["Pin_total_dBm"], d["IM3_dBm"], "s-", label="IM3 (dBm)")
        o = r.metrics.get("OIP3_dBm")
        if o:
            x = d["Pin_total_dBm"]
            g = r.metrics.get("gain_dB", 0)
            ax.plot(x, x - 3 + g, "C0:", lw=0.8)
            ax.plot(x, 3 * (x - 3 + g) - 2 * o, "C1:", lw=0.8)
            ax.set_title(f"Two-tone IMD (OIP3 {o:.1f} dBm)")
        ax.set_xlabel("Two-tone total input (dBm)")
        ax.legend()
        out.append(("IMD3", _png(fig)))
        return out
    if "Vgg_V" in d:
        fig, ax = plt.subplots(figsize=(6, 3.2))
        ax.plot(d["Vgg_V"], d["Idq_mA"], "o-", ms=3)
        ax.axhline(r.metrics.get("target_mA", 0), color="r", ls="--", lw=1)
        ax.set_xlabel("Vgg (V)")
        ax.set_ylabel("Idq (mA)")
        ax.set_title("Gate-bias tuning")
        out.append(("Idq vs Vgg", _png(fig)))
        return out
    if "state" in d and ("rel_phase_deg" in d or "atten_dB" in d):
        # attenuators also report rel_phase_deg (phase vs state), so check for atten_dB first
        is_att = "atten_dB" in d
        k = d["atten_dB"].shape[1] // 2 if is_att else d["rel_phase_deg"].shape[1] // 2
        fig, axs = plt.subplots(2, 1, figsize=(6.5, 5), sharex=True)
        if not is_att:
            lsb = 360 / d["state"].size
            axs[0].plot(d["state"], d["rel_phase_deg"][:, k], ".-", label="Measured relative phase")
            axs[0].plot(d["state"], d["state"] * lsb, "k--", lw=0.8, label="Ideal")
            axs[0].set_ylabel("Phase (°)")
            axs[1].bar(d["state"], d["phase_err_deg"][:, k])
            axs[1].set_ylabel("Phase error (°)")
        else:
            lsb = r.metrics.get("range_dB", 31.5) / (d["state"].size - 1)
            axs[0].plot(d["state"], d["atten_dB"][:, k], ".-", label="Attenuation")
            axs[0].plot(d["state"], d["state"] * lsb, "k--", lw=0.8, label="Ideal")
            axs[0].set_ylabel("Attenuation (dB)")
            axs[1].bar(d["state"], d["state_err_dB"][:, k])
            axs[1].set_ylabel("State error (dB)")
        axs[0].legend()
        axs[1].set_xlabel(f"State word (centre frequency {d['f'][k] / 1e9:.3g} GHz)")
        out.append(("Per-state response", _png(fig)))
        if "rms_phase_err_deg" in d and d["f"].size > 1:
            fig, ax = plt.subplots(figsize=(6.5, 3.0))
            ax.plot(d["f"] / 1e9, d["rms_phase_err_deg"], "o-", ms=3, label="RMS phase error (°)")
            ax.plot(d["f"] / 1e9, d["rms_amp_err_dB"] * 10, "s--", ms=3, label="RMS amplitude error ×10 (dB)")
            ax.set_xlabel("Frequency (GHz)")
            ax.legend()
            out.append(("RMS error vs frequency", _png(fig)))
        return out
    if "V" in d:
        fig, ax = plt.subplots(figsize=(6.5, 3.4))
        yk = "phase_deg" if "phase_deg" in d and "atten_dB" not in d else "atten_dB"
        ax.plot(d["V"], d[yk], "o-", ms=3)
        ax.set_xlabel("Control voltage (V)")
        ax.set_ylabel("Phase (°)" if yk == "phase_deg" else "Attenuation (dB)")
        ax.set_title("Control-voltage response")
        out.append(("Control curve", _png(fig)))
        return out
    if "t_on_s" in d:
        fig, axs = plt.subplots(1, 2, figsize=(8, 3.2))
        for ax, (t, y, ttl) in zip(axs, ((d["t_on_s"], d["P_on_dBm"], "Turn-on"), (d["t_off_s"], d["P_off_dBm"], "Turn-off"))):
            ax.plot(t * 1e9, y, lw=1)
            ax.axvline(0, color="r", ls=":", lw=1)
            ax.set_xlabel("Time (ns, 0 = control 50 %)")
            ax.set_title(ttl)
        axs[0].set_ylabel("dBm (SA zero-span)")
        out.append(("Switching transient", _png(fig)))
        return out
    if "temp_C" in d:
        keys = [k for k in d if k != "temp_C" and d[k].shape == d["temp_C"].shape][:4]
        fig, axs = plt.subplots(len(keys), 1, figsize=(6.5, 1.9 * len(keys)), sharex=True, squeeze=False)
        for ax, k in zip(axs[:, 0], keys):
            ax.plot(d["temp_C"], d[k], "o-")
            ax.set_ylabel(k, fontsize=7)
        axs[-1, 0].set_xlabel("Temperature (°C)")
        out.append(("Temperature dependence", _png(fig)))
        return out
    if "t_s" in d:
        fig, ax = plt.subplots(figsize=(6.5, 3.2))
        ax.plot(d["t_s"] / 60, d["chamber_C"], label="Chamber")
        ax.plot(d["t_s"] / 60, d["board_C"], label="Board")
        ax.set_xlabel("Time (min, virtual)")
        ax.set_ylabel("°C")
        ax.legend()
        out.append(("Temperature settling", _png(fig)))
        return out
    if "f" in d:
        groups = {}
        nf = d["f"].shape[-1]
        for k, v in d.items():
            if k == "f" or v.dtype.kind in "cOU" or v.shape[-1:] != (nf,) or v.ndim > 2:
                continue
            unit = k if v.ndim == 2 else ("dB" if k.endswith("_dB") else k.split("_")[-1])
            groups.setdefault(unit, []).append(k)
        if not groups:
            return out
        fig, axs = plt.subplots(len(groups), 1, figsize=(6.5, 2.4 * len(groups)), sharex=True, squeeze=False)
        for ax, (u, ks) in zip(axs[:, 0], groups.items()):
            for k in ks:
                y = d[k]
                if y.ndim == 2:
                    _lines(ax, d["f"] / 1e9, y, [f"{k}[{i + 1}]" for i in range(y.shape[0])] if y.shape[0] <= 8 else None)
                    if y.shape[0] > 8:
                        ax.set_title(f"{k} ({y.shape[0]} paths/pairs)", fontsize=8)
                else:
                    ax.plot(d["f"] / 1e9, y, lw=1.2, label=k)
            ax.legend(fontsize=6, ncol=2)
            ax.set_ylabel(u)
        axs[-1, 0].set_xlabel("Frequency (GHz)")
        out.append(("Frequency response", _png(fig)))
    return out


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, (list, tuple)) and v and isinstance(v[0], (int, float)):
        return ", ".join(_fmt(x) for x in v)
    return html.escape(str(v))


CSS = """body{font-family:-apple-system,'Apple SD Gothic Neo','Noto Sans KR',sans-serif;margin:0;padding:16px;max-width:920px;margin:auto;color:#1d1d1f;line-height:1.5}
h1{font-size:1.4em}h2{font-size:1.15em;border-top:1px solid #ddd;padding-top:14px}table{border-collapse:collapse;width:100%;font-size:.86em;margin:6px 0}
td,th{border:1px solid #e0e0e0;padding:4px 6px;text-align:left;vertical-align:top}th{background:#f5f5f7}img{max-width:100%;height:auto}
.note{background:#fff8e1;border-left:4px solid #f5a623;padding:8px 10px;font-size:.9em}.warn{color:#b26a00;font-size:.86em}
.PASS{color:#1a7f37;font-weight:600}.FAIL{color:#cf222e;font-weight:600}.ref{color:#6e7781}
details pre{font-size:.72em;overflow-x:auto;background:#f7f7f7;padding:8px}"""

VCLASS = {"PASS": "PASS", "FAIL": "FAIL", "REF": "ref"}


def _verdict_rows(results):
    rows = []
    for r in results:
        for v in r.verdicts:
            m = v.get("measured")
            rows.append(f"<tr><td>{html.escape(r.routine)}</td><td>{html.escape(v['key'])}</td><td>{html.escape(v['spec'])}</td>"
                        f"<td>{_fmt(m) if m is not None else '-'} {html.escape(v.get('unit', ''))}</td>"
                        f"<td class='{VCLASS.get(v['verdict'], '')}'>{v['verdict']}</td>"
                        f"<td>{html.escape(v.get('detail', ''))}{('<br><span class=ref>' + html.escape(v['reason']) + '</span>') if v.get('reason') else ''}</td></tr>")
    return rows


def make_report(results, station, out_dir="reports", title="RF Test Agent Report", part=None, plan=None, confirmation=None,
                failures=None) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    d = Path(out_dir) / stamp
    d.mkdir(parents=True, exist_ok=True)
    rows, sections, js = [], [], []
    for i, r in enumerate(results):
        sm = r.summary()
        js.append(sm)
        key = ", ".join(f"{k} {_fmt(v)}" for k, v in list(sm["metrics"].items())[:3] if k != "table")
        nv = {x: sum(1 for v in r.verdicts if v["verdict"] == x) for x in ("PASS", "FAIL", "REF")}
        vs = " ".join(f"<span class='{VCLASS[k]}'>{k} {n}</span>" for k, n in nv.items() if n)
        rows.append(f"<tr><td>{i}</td><td>{html.escape(r.pn)} #{html.escape(r.serial)}</td><td>{html.escape(r.title)}</td><td>{key}</td><td>{vs}</td></tr>")
        imgs = ""
        try:
            plots = plot_result(r)
        except Exception as e:  # a plot failure must not block the report
            plots = []
            imgs = f"<div class='warn'>plot failed: {html.escape(str(e))}</div>"
        for j, (cap, png) in enumerate(plots):
            (d / f"r{i}_{j}.png").write_bytes(png)
            imgs += f'<figure><img src="data:image/png;base64,{base64.b64encode(png).decode()}" alt="{html.escape(cap)}"><figcaption>{html.escape(cap)}</figcaption></figure>'
        met = "".join(f"<tr><th>{html.escape(k)}</th><td>{_fmt(v)}</td></tr>" for k, v in sm["metrics"].items() if k != "table")
        src = getattr(r, "sources", {}) or {}
        lab = {"user": "user", "auto": "proposed (part-based)", "default": "default"}
        cond = "".join(f"<tr><th>{html.escape(k)}</th><td>{_fmt(v)}</td><td class='ref'>{lab.get(src.get(k), '')}</td></tr>"
                       for k, v in sm["conditions"].items() if v is not None)
        warn = "".join(f"<div class='warn'>⚠ {html.escape(w)}</div>" for w in sm["warnings"])
        vt = "".join(_verdict_rows([r]))
        vt = f"<table><tr><th>Routine</th><th>Spec</th><th>Datasheet</th><th>Measured</th><th>Verdict</th><th>Note</th></tr>{vt}</table>" if vt else ""
        a, b = r.log_span
        logtxt = "\n".join(f"[{e.t:9.2f}s] {e.inst:8s} {e.direction} {e.msg}" for e in station.log[a:b][:400])
        sections.append(f"<h2>#{i} {html.escape(r.title)} <small>({html.escape(r.routine)})</small></h2>"
                        f"<table>{met}</table>{vt}{warn}{imgs}<details><summary>Test conditions (with source of each value)</summary><table>{cond}</table></details>"
                        f"<details><summary>SCPI log ({b - a} lines, up to 400 shown)</summary><pre>{html.escape(logtxt)}</pre></details>")
    backend = station.cfg.get("backend")
    note = ("Virtual bench (digital twin) results. Instruments and DUT are physical models, not validated on real instruments. "
            "Part behaviour = datasheet-based model + unit spread (seeded by serial number); values not found in the datasheet are marked 'assumed'."
            if backend == "sim" else "Measured on real instruments.")
    head = f"<h1>{html.escape(title)}</h1><p>Generated {dt.datetime.now():%Y-%m-%d %H:%M} · {len(results)} results · backend={backend}</p><div class='note'>{note}</div>"
    if part is not None:
        head += (f"<h2>Part</h2><table><tr><th>P/N</th><td>{html.escape(part.pn)} ({html.escape(part.mfr)})</td></tr>"
                 f"<tr><th>Description</th><td>{html.escape(part.title)}</td></tr><tr><th>Band</th><td>{part.band_str()}</td></tr>"
                 f"<tr><th>Spec source</th><td>{html.escape(part.ds_rev)} (anonymized virtual part)</td></tr>"
                 f"<tr><th>Assumed</th><td>{html.escape(', '.join(part.assumed) or 'none')}</td></tr></table>")
    if plan is not None:
        steps = "".join(f"<tr><td>{k + 1}</td><td>{html.escape(s['routine'])}</td><td>{html.escape(s['title'])}</td>"
                        f"<td>{html.escape('; '.join(f'{p['name']}={p['display']}' + (' (proposed)' if p['source'] != 'user' else '') for p in s['params'] if p['key']))}</td>"
                        f"<td>{html.escape(s.get('equipment', ''))}</td></tr>" for k, s in enumerate(plan["steps"]))
        conf = html.escape(json.dumps(confirmation, ensure_ascii=False)) if confirmation else "-"
        head += (f"<h2>Plan sheet (confirmation record)</h2><p>Plan ID {html.escape(plan['plan_id'])} · confirmed: {conf}</p>"
                 f"<table><tr><th>#</th><th>Routine</th><th>Item</th><th>Key conditions</th><th>Bench setup (auto)</th></tr>{steps}</table>")
    if failures:
        head += "<h2>Failed or stopped items</h2><table>" + "".join(f"<tr><td>{html.escape(a)}</td><td>{html.escape(b)}</td></tr>" for a, b in failures) + "</table>"
    allv = _verdict_rows(results)
    if allv:
        cnt = {x: sum(1 for r in results for v in r.verdicts if v["verdict"] == x) for x in ("PASS", "FAIL", "REF")}
        head += (f"<h2>Datasheet summary</h2><p><span class='PASS'>PASS {cnt['PASS']}</span> · <span class='FAIL'>FAIL {cnt['FAIL']}</span> · "
                 f"<span class='ref'>REF {cnt['REF']}</span> — PASS/FAIL only when the test conditions match the datasheet and the spec has a guaranteed min/max</p>"
                 f"<table><tr><th>Routine</th><th>Spec</th><th>Datasheet</th><th>Measured</th><th>Verdict</th><th>Note</th></tr>{''.join(allv)}</table>")
    body = head + f"<h2>Results</h2><table><tr><th>#</th><th>Part</th><th>Measurement</th><th>Key metrics</th><th>Verdicts</th></tr>{''.join(rows)}</table>" + "".join(sections)
    page = f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title><style>{CSS}</style></head><body>{body}</body></html>"
    (d / "report.html").write_text(page, encoding="utf-8")
    (d / "results.json").write_text(json.dumps({"plan": plan, "confirmation": confirmation, "results": js}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    station.save_log(d / "scpi_log.txt")
    return d / "report.html"
