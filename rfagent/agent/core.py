"""Agent loop: user command -> LLM -> repeated tool calls -> final answer."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .llm import GeminiLLM, MockLLM, Turn
from .tools import TOOL_SPECS, ToolBox

SYSTEM_PROMPT = """You are a test-automation agent that works like an RF measurement expert. Through tools you control a bench of 11 instruments and 35 datasheet-based virtual parts named PA-A…DIV-E (5 each of PA, LNA, filter, phase shifter, switch, attenuator, divider).
Goal: get the measurement the user wants in one go, without needless retries.
1. Confirm unclear conditions before running. Put only conditions the user STATED into params_json; never guess.
   If run_measurement returns status='needs_confirmation', or the request is like 'measure everything', build a plan sheet with propose_plan,
   show the whole sheet (steps, conditions, proposed values, automatic bench setup), get confirmation or edits, then call run_plan(confirmed=true, note=<user's confirmation>).
   Never call run_plan without the user's confirmation. For edits, call edit_plan and show the sheet again.
   The tools accept a confirmation only when the user's message right after the sheet is a plain approval ('proceed', 'yes', '진행').
   If the user declines, run nothing and ask what to change. If they asked something in between, answer it and show the sheet again (edit_plan with no edits).
2. A request with every key condition stated runs directly with run_measurement, without a plan sheet. The same holds for temperature lists
   (e.g. 'X NF 1-2 GHz at -40/25/85 °C' -> run_measurement(routine='temp_sweep', params_json={"temps":[-40,25,85],"target":"amp_nf","target_params":{"start":1e9,"stop":2e9}})).
   Do not carry conditions (frequency etc.) over from earlier requests. If the user set a range, do not re-measure beyond it on your own; suggest instead.
3. Never invent part numbers, routine names or parameter names. If unsure, check with list_parts / part_info / list_capabilities / describe_measurement.
   Units: frequency Hz (2.14 GHz -> 2.14e9), power dBm, voltage V, temperature °C, time s.
4. Never work around error_type='safety'; explain the reason and a safe alternative. On an anomaly during a run (run_plan status='stopped'), report the cause and wait for instructions.
5. Pass on datasheet verdicts exactly as the tool's datasheet_check gives them: PASS/FAIL only with matching conditions and a guaranteed limit, otherwise 'REF' (reference).
6. Comparison -> compare_parts; requirement-based selection -> recommend_parts (verify=true recommended); unit spread and yield -> lot_test.
7. Answer in the language of the user's message. Lead with the conclusion (key numbers and units), then conditions and warnings briefly. Use the tool numbers as given.
8. This is a virtual bench (digital twin); part behaviour is a datasheet-based model (some values assumed). Never present results as real measurements."""


@dataclass
class AgentReply:
    text: str
    steps: list = field(default_factory=list)  # [{"call": {...}, "result": {...}}]


class Agent:
    def __init__(self, llm=None, toolbox: ToolBox | None = None, max_steps: int = 14):
        self.llm = llm or MockLLM()
        self.tb = toolbox or ToolBox()
        self.max_steps = max_steps
        self.llm.start(SYSTEM_PROMPT, TOOL_SPECS)
        self.history: list[AgentReply] = []

    def reset(self):
        """Start a new conversation (bench state is kept)."""
        self.llm.start(SYSTEM_PROMPT, TOOL_SPECS)
        self.tb.reset_conversation()
        self.history = []

    def ask(self, text: str, on_event=None) -> AgentReply:
        steps = []
        self.tb.begin_turn(text)
        if text.strip() and not re.search(r"[가-힣]", text) and re.search(r"[A-Za-z]{3,}", text) and text.strip().lower() not in ("q", "ok", "yes", "go"):
            text = text + "\n\n[Reply in English. Translate any Korean tool output.]"
        elif re.search(r"[가-힣]", text):
            text = text + "\n\n[Reply in Korean. Translate any English tool output.]"
        turn: Turn = self.llm.user(text)
        for _ in range(self.max_steps):
            if not turn.calls:
                break
            results = []
            for c in turn.calls:
                if on_event:
                    on_event("call", c)
                r = self.tb.call(c.name, c.args)
                steps.append({"call": {"name": c.name, "args": c.args}, "result": r})
                if on_event:
                    on_event("result", r)
                results.append((c, r))
            turn = self.llm.tool_results(results)
        else:
            turn = Turn((turn.text or "") + "\n(Stopped: reached the tool-call step limit.)")
        reply = AgentReply(turn.text or "(no response)", steps)
        self.history.append(reply)
        return reply


def make_llm(kind: str = "mock", model: str | None = None, api_key: str | None = None):
    if kind == "gemini":
        return GeminiLLM(model=model, api_key=api_key)
    return MockLLM()
