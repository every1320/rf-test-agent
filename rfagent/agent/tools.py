"""LLM agent tools (function calling). Every tool returns a JSON-serializable dict.

Confirm-first policy (enforced in the tool layer):
  run_measurement runs at once only when every key condition of the routine came from the user.
  If any is missing it does not run and returns needs_confirmation + a plan sheet (plan_id) -> run_plan after the user confirms.
  A confirmation is valid only if (1) the sheet was shown in the previous turn, (2) the user's own message is an approval
  (consent.reply_kind; 'no', a question or an edit is not) and (3) the call uses the values that were on the sheet.
"""
from __future__ import annotations

import json
import re
import traceback

import numpy as np

from ..catalog import build_catalog, render_text
from ..measure import analysis, plans
from ..measure.context import ROUTINES, Ctx, MeasurementError
from ..measure.safety import SafetyError
from ..measure.station import StationError
from ..parts import CATEGORIES, get_part, parts_by_category
from .consent import reply_kind

CAT_ENUM = list(CATEGORIES)

TOOL_SPECS = [
    {"name": "list_parts",
     "description": "List measurable parts (7 families x 5, anonymized names such as PA-A, LNA-C). Omit category for all. Call when the user asks e.g. 'Which PAs do you have?'.",
     "parameters": {"type": "object", "properties": {"category": {"type": "string", "enum": CAT_ENUM}}}},
    {"name": "part_info",
     "description": "Datasheet specs of one part (min/typ/max, test conditions, source link), bias and control, absolute maximum ratings, list of assumed values.",
     "parameters": {"type": "object", "properties": {"pn": {"type": "string"}}, "required": ["pn"]}},
    {"name": "list_capabilities",
     "description": "Catalog of routines (items, instruments, condition ranges) and instrument specs. Can be filtered by family.",
     "parameters": {"type": "object", "properties": {"category": {"type": "string", "enum": CAT_ENUM}, "detail": {"type": "boolean"}}}},
    {"name": "describe_measurement",
     "description": "Parameters of one routine (unit, allowed range, key or not) and, with pn, the part-based proposed values.",
     "parameters": {"type": "object", "properties": {"routine": {"type": "string"}, "pn": {"type": "string"}}, "required": ["routine"]}},
    {"name": "run_measurement",
     "description": ("Run one routine. params_json = JSON object string with only the conditions the user STATED (units: Hz, dBm, V, °C, s). "
                     "Never guess values (values not in the conversation make the tool refuse and return a confirmation request). "
                     "With a temperature list use routine='temp_sweep', params_json={temps:[...], target:<routine>, target_params:{...}} and run directly. If a key condition is missing it does not run and returns status='needs_confirmation' with a plan sheet (plan_id) "
                     "-> show the sheet to the user, get confirmation, then run_plan(plan_id, confirmed=true). Guardrail blocks return error_type='safety'."),
     "parameters": {"type": "object", "properties": {
         "pn": {"type": "string", "description": "part P/N (currently mounted part if omitted)"}, "serial": {"type": "string"},
         "routine": {"type": "string"}, "params_json": {"type": "string"}}, "required": ["routine"]}},
    {"name": "propose_plan",
     "description": ("Build a plan sheet (does not run). Do not use for a single fully specified measurement (including temperature lists); use run_measurement. For 'measure everything' requests use plan (template) or a routines list. "
                     "Put user-stated conditions in params_json={routine:{param:value}}; the rest is filled with part-based proposals. "
                     "options: loadpull, nf, noise_params, linearity, temperature. Show the returned sheet (gaps = proposed items) to the user and get confirmation."),
     "parameters": {"type": "object", "properties": {
         "pn": {"type": "string"}, "serial": {"type": "string"}, "plan": {"type": "string", "enum": list(plans.PLANS)},
         "routines": {"type": "array", "items": {"type": "string"}}, "params_json": {"type": "string"},
         "options": {"type": "array", "items": {"type": "string"}}}, "required": ["pn"]}},
    {"name": "edit_plan",
     "description": "Edit a plan sheet. edits_json = {routine:{param:value}}, drop = routines to remove. Show the edited sheet again.",
     "parameters": {"type": "object", "properties": {"plan_id": {"type": "string"}, "edits_json": {"type": "string"},
                                                    "drop": {"type": "array", "items": {"type": "string"}}}, "required": ["plan_id"]}},
    {"name": "run_plan",
     "description": "Run a plan sheet the user confirmed. Needs confirmed=true and the user's confirmation text (note). Low risk -> high drive; failed items are logged and the run continues; stops on anomalies. Builds an integrated report.",
     "parameters": {"type": "object", "properties": {"plan_id": {"type": "string"}, "confirmed": {"type": "boolean"},
                                                    "note": {"type": "string"}}, "required": ["plan_id", "confirmed"]}},
    {"name": "compare_parts",
     "description": "Datasheet comparison table and per-metric ranking for parts of one family. pns or category.",
     "parameters": {"type": "object", "properties": {"pns": {"type": "array", "items": {"type": "string"}},
                                                    "category": {"type": "string", "enum": CAT_ENUM}, "sort_by": {"type": "string"}}}},
    {"name": "recommend_parts",
     "description": ("Recommend parts from requirements: band coverage + datasheet screen -> margin ranking -> (verify=true) measure the top candidates. "
                     "requirements_json example: {\"gain_db\": [\">=\", 20], \"nf_db\": [\"<=\", 1.5]}."),
     "parameters": {"type": "object", "properties": {"category": {"type": "string", "enum": CAT_ENUM}, "f_lo_hz": {"type": "number"},
                                                    "f_hi_hz": {"type": "number"}, "requirements_json": {"type": "string"},
                                                    "verify": {"type": "boolean"}}, "required": ["category", "f_lo_hz", "f_hi_hz"]}},
    {"name": "lot_test",
     "description": ("Measure n units of one P/N under the same conditions -> yield, Cpk, distribution, failure Pareto. limits_json = {metric:[lower, upper]} (null allowed). "
                     "Use only limits the user stated: without limits there is no yield, so first propose datasheet-based limits and get confirmation. "
                     "metrics = metric names from that routine's results (a wrong name returns the valid list)."),
     "parameters": {"type": "object", "properties": {"pn": {"type": "string"}, "n": {"type": "integer"}, "routine": {"type": "string"},
                                                    "metrics": {"type": "array", "items": {"type": "string"}},
                                                    "limits_json": {"type": "string"}, "params_json": {"type": "string"}},
                    "required": ["pn", "n", "routine", "metrics"]}},
    {"name": "get_result",
     "description": "Metrics, conditions, datasheet verdicts, warnings and a data summary (up to 40 points) of an earlier result.",
     "parameters": {"type": "object", "properties": {"result_id": {"type": "integer"}}, "required": ["result_id"]}},
    {"name": "check_spec",
     "description": "Compare a result metric with a limit the user gave -> PASS/FAIL. op: <=, >=, <, >.",
     "parameters": {"type": "object", "properties": {"result_id": {"type": "integer"}, "metric": {"type": "string"},
                                                    "op": {"type": "string", "enum": ["<=", ">=", "<", ">"]}, "limit": {"type": "number"}},
                    "required": ["result_id", "metric", "op", "limit"]}},
    {"name": "make_report",
     "description": "HTML report with plots and datasheet verdicts for the given results. Omit result_ids for the whole session.",
     "parameters": {"type": "object", "properties": {"result_ids": {"type": "array", "items": {"type": "integer"}}, "title": {"type": "string"}}}},
    {"name": "bench_status",
     "description": "Mounted part, switch routes, bias, temperature, calibration state and (virtual bench) damage.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "get_scpi_log",
     "description": "Recent SCPI command log.", "parameters": {"type": "object", "properties": {"last_n": {"type": "integer"}}}},
]


def _json_safe(x):
    if isinstance(x, dict):
        return {str(k): _json_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_json_safe(v) for v in x]
    if isinstance(x, np.ndarray):
        return _json_safe(x.tolist())
    if isinstance(x, (np.floating, float)):
        return None if not np.isfinite(x) else round(float(x), 4)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, complex):
        return {"mag": round(abs(x), 4), "deg": round(float(np.degrees(np.angle(x))), 2)}
    return x


def _loads(s):
    if s is None or s == "":
        return {}
    if isinstance(s, dict):
        return s
    d = json.loads(s)
    if not isinstance(d, dict):
        raise ValueError("a JSON object is required")
    return d


def _tuples(d):
    return {k: (tuple(v) if isinstance(v, list) else v) for k, v in d.items()}


def sheet_view(sh: dict) -> dict:
    """Plan-sheet summary (for the LLM and the UI)."""
    steps = []
    for k, s in enumerate(sh["steps"]):
        keyp = [f"{p['name']}={p['display']}{'' if p['source'] == 'user' else ' (proposed)'}" for p in s["params"] if p["key"]]
        steps.append({"no": k + 1, "routine": s["routine"], "title": s["title"], "key_conditions": keyp, "equipment": s["equipment"]})
    return {"plan_id": sh["plan_id"], "title": sh["title"], "part": f"{sh['pn']} #{sh['serial']}", "steps": steps,
            "gaps": sh["gaps"], "fully_specified": sh["fully_specified"], "spec_conditions": sh["spec_conditions"]}


def _same(a, b) -> bool:
    """Equal values, with a float tolerance; lists/tuples and dicts element by element."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    num = (int, float, np.number)
    if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))
    return a == b


class ToolBox:
    def __init__(self, ctx: Ctx | None = None, report_dir="reports"):
        self.ctx = ctx or Ctx()
        self.report_dir = report_dir
        self.calls: list[dict] = []
        self.confirmations: dict[str, dict] = {}
        # conversation state that enforces confirm-first in the tool layer (Agent calls begin_turn; direct CLI/GUI calls keep turn=0 -> not applied)
        self.turn = 0
        self.user_texts: list[str] = []
        self.pending_conf: dict[tuple, dict] = {}  # (pn, routine) -> {"turn": turn of the request, "values": values shown to the user}
        self.plan_turn: dict[str, int] = {}  # plan_id -> turn in which the sheet was last shown

    def begin_turn(self, text: str):
        self.turn += 1
        self.user_texts.append(text)

    def reset_conversation(self):
        self.user_texts, self.pending_conf, self.plan_turn = [], {}, {}

    def _reply(self) -> str:
        """How the user's latest message reads: approve | reject | other."""
        return reply_kind(self.user_texts[-1]) if self.user_texts else "other"

    def _approved(self, shown_turn) -> bool:
        """The user approved what was shown in the turn just before this one."""
        return shown_turn is not None and shown_turn == self.turn - 1 and self._reply() == "approve"

    def _declined(self) -> dict | None:
        if self.turn and self._reply() == "reject":
            return {"status": "not_confirmed", "issues": ["The user's last message declines or stops the measurement."],
                    "instruction": "Not run. Do not retry in this turn; acknowledge it and ask the user what to change."}
        return None

    def _ungrounded_values(self, values) -> list:
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", " ".join(self.user_texts))]
        return [v for v in values if not any(abs(n - float(v)) <= 1e-6 * max(1.0, abs(float(v))) for n in nums)]

    def _ungrounded(self, routine: str, params: dict) -> list:
        """Find key-condition values the user never said in the conversation (values guessed by the LLM) -> [(name, value)].
        Conditions of a temp_sweep target are named 'target_params.<name>'."""
        if not self.turn:
            return []
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", " ".join(self.user_texts))]

        def ok(v, hz):
            if v is None or isinstance(v, (bool, str)):
                return True
            if isinstance(v, (list, tuple)):
                return all(ok(x, hz) for x in v)
            if isinstance(v, dict):
                return True
            v = float(v)
            for n in nums:
                for sc in ((1, 1e3, 1e6, 1e9) if hz else (1,)):
                    for m in ((n, abs(n)) if hz else (n,)):
                        if abs(m * sc - v) <= 1e-6 * max(1.0, abs(v)):
                            return True
            return False

        spec = ROUTINES[routine]
        bad = [(k, params[k]) for k, pp in spec.params.items()
               if pp.key and k in params and not ok(params[k], pp.unit == "Hz")]
        if routine == "temp_sweep" and isinstance(params.get("target_params"), dict) and params.get("target") in ROUTINES:
            tspec = ROUTINES[params["target"]]
            bad += [(f"target_params.{k}", v) for k, v in params["target_params"].items()
                    if k in tspec.params and tspec.params[k].key and not ok(v, tspec.params[k].unit == "Hz")]
        return bad

    def call(self, name: str, args: dict) -> dict:
        return self._guarded(name, getattr(self, "t_" + name, None), args)

    def _guarded(self, name: str, fn, args: dict) -> dict:
        """Run fn(**args), turn exceptions into error results and log the call."""
        rec = {"name": name, "args": args}
        if fn is None:
            out = {"error": f"unknown tool {name}", "error_type": "usage"}
        else:
            try:
                out = fn(**(args or {}))
            except SafetyError as e:
                out = {"error": str(e), "error_type": "safety"}
            except (MeasurementError, TypeError, ValueError, KeyError, json.JSONDecodeError) as e:
                out = {"error": str(e), "error_type": "usage"}
            except StationError as e:
                out = {"error": str(e), "error_type": "instrument"}
            except Exception as e:  # noqa
                out = {"error": f"{type(e).__name__}: {e}", "error_type": "internal", "trace": traceback.format_exc(limit=3)}
        rec["result"] = out
        self.calls.append(rec)
        return _json_safe(out)

    # ------------------------------------------------------------ parts and catalog
    def t_list_parts(self, category=None):
        out = {}
        for c, label in CATEGORIES.items():
            if category and c != category:
                continue
            out[c] = {"label": label, "parts": [p.to_dict(brief=True) for p in parts_by_category(c)]}
        return {"categories": out}

    def t_part_info(self, pn):
        p = get_part(pn)
        return p.to_dict()

    def t_list_capabilities(self, category=None, detail=False):
        return {"catalog": render_text(build_catalog(), category, bool(detail))}

    def t_describe_measurement(self, routine, pn=None):
        if routine not in ROUTINES:
            raise MeasurementError(f"unknown routine '{routine}'. available: {sorted(ROUTINES)}")
        d = dict(build_catalog()["measurements"][routine])
        if pn:
            part = get_part(pn)
            save = self.ctx.part
            self.ctx.part = part
            try:
                args, src = self.ctx.resolve(routine, {})
            finally:
                self.ctx.part = save
            d["proposed_for_" + part.pn] = {k: v for k, v in args.items()}
        return d

    # ------------------------------------------------------------ measurement (confirm-first)
    def _mount(self, pn, serial):
        if pn:
            same = self.ctx.part is not None and self.ctx.part.pn == get_part(pn).pn and not str(self.ctx.serial).startswith("LOT")
            self.ctx.mount(pn, serial or (self.ctx.serial if same else "SN0001"))
        elif self.ctx.part is None:
            raise MeasurementError("Tell me which part (P/N) to measure")
        elif serial and serial != self.ctx.serial:
            self.ctx.mount(self.ctx.part.pn, serial)
        return self.ctx.part

    def t_run_measurement(self, routine, params_json="{}", pn=None, serial=None):
        declined = self._declined()
        if declined:
            return declined
        part = get_part(pn) if pn else self.ctx.part
        if part is None:
            raise MeasurementError("Tell me which part (P/N) to measure")
        if routine not in ROUTINES:
            raise MeasurementError(f"unknown routine '{routine}'. available: {sorted(ROUTINES)}")
        params = _tuples(_loads(params_json))
        spec = ROUTINES[routine]
        pkey = (part.pn, routine)
        issues, confirmed = [], False
        pend = self.pending_conf.get(pkey) if self.turn else None
        if pend and self._approved(pend["turn"]):
            changed = [k for k, v in params.items() if v is not None and not (k in pend["values"] and _same(v, pend["values"][k]))]
            if serial and serial != pend["serial"]:
                changed.append("serial")
            if changed:
                issues.append(f"Not run: the call differs from the sheet the user confirmed ({', '.join(changed)}).")
            else:  # run exactly what was on the sheet
                params, serial, confirmed = dict(pend["values"]), pend["serial"], True
                self.plan_turn.pop(pend["plan_id"], None)  # one approval, one run
        if not confirmed:
            missing = [k for k, p in spec.params.items() if p.key and params.get(k) is None]
            if routine == "temp_sweep":
                missing = [k for k in ("temps", "target") if params.get(k) is None]
            if missing:
                issues.append(f"Not run: the request is missing key conditions ({', '.join(missing)}).")
            guessed = self._ungrounded(routine, params)
            if guessed:
                issues.append(f"Not run: the call contains values the user did not state ({', '.join(f'{k}={v}' for k, v in guessed)}). "
                              "They were dropped; the plan sheet shows part-based proposals instead. Show the sheet and get confirmation.")
                if isinstance(params.get("target_params"), dict):
                    params["target_params"] = dict(params["target_params"])
                for k, _ in guessed:
                    if k.startswith("target_params."):
                        params["target_params"].pop(k.split(".", 1)[1], None)
                    else:
                        params.pop(k, None)
            lo, hi = part.band
            fs = [params[k] for k in ("freq", "start", "stop", "center") if isinstance(params.get(k), (int, float))]
            out_band = [f for f in fs if f < lo * 0.999 or f > hi * 1.001]
            if out_band and routine not in ("filter_sparams", "sparams", "sw_sparams", "div_sparams", "amp_sparams", "filter_group_delay"):
                issues.append(f"Requested frequency {', '.join(f'{f/1e9:g} GHz' for f in out_band)} is outside the {part.pn} band ({part.band_str()}). "
                              "Confirm this is intended (no spec verdicts out of band).")
            if issues:
                sh = plans.propose_plan(self.ctx, part.pn, serial or "SN0001", routines=[routine], params={routine: params})
                step = next((s for s in sh["steps"] if s["routine"] == routine), None)
                self.pending_conf.pop(pkey, None)
                if step:  # no step = the routine does not apply to this part, so there is nothing to approve
                    self.pending_conf[pkey] = {"turn": self.turn, "plan_id": sh["plan_id"], "serial": sh["serial"],
                                               "values": {p["name"]: p["value"] for p in step["params"] if p["value"] is not None}}
                self.plan_turn[sh["plan_id"]] = self.turn
                return {"status": "needs_confirmation", "missing": missing, "issues": issues, "plan": sheet_view(sh),
                        "instruction": "Not run. Show the reason and the plan sheet (with proposals) to the user and get confirmation or edits."}
        self._mount(part.pn, serial)
        self.pending_conf.pop(pkey, None)
        r = self.ctx.run(routine, **params)
        rid = len(self.ctx.results) - 1
        sm = r.summary()
        return {"status": "done", "result_id": rid, "part": sm["part"], "title": sm["title"], "metrics": sm["metrics"],
                "datasheet_check": sm["datasheet_check"], "warnings": sm["warnings"], "virtual_time_s": sm["virtual_time_s"]}

    def t_propose_plan(self, pn, serial=None, plan=None, routines=None, params_json="{}", options=None):
        p = _loads(params_json)
        p = {r: _tuples(kv) for r, kv in p.items()}
        sh = plans.propose_plan(self.ctx, pn, serial or "SN0001", plan, routines, p, options)
        self.plan_turn[sh["plan_id"]] = self.turn
        return {"status": "plan_proposed", "plan": sheet_view(sh)}

    def t_edit_plan(self, plan_id, edits_json="{}", drop=None):
        if plan_id not in plans.PENDING:
            raise MeasurementError(f"plan {plan_id} not found")
        e = {r: _tuples(kv) for r, kv in _loads(edits_json).items()}
        sh = plans.edit_plan(plan_id, e, drop)
        self.plan_turn[plan_id] = self.turn  # an edited sheet must be shown and confirmed again
        self._forget_pending(plan_id)
        return {"status": "plan_updated", "plan": sheet_view(sh)}

    def t_run_plan(self, plan_id, confirmed=False, note=""):
        if plan_id not in plans.PENDING:
            raise MeasurementError(f"plan {plan_id} not found")
        declined = self._declined()
        if declined:
            return declined
        if not confirmed or (self.turn and not self._approved(self.plan_turn.get(plan_id))):
            return {"status": "not_confirmed", "instruction": "Not run without the user's confirmation. Show the plan sheet; run_plan works only "
                    "when the user's next message approves it (e.g. 'proceed'). After a question or an edit, show the sheet again with edit_plan."}
        self.plan_turn.pop(plan_id, None)  # one approval, one run
        self._forget_pending(plan_id)
        return self._execute_plan(plan_id, note)

    def _forget_pending(self, plan_id):
        """The sheet was run or changed: its values can no longer be approved through run_measurement."""
        self.pending_conf = {k: v for k, v in self.pending_conf.items() if v.get("plan_id") != plan_id}

    def confirm_and_run(self, plan_id, note="GUI confirm button"):
        """For a UI button the user pressed on the sheet itself. Not a tool: the LLM cannot reach it through call()."""
        return self._guarded("confirm_and_run", self._execute_plan, {"plan_id": plan_id, "note": note})

    def _execute_plan(self, plan_id, note=""):
        if plan_id not in plans.PENDING:
            raise MeasurementError(f"plan {plan_id} not found")
        sh = plans.PENDING[plan_id]
        conf = {"confirmed": True, "note": note or "user confirmed", "gaps_accepted_as_proposed": sh["gaps"]}
        i0 = len(self.ctx.results)
        out = plans.run_plan(self.ctx, sh, conf)
        from ..report import make_report
        path = make_report(out["results"], self.ctx.st, self.report_dir, title=f"{sh['title']} — {sh['pn']} #{sh['serial']}",
                           part=get_part(sh["pn"]), plan=sh, confirmation=conf, failures=out["failures"])
        self.confirmations[plan_id] = conf
        res = []
        for k, r in enumerate(out["results"]):
            sm = r.summary()
            res.append({"result_id": i0 + k, "routine": r.routine, "metrics": {a: b for a, b in list(sm["metrics"].items())[:6] if a != "table"},
                        "verdicts": [f"{v['key']}: {v['verdict']}" for v in r.verdicts]})
        return {"status": "stopped" if out["stopped"] else "done", "stopped": out["stopped"], "results": res,
                "failures": out["failures"], "verdict_summary": plans.summarize(out["results"]), "report": str(path)}

    # ------------------------------------------------------------ analysis
    def t_compare_parts(self, pns=None, category=None, sort_by=None):
        return analysis.compare_parts(pns, category, sort_by)

    def t_recommend_parts(self, category, f_lo_hz, f_hi_hz, requirements_json="{}", verify=False):
        req = {k: (v[0], float(v[1])) for k, v in _loads(requirements_json).items()}
        return analysis.recommend_parts(category, float(f_lo_hz), float(f_hi_hz), req, bool(verify), self.ctx)

    def t_lot_test(self, pn, n, routine, metrics, limits_json="{}", params_json="{}"):
        if not (1 <= int(n) <= 200):
            raise MeasurementError("n must be 1–200")
        declined = self._declined()
        if declined:
            return declined
        limits = _loads(limits_json) or {}
        pkey = (pn, "lot_test")
        if self.turn:
            pend = self.pending_conf.get(pkey)
            shown = pend["values"] if pend and self._approved(pend["turn"]) else {}
            nums_ok = lambda v: not self._ungrounded_values([x for x in (v or []) if x is not None])
            guessed = {m: v for m, v in limits.items() if not nums_ok(v) and not (m in shown and _same(v, shown[m]))}
            if guessed:
                self.pending_conf[pkey] = {"turn": self.turn, "values": guessed}
                return {"status": "needs_confirmation", "proposed_limits": guessed,
                        "issues": [f"Tried to compute yield with pass/fail limits the user did not state {guessed}. Yield depends on the limits, so "
                                   "show the limits and their basis (datasheet min/max or typ-based proposal) and get confirmation."],
                        "instruction": "Not run. Call again after the user confirms the limits in their next message."}
        self.pending_conf.pop(pkey, None)
        lot = analysis.lot_test(self.ctx, pn, int(n), routine, list(metrics), limits, _tuples(_loads(params_json)))
        lot.pop("rows", None)
        for st in lot["stats"].values():
            st.pop("values", None)
        return lot

    # ------------------------------------------------------------ results and reports
    def _res(self, result_id):
        try:
            return self.ctx.results[int(result_id)]
        except (IndexError, ValueError):
            raise MeasurementError(f"result_id {result_id} not found (0..{len(self.ctx.results) - 1})")

    def t_get_result(self, result_id):
        r = self._res(result_id)
        data = {}
        for k, v in r.data.items():
            a = np.asarray(v)
            if a.ndim == 1 and a.size > 40:
                a = a[np.linspace(0, a.size - 1, 40).astype(int)]
            elif a.ndim > 1:
                a = f"array{a.shape}"
            data[k] = a
        return {**r.summary(), "data_preview": data}

    def t_check_spec(self, result_id, metric, op, limit):
        r = self._res(result_id)
        if metric not in r.metrics:
            raise MeasurementError(f"metric '{metric}' not in {list(r.metrics)}")
        v = r.metrics[metric]
        if v is None:
            return {"metric": metric, "value": None, "verdict": "N/A (no measured value)"}
        ok = {"<=": v <= limit, ">=": v >= limit, "<": v < limit, ">": v > limit}[op]
        return {"metric": metric, "value": v, "limit": f"{op} {limit}", "verdict": "PASS" if ok else "FAIL",
                "margin": (limit - v) if op in ("<=", "<") else (v - limit)}

    def t_make_report(self, result_ids=None, title="RF Test Agent Report"):
        from ..report import make_report
        res = self.ctx.results if not result_ids else [self._res(i) for i in result_ids]
        part = get_part(res[-1].pn) if res and res[-1].pn != "-" else None
        path = make_report(res, self.ctx.st, self.report_dir, title=title, part=part)
        return {"report": str(path), "results": len(res)}

    def t_bench_status(self):
        st = self.ctx.st
        out = {"mounted": f"{self.ctx.part.pn} #{self.ctx.serial}" if self.ctx.part else None, "route": dict(self.ctx.route_state),
               "bias": dict(self.ctx.bias_state), "rf_on": self.ctx.rf_on, "vna_cal": st.cal.get("vna"),
               "power_cal_points": len(st.cal.get("power", {})), "virtual_time_min": round(st.now() / 60, 1)}
        if st.bench:
            b = st.bench
            out["board_temp_C"] = round(b.board_temp, 2)
            out["dut_damaged"] = b.socket.damage_reason if b.socket.damaged else None
            out["pad_damaged"] = {k: v for k, v in b.pad_damaged.items() if v}
            out["instrument_damage"] = {n: True for n, i in b.instruments.items() if getattr(i, "damaged", False) is True
                                        or (isinstance(getattr(i, "damaged", None), dict) and any(i.damaged.values()))}
        return out

    def t_get_scpi_log(self, last_n=40):
        return {"log": self.ctx.st.scpi_log_text(int(last_n))}
