"""LLM back ends: Gemini (function calling, free tier) / Mock (rule-based, for offline checks).

Common interface
  start(system_prompt, tool_specs)
  user(text) -> Turn
  tool_results([(call, result_dict), ...]) -> Turn
If Turn.calls is empty, Turn.text is the final answer.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field

from .consent import reply_kind


@dataclass
class ToolCall:
    name: str
    args: dict
    id: str | None = None


@dataclass
class Turn:
    text: str = ""
    calls: list = field(default_factory=list)


# ====================================================================== Gemini
class GeminiLLM:
    """google-genai SDK. Environment variable GEMINI_API_KEY (free Google AI Studio key).
    Default model is a Flash model with function calling on the free tier; override with --model."""

    def __init__(self, model: str | None = None, api_key: str | None = None, temperature: float = 0.2):
        from google import genai
        from google.genai import types
        self.types = types
        key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set (get a free key at https://aistudio.google.com/apikey)")
        self.client = genai.Client(api_key=key)
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.temperature = temperature
        self.contents = []

    def start(self, system_prompt, tool_specs):
        t = self.types
        decls = [t.FunctionDeclaration(name=s["name"], description=s["description"], parameters_json_schema=s["parameters"])
                 for s in tool_specs]
        self.config = t.GenerateContentConfig(
            system_instruction=system_prompt, tools=[t.Tool(function_declarations=decls)], temperature=self.temperature,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True))
        self.contents = []

    def _generate(self) -> Turn:
        last = None
        for k in range(4):
            try:
                resp = self.client.models.generate_content(model=self.model, contents=self.contents, config=self.config)
                break
            except Exception as e:  # 429 (free-tier rate limit) etc. -> wait and retry
                last = e
                msg = str(e)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "503" in msg or "UNAVAILABLE" in msg:
                    time.sleep(15 * (k + 1))
                    continue
                raise
        else:
            raise RuntimeError(f"Gemini call failed: {last}")
        if not resp.candidates or resp.candidates[0].content is None:
            return Turn(f"(empty response: {getattr(resp, 'prompt_feedback', None)})", [])
        content = resp.candidates[0].content
        self.contents.append(content)  # keep the original object to preserve thought signatures
        calls, texts = [], []
        for p in (content.parts or []):
            if p.function_call:
                calls.append(ToolCall(p.function_call.name, dict(p.function_call.args or {}), p.function_call.id))
            elif p.text and not getattr(p, "thought", False):
                texts.append(p.text)
        return Turn("\n".join(texts).strip(), calls)

    def _send(self, content) -> Turn:
        n = len(self.contents)
        self.contents.append(content)
        try:
            return self._generate()
        except Exception:
            del self.contents[n:]  # drop the failed turn from the history
            raise

    def user(self, text) -> Turn:
        return self._send(self.types.Content(role="user", parts=[self.types.Part.from_text(text=text)]))

    def tool_results(self, results) -> Turn:
        parts = [self.types.Part.from_function_response(name=c.name, response={"result": r}, id=c.id) for c, r in results]
        return self._send(self.types.Content(role="user", parts=parts))

    def ping(self):
        """Check key, model and tool schema in one request."""
        try:
            self.client.models.generate_content(model=self.model, contents="ping", config=self.config)
        except Exception as e:
            msg = str(e)
            hint = ("the API key is wrong or not set" if ("API_KEY" in msg or "401" in msg or "403" in msg or "400" in msg and "key" in msg.lower())
                    else f"model '{self.model}' is not available -> pass another Flash model with --model" if ("404" in msg or "not found" in msg.lower())
                    else "free-tier limit reached (per minute or per day) -> retry later or tomorrow, or use another model with --model" if ("429" in msg or "RESOURCE_EXHAUSTED" in msg)
                    else "google-genai may be too old -> pip install -U google-genai" if isinstance(e, (TypeError, AttributeError))
                    else "see the original error below")
            raise RuntimeError(f"Gemini pre-check failed: {hint}\noriginal: {type(e).__name__}: {msg[:400]}") from e


# ====================================================================== Mock (rule-based)
from ..parts import CATEGORIES, load_parts  # noqa: E402

CAT_WORDS = {
    "pa": [r"\bPAs?\b", "전력 ?증폭", "power amp"], "lna": [r"\bLNAs?\b", "저잡음", "low.?noise"], "filter": ["필터", "filter"],
    "phase_shifter": ["위상 ?변위기", "위상 ?천이기", "phase shifter"], "switch": ["스위치", r"\bswitch", "SP[2-8D]T"],
    "attenuator": ["감쇠기", "attenuator", r"\bVVA\b"], "divider": ["디바이더", "분배기", "스플리터", "divider", "splitter", "combiner"],
}
ROUTINE_RULES = [  # (patterns, {family|None: routine}); Korean and English input patterns
    (["잡음 ?파라미터", "noise param", "소스 ?풀", "source.?pull", "Fmin"], {None: "amp_noise_params"}),
    (["로드 ?풀", "load.?pull"], {None: "amp_loadpull"}),
    (["EVM", "ACLR", "ACPR"], {None: "amp_evm_aclr"}),
    (["잡음 ?지수", r"\bNF\b", "noise figure"], {None: "amp_nf"}),
    (["IMD", "OIP3", "IIP3", "2.?톤", "투톤", "two.?tone", "TOI", r"\bIP3\b"], {"pa": "amp_imd3", "lna": "amp_imd3", None: "ctrl_linearity"}),
    (["고조파", "harmonic"], {None: "amp_harmonics"}),
    (["AM.?PM", "AM.?AM"], {None: "amp_amam_ampm"}),
    (["게이트 ?튜닝", "Idq ?(맞|튜닝)", "bias ?tun"], {None: "amp_bias_tune"}),
    (["주파수별", "주파수 ?스윕", "frequency sweep"], {None: "amp_freq_sweep"}),
    ([r"P0\.1", "P1dB", "Psat", "PAE", "효율", "압축", "compression", "포화", "power ?sweep", "전력 ?스윕", "파워 ?스윕"],
     {"pa": "amp_power_sweep", "lna": "amp_power_sweep", None: "ctrl_linearity"}),
    (["군지연", "group delay"], {None: "filter_group_delay"}),
    (["스위칭 ?시간", "switching time", r"\btON\b", "settling", "세틀링"], {None: "sw_switching_time"}),
    (["위상 ?곡선", "제어 ?전압", "phase vs", "위상 ?범위", "phase curve", "phase range", "control voltage"], {"phase_shifter": "ps_analog", "attenuator": "att_vva", None: "ps_analog"}),
    (["감쇠 ?곡선", "attenuation curve", "VVA curve"], {None: "att_vva"}),
    (["위상 ?상태", "phase.?states?", "RMS 위상", "RMS phase", "위상 ?오차", "phase error", "전 ?상태", "상태별", "all states"], {"attenuator": "att_states", None: "ps_states"}),
    (["감쇠 ?상태", "스텝 ?오차", "상태 ?오차", "감쇠량", "attenuation.?states?", "step error", "state error"], {None: "att_states"}),
    (["불균형", "unbalance"], {None: "div_sparams"}),
    (["격리", "isolation", "아이솔레이션", "삽입 ?손실", "insertion loss", r"\bIL\b", "저지", "rejection", "S.?파라미터", "s.?param",
      "소신호", "안정도", "stability", "이득", r"\bgain\b", "S11", "VSWR", "반사"],
     {"pa": "amp_sparams", "lna": "amp_sparams", "filter": "filter_sparams", "switch": "sw_sparams", "divider": "div_sparams",
      "attenuator": "att_states", "phase_shifter": "ps_states", None: "amp_sparams"}),
    (["전류", "바이어스", "current", r"\bbias\b", r"\bIdq\b"], {None: "dc_bias"}),
]
NUM = r"(-?\d+(?:\.\d+)?)"


def unknown_pn(text):
    """Tokens that look like a P/N (e.g. PA-F, or letters + digits, 5+ chars) but are not in the part list."""
    for t in re.findall(GENERIC_PN, text, re.I):
        if t.upper() not in load_parts():
            return t.upper()
    for t in re.findall(r"\b[A-Za-z]{2,}[A-Za-z0-9\-\+]*\d[A-Za-z0-9\-\+]*\b", text):
        if len(t) >= 5 and not re.match(r"^(GHz|MHz|dBm|P1dB|OIP3|IIP3|IMD3|ACLR|S11|S21|VSWR|QAM\d+|SN\d+|LOT\d*)$", t, re.I) \
                and find_part(t) is None:
            return t
    return None


GENERIC_PN = r"\b(?:PA|LNA|FLT|PS|SW|ATT|DIV)-[A-Z]\b"  # anonymized part names, e.g. PA-A, LNA-C, DIV-E


def find_part(text):
    parts = load_parts()
    for t in re.findall(GENERIC_PN, text, re.I):
        if t.upper() in parts:
            return t.upper()
    norm = lambda x: re.sub(r"[^A-Z0-9]", "", x.upper())
    toks = [norm(t) for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-\+]{3,}", text)]
    best = None
    for pn in parts:
        n = norm(pn)
        for t in toks:
            if len(t) >= 5 and (n == t or n.startswith(t) or t.startswith(n)):
                if best is None or len(n) > len(norm(best)):
                    best = pn
    return best


def find_cat(text):
    for c, ws in CAT_WORDS.items():
        if any(re.search(w, text, re.I) for w in ws):
            return c
    return None


def _hz(v, u):
    return float(v) * (1e9 if u.lower() == "ghz" else 1e6 if u.lower() == "mhz" else 1e3)


def extract(text: str) -> dict:
    raw = {}
    rng = re.search(NUM + r"\s*(GHz|MHz)?\s*(?:~|–|에서|부터|to|-)\s*" + NUM + r"\s*(GHz|MHz)", text, re.I)
    if rng:
        u2 = rng.group(4)
        raw["f_start"], raw["f_stop"] = _hz(rng.group(1), rng.group(2) or u2), _hz(rng.group(3), u2)
    else:
        fs = re.findall(NUM + r"\s*(GHz|MHz)", text, re.I)
        if fs:
            raw["freq"] = _hz(*fs[0])
    pr = re.search(r"(?:입력|Pin|입력 ?전력)?\s*" + NUM + r"\s*dBm\s*(?:에서|부터|~|–|to)\s*" + NUM + r"\s*dBm", text, re.I) \
        or re.search(r"from\s+" + NUM + r"\s*(?:dBm)?\s*to\s*" + NUM + r"\s*dBm", text, re.I)
    if pr:
        raw["pin_start"], raw["pin_stop"] = float(pr.group(1)), float(pr.group(2))
    else:
        p1 = re.search(NUM + r"\s*dBm", text, re.I)
        if p1:
            raw["pin"] = float(p1.group(1))
    st = re.search(NUM + r"\s*dB\s*(?:단위|간격|스텝|step|씩)", text, re.I)
    if st:
        raw["step"] = float(st.group(1))
    sp = re.search(r"(?:톤 ?)?간격\s*" + NUM + r"\s*(MHz|kHz)", text, re.I)
    if sp:
        raw["spacing"] = _hz(sp.group(1), sp.group(2))
    v = re.search(r"(?:VDD|Vdd|VD|드레인)\s*=?\s*" + NUM + r"\s*V(?![A-Za-z])", text) or re.search(NUM + r"\s*V(?![A-Za-z])", text)
    if v:
        raw["vdd"] = float(v.group(1))
    temps = re.findall(NUM + r"\s*(?:°C|℃|도\b)", text)
    sl = re.search(r"(-?\d+(?:\.\d+)?(?:\s*[/,]\s*-?\d+(?:\.\d+)?)+)\s*(?:°C|℃|도)", text)
    if sl:
        temps = re.split(r"\s*[/,]\s*", sl.group(1))
    if len(temps) >= 2:
        raw["temps"] = [float(t) for t in temps]
    n = re.search(r"(\d+)\s*개", text) or re.search(r"(\d+)\s*(?:units|pcs|parts|x)\b", text, re.I) \
        or re.search(r"\b(?:lot of|n\s*=)\s*(\d+)", text, re.I)
    if n:
        raw["n"] = int(n.group(1))
    req = {}
    for key, pat in (("gain_db", r"이득\s*" + NUM + r"\s*dB\s*(이상|이하)"), ("nf_db", r"(?:NF|잡음 ?지수)\s*" + NUM + r"\s*dB\s*(이상|이하)"),
                     ("op1db_dbm", r"P1dB\s*" + NUM + r"\s*dBm\s*(이상|이하)"), ("oip3_dbm", r"OIP3\s*" + NUM + r"\s*dBm\s*(이상|이하)"),
                     ("psat_dbm", r"Psat\s*" + NUM + r"\s*dBm\s*(이상|이하)"), ("il_db", r"(?:IL|삽입 ?손실)\s*" + NUM + r"\s*dB\s*(이상|이하)"),
                     ("iso_db", r"격리\s*" + NUM + r"\s*dB\s*(이상|이하)")):
        m = re.search(pat, text, re.I)
        if m:
            req[key] = [">=" if m.group(2) == "이상" else "<=", float(m.group(1))]
    for key, words in (("gain_db", "gain"), ("nf_db", "NF|noise figure"), ("op1db_dbm", "P1dB"), ("oip3_dbm", "OIP3"),
                       ("psat_dbm", "Psat"), ("il_db", "IL|insertion loss"), ("iso_db", "isolation")):  # English: "gain >= 15 dB"
        m = re.search(rf"(?:{words})\s*(>=|≥|<=|≤|at least|at most)\s*" + NUM, text, re.I)
        if m and key not in req:
            req[key] = [">=" if m.group(1).lower() in (">=", "≥", "at least") else "<=", float(m.group(2))]
    if req:
        raw["req"] = req
    return raw


def map_params(routine: str, raw: dict) -> dict:
    """Map only values the user stated to routine parameters (no guessing; gaps are proposed on the plan sheet)."""
    out = {}
    fr = raw.get("freq")
    if routine in ("amp_sparams", "sparams", "sw_sparams", "div_sparams", "filter_sparams", "filter_group_delay", "amp_nf", "ps_states",
                   "att_states", "amp_freq_sweep", "cal_vna"):
        if "f_start" in raw:
            out["start"], out["stop"] = raw["f_start"], raw["f_stop"]
        elif fr is not None and routine in ("amp_nf", "ps_states", "att_states"):
            out["start"] = out["stop"] = fr
            out["points"] = 1
    else:
        if fr is not None:
            out["freq"] = fr
        elif "f_start" in raw:
            out["freq"] = (raw["f_start"] + raw["f_stop"]) / 2
    if routine in ("amp_power_sweep", "amp_imd3", "amp_evm_aclr", "ctrl_linearity", "amp_amam_ampm"):
        a, b = ("p_start", "p_stop") if routine == "amp_amam_ampm" else ("pin_start", "pin_stop")
        if "pin_start" in raw:
            out[a], out[b] = raw["pin_start"], raw["pin_stop"]
        if "step" in raw:
            out["step"] = raw["step"]
    if routine in ("amp_harmonics", "amp_loadpull", "sw_switching_time") and "pin" in raw:
        out["pin"] = raw["pin"]
    if routine == "amp_freq_sweep" and "pin" in raw:
        out["pin_sat"] = raw["pin"]
    if routine == "amp_imd3" and "spacing" in raw:
        out["spacing"] = raw["spacing"]
    if routine in ("amp_sparams", "amp_nf", "amp_power_sweep", "amp_imd3", "amp_evm_aclr", "amp_harmonics", "amp_loadpull",
                   "amp_freq_sweep", "amp_amam_ampm", "amp_noise_params", "dc_bias") and "vdd" in raw:
        out["vdd"] = raw["vdd"]
    return out


def parse_command(text: str, mounted: str | None = None, pending: str | None = None) -> dict:
    t = text.strip()
    raw = extract(t)
    pn = find_part(t)
    cat = find_cat(t)
    explicit_cat = cat
    bad = unknown_pn(t) if pn is None else None
    if bad:
        return {"action": "unknown_part", "token": bad, "cat": cat}
    if pn is None and cat is None:
        pn = mounted
    from ..parts import get_part
    if pn:
        cat = get_part(pn).category
    if pending and reply_kind(t) != "other":
        return {"action": "confirm" if reply_kind(t) == "approve" else "declined", "plan_id": pending}
    if re.search(r"(뭘|무엇을|어떤) ?측정|측정 ?가능|카탈로그|capabilit|what can", t, re.I):
        return {"action": "capabilities", "cat": explicit_cat or (cat if find_part(t) else None)}
    if re.search(r"벤치 ?상태|장비 ?상태|\bstatus\b", t, re.I):
        return {"action": "status"}
    if re.search(r"리포트|보고서|report", t, re.I) and not re.search(r"측정|해줘.*리포트", t):
        return {"action": "report"}
    if re.search(r"로트|수율|양산|lot|yield", t, re.I) and pn:
        return {"action": "lot", "pn": pn, "cat": cat, "raw": raw}
    if re.search(r"추천|골라|찾아|recommend", t, re.I) and cat:
        return {"action": "recommend", "cat": cat, "raw": raw}
    if re.search(r"비교|순위|랭킹|compare|rank", t, re.I):
        pns = [p for p in load_parts() if find_part(p) and re.sub(r"[^A-Z0-9]", "", p.upper())[:6] in re.sub(r"[^A-Z0-9]", "", t.upper())]
        return {"action": "compare", "cat": cat, "pns": pns if len(pns) >= 2 else None}
    if (re.search(r"(어떤|무슨|목록|리스트|list).*(부품|PA|LNA|필터|스위치|감쇠기|디바이더|위상)|(부품|PA|LNA|필터|스위치|감쇠기|디바이더|위상 ?변위기).*(있어|목록|뭐)", t, re.I)
            or re.search(r"\b(which|what|list|show)\b.*\b(parts?|PAs?|LNAs?|filters?|switch(es)?|attenuators?|dividers?|phase shifters?)\b", t, re.I)) and not pn:
        return {"action": "list_parts", "cat": cat}
    if pn is None:
        return {"action": "need_part", "cat": cat}
    full = re.search(r"전부|전체|모두|모든|full|풀 ?측정|다 ?측정|TX ?성능|RX ?성능|특성 ?전부|\ball\b|everything|entire", t, re.I)
    if full:
        opts = []
        for w, o in (("로드 ?풀|load.?pull", "loadpull"), ("온도|temperature", "temperature"), ("잡음 ?파라미터|소스 ?풀", "noise_params"),
                     ("선형성|linearity|IIP3|P0\\.1", "linearity"), (r"\bNF\b|잡음 ?지수", "nf")):
            if re.search(w, t, re.I):
                opts.append(o)
        return {"action": "plan", "pn": pn, "cat": cat, "options": opts, "raw": raw}
    routine = None
    for pats, m in ROUTINE_RULES:
        if any(re.search(p, t, re.I) for p in pats):
            routine = m.get(cat, m.get(None))
            break
    if routine is None and re.search(r"사양|데이터 ?시트|스펙|정보|spec", t, re.I):
        return {"action": "part_info", "pn": pn}
    if routine is None and find_part(t) is None and explicit_cat is None and not re.search(
            r"측정|시험|테스트|해줘|measure|test|check|run|characteri[sz]|sweep|plan", t, re.I):
        return {"action": "unclear"}
    if routine is None:
        return {"action": "plan", "pn": pn, "cat": cat, "options": [], "raw": raw}
    if "temps" in raw:
        return {"action": "measure", "pn": pn, "routine": "temp_sweep",
                "params": {"temps": raw["temps"], "target": routine, "target_params": map_params(routine, raw)}}
    return {"action": "measure", "pn": pn, "routine": routine, "params": map_params(routine, raw),
            "report": bool(re.search(r"리포트|보고서|report", t, re.I))}


def sheet_text(plan: dict) -> str:
    lines = [f"**Plan sheet {plan['plan_id']}** — {plan['part']} · {plan['title']}"]
    for s in plan["steps"]:
        lines.append(f"{s['no']}. {s['title']} (`{s['routine']}`)")
        if s["key_conditions"]:
            lines.append("   - conditions: " + "; ".join(s["key_conditions"]))
        if s["equipment"]:
            lines.append("   - bench setup (auto): " + s["equipment"])
    if plan["gaps"]:
        lines.append(f"\nThe {len(plan['gaps'])} values marked '(proposed)' were not in your request and come from the part datasheet.")
    lines.append("Proceed with this plan? (reply 'proceed', or tell me what to change)")
    return "\n".join(lines)


class MockLLM:
    """Rule-based stand-in LLM. Uses the same tool-call protocol as Gemini to check the agent loop, tools, guardrails and confirm-first policy offline."""

    def start(self, system_prompt, tool_specs):
        self.pending = None
        self.mounted = None
        self.cmd = None
        self.after = []
        self.last_results = []

    def user(self, text) -> Turn:
        c = self.cmd = parse_command(text, self.mounted, self.pending)
        self.last_results, self.after = [], []
        a = c["action"]
        if a == "confirm":
            return Turn("", [ToolCall("run_plan", {"plan_id": c["plan_id"], "confirmed": True, "note": text})])
        self.pending = None
        if a == "declined":
            return Turn("Not run. Nothing was measured. Tell me what to change, or ask for a different measurement.")
        if a == "capabilities":
            return Turn("", [ToolCall("list_capabilities", {"category": c["cat"]} if c["cat"] else {})])
        if a == "status":
            return Turn("", [ToolCall("bench_status", {})])
        if a == "report":
            return Turn("", [ToolCall("make_report", {})])
        if a == "list_parts":
            return Turn("", [ToolCall("list_parts", {"category": c["cat"]} if c["cat"] else {})])
        if a == "compare":
            return Turn("", [ToolCall("compare_parts", {"pns": c["pns"]} if c["pns"] else {"category": c["cat"] or "pa"})])
        if a == "recommend":
            r = c["raw"]
            if "f_start" not in r and "freq" not in r:
                return Turn("A frequency range is needed for a recommendation, e.g. 'Recommend an LNA for 2–3 GHz, gain >= 15 dB, NF <= 1.5 dB'.")
            lo, hi = (r["f_start"], r["f_stop"]) if "f_start" in r else (r["freq"], r["freq"])
            return Turn("", [ToolCall("recommend_parts", {"category": c["cat"], "f_lo_hz": lo, "f_hi_hz": hi,
                                                          "requirements_json": json.dumps(r.get("req", {})), "verify": True})])
        if a == "lot":
            n = c["raw"].get("n")
            if not n:
                return Turn("Tell me how many units (n) to measure, e.g. 'PA-A lot of 30 units yield'.")
            routine, metrics = {"pa": ("amp_power_sweep", ["gain_ss_dB", "OP1dB_dBm"]), "lna": ("amp_nf", ["NF_max_dB", "gain_dB@spec_mid"]),
                                "filter": ("filter_sparams", ["IL_worst_passband_dB"]), "switch": ("sw_sparams", ["IL_worst_dB", "ISO_worst_dB"]),
                                "divider": ("div_sparams", ["IL_above_split_worst_dB", "amp_unbal_max_dB"]),
                                "phase_shifter": ("ps_states", ["RMS_phase_err_deg_max"]), "attenuator": ("sparams", ["S21_min_dB"])}[c["cat"]]
            self.mounted = c["pn"]
            return Turn("", [ToolCall("lot_test", {"pn": c["pn"], "n": n, "routine": routine, "metrics": metrics})])
        if a == "unknown_part":
            return Turn(f"'{c['token']}' is not one of the 35 parts. Check the P/N, or ask 'Which {CATEGORIES.get(c['cat'], 'parts') if c['cat'] else 'parts'} do you have?' to see the list.")
        if a == "need_part":
            return Turn("Tell me which part (P/N) to measure. Ask 'Which PAs do you have?' to see the list.")
        if a == "unclear":
            return Turn("I did not understand that request. Name a part and a measurement, e.g. 'Measure PA-C P1dB at 10 GHz', "
                        "or ask 'What can you measure?'.")
        if a == "part_info":
            return Turn("", [ToolCall("part_info", {"pn": c["pn"]})])
        self.mounted = c["pn"]
        if a == "plan":
            return Turn("", [ToolCall("propose_plan", {"pn": c["pn"], "options": c["options"]})])
        if c.get("report"):
            self.after.append("report")
        return Turn("", [ToolCall("run_measurement", {"pn": c["pn"], "routine": c["routine"], "params_json": json.dumps(c["params"])})])

    def tool_results(self, results) -> Turn:
        self.last_results.extend(results)
        call, res = results[-1]
        if "error" in res:
            kind = res.get("error_type")
            head = {"safety": "⚠ A safety guardrail blocked the measurement.", "usage": "The request cannot be processed with these conditions.",
                    "instrument": "An instrument error occurred."}.get(kind, "An error occurred.")
            return Turn(f"{head}\n- reason: {res['error']}\n- action: change the conditions to within the allowed range and ask again.")
        if res.get("status") in ("needs_confirmation", "plan_proposed", "plan_updated"):
            self.pending = res["plan"]["plan_id"]
            head = ""
            if res["status"] == "needs_confirmation":
                head = "\n".join(res.get("issues", [])) + "\n" if res.get("issues") else "Not run: the request is missing key conditions.\n"
            return Turn(head + sheet_text(res["plan"]))
        if call.name == "run_measurement" and res.get("status") == "done" and self.after:
            self.after.pop(0)
            return Turn("", [ToolCall("make_report", {"result_ids": [res["result_id"]]})])
        return Turn(self._summarize())

    def _summarize(self):
        L = []
        for call, res in self.last_results:
            n = call.name
            if n == "list_capabilities":
                L.append(res.get("catalog", ""))
            elif n == "list_parts":
                for c, v in res["categories"].items():
                    L.append(f"■ {v['label']}")
                    L += [f"  · {p['pn']} ({p['mfr']}) {p['band']} — {p['key_specs']}" for p in v["parts"]]
            elif n == "part_info":
                L.append(f"**{res['pn']}** ({res['mfr']}) {res['title']} · {res['band']}")
                for k, v in res["specs"].items():
                    L.append(f"- {k}: " + ", ".join(f"{a} {b}" for a, b in v.items() if a in ("min", "typ", "max", "note")))
                L.append(f"- spec source: {res['ds_rev']} (anonymized virtual part)")
                if res["assumed"]:
                    L.append(f"- assumed: {', '.join(res['assumed'])}")
            elif n == "run_measurement" and res.get("status") == "done":
                L.append(f"**{res['title']}** — {res['part']} (result #{res['result_id']}, virtual {res['virtual_time_s']} s)")
                L += [f"- {k}: {v}" for k, v in res["metrics"].items() if k != "table"]
                for v in res.get("datasheet_check", []):
                    L.append(f"- datasheet {v['key']}: {v['verdict']} ({v['spec']}; measured {v['measured']}) {v.get('detail', '')}")
                L += [f"- note: {w}" for w in res.get("warnings", [])]
            elif n == "run_plan":
                vs = res["verdict_summary"]
                L.append(f"**Plan run {('stopped' if res['stopped'] else 'done')}** — {len(res['results'])} results, "
                         f"datasheet verdicts PASS {vs['PASS']} · FAIL {vs['FAIL']} · REF {vs['REF']}")
                for r in res["results"]:
                    L.append(f"- #{r['result_id']} {r['routine']}: " + ", ".join(f"{k} {v}" for k, v in list(r["metrics"].items())[:4]))
                for a, b in res["failures"]:
                    L.append(f"- failed (logged, run continued): {a} — {b}")
                if res["stopped"]:
                    L.append(f"- ⚠ stopped after {res['stopped']['after']} — {res['stopped']['reason']}. Check the cause and tell me whether to resume.")
                L.append(f"- integrated report: {res['report']}")
            elif n == "compare_parts":
                L.append(f"**{res['category']} comparison (datasheet)**")
                for r in res["table"]:
                    L.append("- " + ", ".join(f"{k} {v}" for k, v in r.items() if v is not None))
                L.append("Ranking: " + "; ".join(f"{k}: {' > '.join(v)}" for k, v in res["ranking"].items()))
                L.append(res["note"])
            elif n == "recommend_parts":
                L.append(f"**Recommendation ({res['category']}, {res['band_GHz'][0]}–{res['band_GHz'][1]} GHz)**")
                for c in res["candidates"]:
                    L.append(f"- {c['pn']} ({c['mfr']}): " + "; ".join(c["detail"]))
                for v in res.get("verification", []):
                    L.append(f"- measured check {v['pn']}: {v.get('measured')} -> {'meets requirements' if v.get('all_ok') else 'does not meet / check'}")
                if not res["candidates"]:
                    L.append("- No part meets the requirements. Reasons: " + "; ".join(f"{r['pn']}: {', '.join(r['reject'])}" for r in res["rejected"]))
            elif n == "lot_test":
                L.append(f"**Lot test {res['pn']} × {res['measured']}** — " + (f"yield {res['yield_pct']:.1f} %" if res.get('yield_pct') is not None else "no limits -> distribution only"))
                for m, st in res["stats"].items():
                    L.append(f"- {m}: μ {st['mean']:.3f}, σ {st['std']:.3f}, range {st['min']:.3f}–{st['max']:.3f}" + (f", Cpk {st['Cpk']:.2f}" if st["Cpk"] is not None else ""))
                if res["pareto"]:
                    L.append("- failure Pareto: " + ", ".join(f"{a} {b}" for a, b in res["pareto"]))
            elif n == "make_report":
                L.append(f"- report: {res.get('report')}")
            elif n == "bench_status":
                L.append("Bench status:\n" + json.dumps(res, ensure_ascii=False, indent=1))
        return "\n".join(L) if L else "Done."
