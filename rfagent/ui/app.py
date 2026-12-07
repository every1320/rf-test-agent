"""Streamlit GUI:  python -m rfagent.cli gui   (or: streamlit run rfagent/ui/app.py)

Card flow: part family -> part list (maker, P/N, band, key specs) -> tick items + conditions (defaults = part band within
instrument range) -> plan sheet -> confirm & run -> integrated report.  Also: agent chat, compare/recommend, lot test, results.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from rfagent.agent.core import Agent, make_llm  # noqa: E402
from rfagent.agent.tools import ToolBox, sheet_view  # noqa: E402
from rfagent.measure import analysis, plans  # noqa: E402
from rfagent.measure.context import ROUTINES  # noqa: E402
from rfagent.parts import CATEGORIES, get_part, parts_by_category  # noqa: E402
from rfagent.report import plot_result  # noqa: E402
from rfagent.ui.en import CAT_EN, CAT_SHORT, ROUTINE_EN, sheet_md, tr  # noqa: E402

st.set_page_config(page_title="RF Test Agent", page_icon="📡", layout="wide")
ICON = {"pa": "📶", "lna": "🎧", "filter": "🧱", "phase_shifter": "🔄", "switch": "🔀", "attenuator": "🎚️", "divider": "🔱"}
INST_F = {"VNA": (10e6, 43.5e9), "SG": (10e6, 44e9)}


def init(llm_kind, model, key):
    st.session_state.tb = ToolBox(report_dir="reports")
    st.session_state.agent = Agent(make_llm(llm_kind, model or None, key or None), st.session_state.tb)
    st.session_state.chat = []
    st.session_state.cat = None
    st.session_state.pn = None
    st.session_state.plan_id = None
    st.session_state.last_run = None


def _pick_cat(c):
    st.session_state.cat, st.session_state.pn, st.session_state.plan_id = c, None, None


def _pick_pn(pn):
    st.session_state.pn, st.session_state.plan_id = pn, None


# ------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("📡 RF Test Agent")
    st.caption("Virtual bench (digital twin) · 35 datasheet-based virtual parts · LLM agent")
    llm_kind = st.radio("LLM", ["mock", "gemini"],
                        format_func=lambda x: {"mock": "Mock LLM (offline, rule-based)", "gemini": "Gemini (free API key)"}[x])
    model, key = "", ""
    env_key = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    if llm_kind == "gemini":
        key = st.text_input("Your Gemini API key", type="password",
                            help="Free key: aistudio.google.com/apikey. Used only in this browser session; never saved."
                                 + (" Leave empty to use the key set on this machine." if env_key else ""))
        model = st.text_input("Model", value="gemini-3.5-flash-lite")
        if not key and not env_key:
            st.info("Enter your own free Gemini API key to chat with Gemini. Without a key the offline mock LLM is used.")
    if "tb" not in st.session_state or st.button("Reset session / apply LLM", width="stretch"):
        if llm_kind == "gemini" and not key and not env_key:
            init("mock", "", "")
        else:
            try:
                init(llm_kind, model, key)
            except Exception as e:
                st.error(f"LLM init failed: {str(e)[:300]}")
                init("mock", "", "")
    st.caption(f"Active LLM: {type(st.session_state.agent.llm).__name__.replace('LLM', '')}"
               + (f" ({st.session_state.agent.llm.model})" if hasattr(st.session_state.agent.llm, "model") else ""))
    tb: ToolBox = st.session_state.tb
    s = tb.t_bench_status()
    st.metric("Virtual time elapsed", f"{s['virtual_time_min']} min")
    st.write("Mounted part:", s["mounted"] or "none")
    st.write("Bias:", s["bias"] or "off")
    st.write(f"Board temperature {s.get('board_temp_C', '-')} °C")
    if s.get("dut_damaged") or s.get("instrument_damage") or s.get("pad_damaged"):
        st.error(f"Damage: {s.get('dut_damaged')} {s.get('instrument_damage')} {s.get('pad_damaged')}")
    st.caption("Confirm-first: requests with missing conditions run only after you confirm a plan sheet. Guardrail limits are never exceeded.")

t_card, t_chat, t_cmp, t_lot, t_rep = st.tabs(["🧭 Select & measure", "🤖 Agent chat", "⚖️ Compare / recommend", "📊 Lot test", "📄 Results & reports"])

# ------------------------------------------------------------ 1) card flow
with t_card:
    st.subheader("① Part family")
    cols = st.columns(len(CATEGORIES))
    for col, c in zip(cols, CATEGORIES):
        label = CAT_SHORT[c]
        ps = parts_by_category(c)
        lo = min(p.band[0] for p in ps) / 1e9
        hi = max(p.band[1] for p in ps) / 1e9
        with col:
            # on_click updates state before the rerun, so the highlight follows the click immediately
            st.button(f"{ICON[c]} {label}", key=f"cat_{c}", width="stretch", on_click=_pick_cat, args=(c,),
                      type="primary" if st.session_state.cat == c else "secondary", help=CAT_EN[c])
            st.caption(f"{len(ps)} parts · {lo:g}–{hi:g} GHz")
    cat = st.session_state.cat
    if cat:
        st.subheader(f"② {CAT_EN[cat]} parts")
        rows = [{"Part": p.pn, "Description": p.title, "Band": p.band_str(), "Key specs": tr(p.key_specs()), "Status": p.status} for p in parts_by_category(cat)]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        pcols = st.columns(5)
        for col, p in zip(pcols, parts_by_category(cat)):
            with col:
                st.button(p.pn, key=f"pn_{p.pn}", width="stretch", on_click=_pick_pn, args=(p.pn,),
                          type="primary" if st.session_state.pn == p.pn else "secondary")
    pn = st.session_state.pn
    if pn:
        part = get_part(pn)
        with st.expander(f"📄 {part.pn} specs (datasheet-based)", expanded=False):
            st.caption("Anonymized virtual part: parameters are based on public datasheet values.")
            st.json({"supplies": part.supplies, "control": part.control, "abs_max": part.abs_max, "spec_conditions": part.cond,
                     "specs": part.specs, "assumed": part.assumed})
        st.subheader("③ Items & conditions")
        serial = st.text_input("Serial number (unit)", value="SN0001", help="Units of the same P/N differ slightly")
        tpl = plans.PLANS[plans.default_plan(part)]
        cand = [r for r in tpl["steps"] + sum(tpl["options"].values(), []) if r in ROUTINES and plans._applicable(r, part)]
        cand = list(dict.fromkeys(cand))
        chosen, user = [], {}
        lo_b, hi_b = part.band
        for r in cand:
            spec = ROUTINES[r]
            if r == "temp_sweep":
                continue
            on = st.checkbox(f"{ROUTINE_EN.get(r, r)} — {', '.join(spec.items)}", value=False, key=f"chk_{pn}_{r}")
            if not on:
                continue
            chosen.append(r)
            save = tb.ctx.part
            tb.ctx.part = part
            args, _ = tb.ctx.resolve(r, {})
            tb.ctx.part = save
            keys = [k for k, p in spec.params.items() if p.key and args.get(k) is not None]
            if keys:
                cc = st.columns(min(len(keys), 4))
                vals = {}
                for i, k in enumerate(keys):
                    p = spec.params[k]
                    v = args[k]
                    with cc[i % len(cc)]:
                        if p.unit == "Hz" and isinstance(v, (int, float)):
                            imin, imax = INST_F["VNA" if "sparams" in r or r.startswith(("ps_", "att_", "div_", "sw_sp", "filter")) else "SG"]
                            x = st.number_input(f"{k} (GHz)", value=float(v) / 1e9, min_value=float(max(imin, 1e6)) / 1e9,
                                                max_value=float(imax) / 1e9, format="%.4f", key=f"{pn}_{r}_{k}",
                                                help=f"Part band {part.band_str()} (within instrument range)")
                            vals[k] = x * 1e9
                        elif isinstance(v, (int, float)) and not isinstance(v, bool):
                            vals[k] = st.number_input(f"{k} ({p.unit})", value=float(v), min_value=float(p.lo) if p.lo is not None else None,
                                                      max_value=float(p.hi) if p.hi is not None else None, key=f"{pn}_{r}_{k}")
                        elif p.choices:
                            vals[k] = st.selectbox(k, p.choices, index=list(p.choices).index(v) if v in p.choices else 0, key=f"{pn}_{r}_{k}")
                user[r] = vals
        if not chosen:
            st.caption("Tick the items you want to run. Nothing is selected by default.")
        if st.checkbox("Add temperature (−40/25/85 °C, repeats the main item)", key=f"temp_{pn}"):
            chosen.append("temp_sweep")
            user["temp_sweep"] = {"temps": (-40.0, 25.0, 85.0), "target": plans.TEMP_TARGET[part.category]}
        if st.button("📝 Build plan sheet", type="primary", disabled=not chosen):
            sh = plans.propose_plan(tb.ctx, pn, serial, routines=chosen, params=user)
            st.session_state.plan_id = sh["plan_id"]
        if st.session_state.plan_id and st.session_state.plan_id in plans.PENDING:
            sh = plans.PENDING[st.session_state.plan_id]
            st.subheader("④ Review the plan")
            st.markdown(sheet_md(sheet_view(sh)))
            st.caption("Values entered on screen are recorded as user-specified. The bench setup (pad, booster, tuner, bias order) is chosen automatically.")
            if st.button("✅ Confirm & run", type="primary"):
                with st.spinner("Measuring… (virtual bench)"):
                    out = tb.call("run_plan", {"plan_id": sh["plan_id"], "confirmed": True, "note": "GUI confirm button"})
                st.session_state.last_run = out
                st.session_state.plan_id = None
        out = st.session_state.last_run
        if out and "verdict_summary" in out:
            vs = out["verdict_summary"]
            st.success(f"Run {out['status']} — {len(out['results'])} results · PASS {vs['PASS']} · FAIL {vs['FAIL']} · REF {vs['REF']}")
            if out.get("stopped"):
                st.error(f"Stopped: {out['stopped']}")
            for a, b in out.get("failures", []):
                st.warning(f"{a}: {b}")
            for r in out["results"]:
                with st.expander(f"#{r['result_id']} {r['routine']} — " + tr(", ".join(r["verdicts"][:4]))):
                    res = tb.ctx.results[r["result_id"]]
                    st.json(res.summary()["metrics"])
                    if res.verdicts:
                        st.dataframe(pd.DataFrame([{k: v.get(k) for k in ("key", "spec", "measured", "verdict", "detail", "reason")} for v in res.verdicts]),
                                     hide_index=True, width="stretch")
                    for cap, png in plot_result(res):
                        st.image(png, caption=cap)
            rp = Path(out["report"])
            if rp.exists():
                st.download_button("📥 Download integrated report (HTML)", rp.read_bytes(), file_name="report.html", mime="text/html")

# ------------------------------------------------------------ 2) chat
with t_chat:
    st.caption("e.g. 'Check all TX performance of PA-C' → plan sheet → 'proceed'  /  'PA-A power sweep at 2.14 GHz from -30 to 0 dBm in 0.5 dB steps'. English or Korean; Gemini recommended for chat.")
    if not hasattr(st.session_state.agent.llm, "model"):
        st.info("You are using the offline mock LLM: it is rule-based, understands literal requests and mostly replies in Korean. "
                "For natural English chat, choose Gemini in the sidebar, enter your free key and press “Reset session / apply LLM”.")
    for role, msg in st.session_state.chat:
        with st.chat_message(role):
            st.markdown(msg)
    q = st.chat_input("Type a measurement request")
    if q:
        st.session_state.chat.append(("user", q))
        with st.chat_message("user"):
            st.markdown(q)
        with st.chat_message("assistant"):
            with st.spinner("Agent working…"):
                rep = st.session_state.agent.ask(q)
            st.markdown(rep.text)
            if rep.steps:
                with st.expander(f"{len(rep.steps)} tool calls"):
                    for stp in rep.steps:
                        st.code(json.dumps(stp["call"], ensure_ascii=False)[:600])
        st.session_state.chat.append(("assistant", rep.text))

# ------------------------------------------------------------ 3) compare / recommend
with t_cmp:
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Compare parts (datasheet)")
        cc = st.selectbox("Family", list(CATEGORIES), format_func=lambda x: CAT_EN[x], key="cmp_cat")
        res = analysis.compare_parts(category=cc)
        st.dataframe(pd.DataFrame(res["table"]), hide_index=True, width="stretch")
        st.write({k: " > ".join(v) for k, v in res["ranking"].items()})
        st.caption(res["note"])
    with c2:
        st.subheader("Recommend from requirements")
        rc = st.selectbox("Family ", list(CATEGORIES), format_func=lambda x: CAT_EN[x], key="rec_cat")
        f1, f2 = st.columns(2)
        flo = f1.number_input("Min frequency (GHz)", 0.01, 40.0, 2.0)
        fhi = f2.number_input("Max frequency (GHz)", 0.01, 40.0, 3.0)
        keys = [k for k, _, _ in analysis.COMPARE_KEYS[rc]]
        req = {}
        for k, lab, hib in analysis.COMPARE_KEYS[rc]:
            if st.checkbox(f"{lab} {'≥' if hib else '≤'}", key=f"req_{rc}_{k}"):
                req[k] = (">=" if hib else "<=", st.number_input(f"{lab} limit", value=0.0, key=f"reqv_{rc}_{k}"))
        verify = st.checkbox("Verify top candidates by measurement", value=True)
        if st.button("Recommend", type="primary"):
            out = analysis.recommend_parts(rc, flo * 1e9, fhi * 1e9, req, verify, tb.ctx)
            st.write("Candidates", out["candidates"])
            if out.get("verification"):
                st.write("Measured verification", out["verification"])
            with st.expander("Excluded parts"):
                st.write(out["rejected"])

# ------------------------------------------------------------ 4) lot
with t_lot:
    st.subheader("Lot test (n units of the same P/N)")
    lc = st.selectbox("Family  ", list(CATEGORIES), format_func=lambda x: CAT_EN[x], key="lot_cat")
    lp = st.selectbox("P/N", [p.pn for p in parts_by_category(lc)])
    n = st.slider("Number of units", 5, 100, 30)
    preset = {"pa": ("amp_sparams", ["gain_min_dB", "S11_worst_dB"]), "lna": ("amp_nf", ["NF_max_dB", "gain_dB@spec_mid"]),
              "filter": ("filter_sparams", ["IL_worst_passband_dB"]), "switch": ("sw_sparams", ["IL_worst_dB", "ISO_worst_dB"]),
              "divider": ("div_sparams", ["IL_above_split_worst_dB", "amp_unbal_max_dB"]),
              "phase_shifter": ("ps_states" if get_part(lp).control.get("type") == "digital" else "ps_analog",
                                ["RMS_phase_err_deg_max"] if get_part(lp).control.get("type") == "digital" else ["phase_range_min_deg"]),
              "attenuator": ("sparams", ["S21_min_dB"])}[lc]
    st.write(f"Routine `{preset[0]}`, metrics {preset[1]} (conditions: part-based defaults). Enter limits to get a yield.")
    lim = {}
    for m in preset[1]:
        a, b = st.columns(2)
        lo = a.text_input(f"{m} lower limit", "", key=f"lo_{m}")
        hi = b.text_input(f"{m} upper limit", "", key=f"hi_{m}")
        if lo or hi:
            lim[m] = [float(lo) if lo else None, float(hi) if hi else None]
    if st.button("Run lot test", type="primary"):
        with st.spinner(f"Measuring {n} units…"):
            lot = analysis.lot_test(tb.ctx, lp, n, preset[0], preset[1], lim)
        st.metric("Yield", f"{lot['yield_pct']:.1f} %" if lot.get("yield_pct") is not None else "no limits set")
        st.dataframe(pd.DataFrame([{"metric": m, **{k: v for k, v in s.items() if k != "values"}} for m, s in lot["stats"].items()]),
                     hide_index=True, width="stretch")
        for cap, png in analysis.lot_report_png(lot):
            st.image(png, caption=cap)

# ------------------------------------------------------------ 5) results
with t_rep:
    res = tb.ctx.results
    st.write(f"{len(res)} results in this session")
    if res:
        st.dataframe(pd.DataFrame([{"#": i, "Part": f"{r.pn} #{r.serial}", "Measurement": ROUTINE_EN.get(r.routine, r.routine),
                                    "Verdicts": tr(", ".join(f"{v['key']}:{v['verdict']}" for v in r.verdicts[:4]))} for i, r in enumerate(res)]),
                     hide_index=True, width="stretch")
        if st.button("Build full report"):
            out = tb.call("make_report", {})
            p = Path(out["report"])
            st.download_button("📥 Download report", p.read_bytes(), file_name="report.html", mime="text/html")
    with st.expander("SCPI log (last 60 lines)"):
        st.code(tb.ctx.st.scpi_log_text(60))
