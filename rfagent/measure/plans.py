"""Test-plan templates + plan sheets (confirm-first policy) + batch execution.

Policy:
  - All key conditions stated in the request -> run immediately.
  - Any missing -> show a one-page plan sheet (gaps filled with part-based proposals); run after confirm/edit.
  - Bench setup (pad, booster, tuner band, bias order) is chosen automatically and shown on the sheet.
  - Anomaly during the run (bias or DUT) -> stop at once and ask. A failed item is logged and the run continues.
  - Guardrail limits are never exceeded.
"""
from __future__ import annotations

import itertools
import math

from ..parts import Part, get_part
from .context import ROUTINES, Ctx, MeasurementError
from .safety import PADS, Guard, SafetyError

PLANS = {
    "pa_tx_full": dict(cat="pa", title="PA TX full characterization",
                       steps=["dc_bias", "amp_bias_tune", "amp_sparams", "amp_power_sweep", "amp_amam_ampm", "amp_freq_sweep",
                              "amp_harmonics", "amp_imd3", "amp_evm_aclr"],
                       options={"loadpull": ["amp_loadpull"], "nf": ["amp_nf"], "temperature": ["temp_sweep"]}),
    "lna_rx_full": dict(cat="lna", title="LNA RX full characterization",
                        steps=["dc_bias", "amp_bias_tune", "amp_sparams", "amp_nf", "amp_power_sweep", "amp_imd3"],
                        options={"noise_params": ["amp_noise_params"], "temperature": ["temp_sweep"]}),
    "filter_full": dict(cat="filter", title="Filter full characterization", steps=["filter_sparams", "filter_group_delay"],
                        options={"temperature": ["temp_sweep"]}),
    "phase_shifter_full": dict(cat="phase_shifter", title="Phase shifter full characterization", steps=["dc_bias", "ps_states", "ps_analog"],
                               options={"linearity": ["ctrl_linearity"], "temperature": ["temp_sweep"]}),
    "switch_full": dict(cat="switch", title="RF switch full characterization", steps=["dc_bias", "sw_sparams", "sw_switching_time", "ctrl_linearity"],
                        options={"temperature": ["temp_sweep"]}),
    "attenuator_full": dict(cat="attenuator", title="Attenuator full characterization", steps=["dc_bias", "att_states", "att_vva", "sparams", "sw_switching_time"],
                            options={"linearity": ["ctrl_linearity"], "temperature": ["temp_sweep"]}),
    "divider_full": dict(cat="divider", title="Power divider full characterization", steps=["div_sparams"], options={"temperature": ["temp_sweep"]}),
}
TEMP_TARGET = {"pa": "amp_sparams", "lna": "amp_nf", "filter": "filter_sparams", "phase_shifter": "ps_states",
               "switch": "sw_sparams", "attenuator": "att_states", "divider": "div_sparams"}
PENDING: dict[str, dict] = {}
_ids = itertools.count(1)


def default_plan(part: Part) -> str:
    return {"pa": "pa_tx_full", "lna": "lna_rx_full"}.get(part.category, f"{part.category}_full")


def _applicable(rname: str, part: Part) -> bool:
    """Drop steps that make no sense for the part (e.g. gate tuning on a self-biased device, analog curve on a digital device)."""
    if not ROUTINES[rname].applies(part):
        return False
    ctl = (part.control or {}).get("type")
    ctrl_model = part.model.get("ctrl")
    if rname == "amp_bias_tune":
        return part.gate_pin is not None
    if rname == "dc_bias":
        return bool(part.supplies)
    if rname == "ps_states":
        return ctl == "digital"
    if rname == "ps_analog":
        return ctl == "analog"
    if rname == "att_states":
        return ctrl_model == "digital"
    if rname == "att_vva":
        return ctrl_model == "vva"
    if rname == "sparams":
        return part.category == "attenuator" and ctrl_model == "fixed"
    if rname == "sw_switching_time" and part.category == "attenuator":
        return ctrl_model == "digital"
    if rname == "ctrl_linearity":
        return part.category in ("switch", "phase_shifter", "attenuator") and ctrl_model != "fixed"
    return ROUTINES[rname].applies(part)


def _display(v, unit):
    if v is None:
        return "-"
    if isinstance(v, float) and unit == "Hz":
        return f"{v / 1e9:g} GHz" if v >= 1e9 else f"{v / 1e6:g} MHz"
    if isinstance(v, float):
        return f"{v:g} {unit}".strip()
    return f"{v} {unit}".strip() if unit else str(v)


def _sg_pmax(f):
    return 18.0 if f <= 20e9 else (15.0 if f <= 40e9 else 12.0)


def equipment_note(rname: str, part: Part, args: dict) -> str:
    """Describe the automatic bench setup for a routine and its conditions (for the plan sheet; the run uses the same rules)."""
    notes = []
    f = args.get("freq") or args.get("start")
    if f:
        notes.append("tuner LOW (0.4–8 GHz)" if f < 6e9 else "tuner HIGH (6–50 GHz)")
    drive = args.get("pin_stop") or args.get("pin_sat") or args.get("pin")
    if drive is not None and rname not in ("sw_switching_time",):
        try:
            pad = Guard.choose_pad(part, drive, "PM")
            notes.append(f"output pad {PADS[pad][0]:g} dB")
        except SafetyError as e:
            notes.append(str(e))
        if f and drive + 4 > _sg_pmax(args.get("stop") or f) - 0.5:
            notes.append("SG booster (+30 dB)")
    if rname in ("sw_sparams", "div_sparams"):
        notes.append("4-port VNA (P3/P4 -> other outputs)")
    if rname.startswith("amp_nf") or rname == "amp_noise_params":
        notes.append("noise source 346B (low band)" if (args.get("start") or args.get("freq") or 1e9) < 1e9 else "noise source 346CK01")
    if part.supplies and rname not in ("filter_sparams", "div_sparams"):
        order = "gate -> drain -> gate nominal" if part.gate_pin else "negative -> positive"
        pins = ", ".join(f"{k} {s['nom']:g} V→CH{s['ch']}" for k, s in part.supplies.items())
        notes.append(f"bias {pins} ({order})")
    return " · ".join(notes)


def _sheet_step(ctx: Ctx, rname: str, part: Part, user: dict):
    spec = ROUTINES[rname]
    save = ctx.part
    ctx.part = part
    try:
        args, src = ctx.resolve(rname, user)
    finally:
        ctx.part = save
    params, gaps = [], []
    for k, p in spec.params.items():
        params.append({"name": k, "value": args[k], "unit": p.unit, "display": _display(args[k], p.unit), "source": src[k],
                       "key": p.key, "desc": p.desc})
        if p.key and src[k] != "user":
            gaps.append(f"{rname}.{k}")
    return {"routine": rname, "title": spec.title, "risk": spec.risk, "params": params, "args": args,
            "equipment": equipment_note(rname, part, args)}, gaps


def propose_plan(ctx: Ctx, pn: str, serial: str = "SN0001", plan: str | None = None, routines: list | None = None,
                 params: dict | None = None, options: list | None = None) -> dict:
    """Build a plan sheet. params = {routine: {param: value}} (user-specified). gaps = key conditions the user did not set."""
    part = get_part(pn)
    params = params or {}
    if routines:
        steps = list(routines)
        title = "Custom measurement"
    else:
        pname = plan or default_plan(part)
        if pname not in PLANS:
            raise MeasurementError(f"unknown plan {pname}; available {sorted(PLANS)}")
        tpl = PLANS[pname]
        if tpl["cat"] != part.category:
            raise MeasurementError(f"{pname} is for {tpl['cat']} ({part.pn} = {part.category})")
        steps = list(tpl["steps"])
        for o in options or []:
            steps += tpl["options"].get(o, [])
        title = tpl["title"]
    steps = [s for s in steps if s in ROUTINES and _applicable(s, part)]
    steps.sort(key=lambda s: ROUTINES[s].risk)  # low risk -> high drive
    out, gaps = [], []
    for s in steps:
        u = dict(params.get(s, {}))
        if s == "temp_sweep":
            u.setdefault("target", TEMP_TARGET[part.category])
        st, g = _sheet_step(ctx, s, part, u)
        out.append(st)
        gaps += g
    pid = f"P{next(_ids):03d}"
    sheet = {"plan_id": pid, "title": title, "pn": part.pn, "serial": serial, "part": part.to_dict(brief=True),
             "steps": out, "gaps": gaps, "fully_specified": not gaps,
             "spec_conditions": {"f": [x / 1e9 for x in part.cond.get("f", part.band)], **{k: v for k, v in part.cond.items() if k != "f"}},
             "policy": "Key conditions the user did not set are marked 'proposed'. Runs after confirmation or edits."}
    PENDING[pid] = sheet
    return sheet


def edit_plan(pid: str, edits: dict | None = None, drop: list | None = None) -> dict:
    """edits = {routine: {param: value}}, drop = [routine]. Returns the updated sheet with the same ID."""
    sheet = PENDING[pid]
    ctx = Ctx.__new__(Ctx)  # lightweight context used only for resolve
    ctx.part = None
    user = {s["routine"]: {p["name"]: p["value"] for p in s["params"] if p["source"] == "user"} for s in sheet["steps"]}
    for r, kv in (edits or {}).items():
        user.setdefault(r, {}).update(kv)
    part = get_part(sheet["pn"])
    steps, gaps = [], []
    for s in sheet["steps"]:
        if s["routine"] in (drop or []):
            continue
        st, g = _sheet_step(ctx, s["routine"], part, user.get(s["routine"], {}))
        steps.append(st)
        gaps += g
    for r in (edits or {}):
        if r not in [s["routine"] for s in steps] and r in ROUTINES and _applicable(r, part):
            st, g = _sheet_step(ctx, r, part, user[r])
            steps.append(st)
            gaps += g
    steps.sort(key=lambda s: ROUTINES[s["routine"]].risk)
    sheet.update(steps=steps, gaps=gaps, fully_specified=not gaps)
    return sheet


def health_check(ctx: Ctx):
    """Health check between steps: quiescent current of an active part outside nominal ±50 % is an anomaly (stop)."""
    part = ctx.part
    if part is None or not part.active or not ctx.bias_state:
        return None
    v, i = ctx.supply()
    exp = (part.spec_value("idq_ma") or part.supplies[part.drain_pin]["i_nom"] * 1e3)
    if exp and not (0.5 * exp <= i * 1e3 <= 1.5 * exp):
        return f"quiescent current {i * 1e3:.1f} mA (outside expected {exp:.0f} mA ±50 %) — possible DUT damage, oscillation or bias fault"
    return None


def run_plan(ctx: Ctx, sheet: dict, confirmation: dict | None = None) -> dict:
    """Run a plan sheet: log individual failures and continue; stop at once on an anomaly. Returns results, failures, stopped."""
    ctx.mount(sheet["pn"], sheet["serial"])
    results, failures = [], []
    stopped = None
    for st in sheet["steps"]:
        user = {p["name"]: p["value"] for p in st["params"]}
        try:
            r = ctx.run(st["routine"], **user)
            results.append(r)
        except SafetyError as e:
            failures.append((st["routine"], f"guardrail block: {e}"))
        except Exception as e:  # instrument/measurement error: log and continue
            failures.append((st["routine"], f"{type(e).__name__}: {e}"))
        try:
            ctx.safe_state()
            anomaly = health_check(ctx)
        except Exception as e:
            anomaly = f"health check failed: {e}"
        if anomaly:
            stopped = {"after": st["routine"], "reason": anomaly}
            ctx.rf_off()
            ctx.all_supplies_off()
            break
    if not stopped:
        try:
            ctx.rf_off()
            ctx.all_supplies_off()
        except Exception:
            pass
    return {"results": results, "failures": failures, "stopped": stopped, "confirmation": confirmation}


def summarize(results) -> dict:
    v = {"PASS": 0, "FAIL": 0, "REF": 0}
    for r in results:
        for x in r.verdicts:
            v[x["verdict"]] = v.get(x["verdict"], 0) + 1
    return v
