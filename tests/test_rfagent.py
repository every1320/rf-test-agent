"""Unit and integration tests (virtual bench, offline)."""
import json

import numpy as np
import pytest

from rfagent.agent.consent import reply_kind
from rfagent.agent.core import Agent
from rfagent.agent.tools import ToolBox
from rfagent.measure import plans, routines  # noqa: F401
from rfagent.measure.analysis import compare_parts, lot_test, recommend_parts
from rfagent.measure.context import ROUTINES, Ctx, MeasurementError
from rfagent.measure.safety import SafetyError
from rfagent.measure.spec import judge
from rfagent.measure.station import Station
from rfagent.parts import CATEGORIES, get_part, load_parts, parts_by_category
from rfagent.sim.bench import Bench, deembed, embed
from rfagent.sim.core import SimResourceManager
from rfagent.sim.dut import make_dut


@pytest.fixture
def ctx():
    return Ctx(Station({"timeout_prob": 0.0}))


# ------------------------------------------------------------ part profiles
def test_35_parts_7_categories():
    parts = load_parts()
    assert len(parts) == 35
    for c in CATEGORIES:
        assert len(parts_by_category(c)) == 5


def test_profiles_have_source_and_numbers():
    for p in load_parts().values():
        assert p.ds_rev and p.mfr == "Virtual"
        assert isinstance(p.band[0], float) and p.band[1] > p.band[0]
        assert p.band[0] >= 10e6 * 0.99 and p.band[1] <= 40e9
        if p.category in ("pa", "lna"):
            assert p.band[0] >= 0.4e9
        for k, s in p.specs.items():
            for w in ("min", "typ", "max"):
                if w in s:
                    assert isinstance(s[w], (int, float, list)), (p.pn, k)


def test_get_part_fuzzy():
    assert get_part("lna-a").pn == "LNA-A"
    assert get_part("pa d").pn == "PA-D"
    with pytest.raises(KeyError):
        get_part("PA-F")


def test_serial_variation_and_nominal():
    a, b = make_dut("PA-A", "SN0001"), make_dut("PA-A", "SN0002")
    assert a.p["gain_db"] != b.p["gain_db"]
    n = make_dut("PA-A", "NOMINAL")
    assert n.p["gain_db"] == pytest.approx(get_part("PA-A").spec_value("gain_db"))
    assert make_dut("PA-A", "SN0001").p["gain_db"] == a.p["gain_db"]  # reproducible


# ------------------------------------------------------------ simulator
def test_embed_deembed_roundtrip():
    rng = np.random.default_rng(0)
    S = (rng.normal(size=(5, 4, 4)) + 1j * rng.normal(size=(5, 4, 4))) * 0.2
    E = (rng.normal(size=(5, 4, 2, 2)) + 1j * rng.normal(size=(5, 4, 2, 2))) * 0.1
    E[:, :, 0, 1] += 0.9
    E[:, :, 1, 0] += 0.9
    assert np.allclose(deembed(embed(S, E), E), S, atol=1e-9)


def test_gate_device_damaged_without_pinchoff():
    b = Bench(part="PA-D")
    psu = b.instruments["PSU"]
    psu.handle("VOLT 5.5,(@1)")
    psu.handle("OUTP ON,(@1)")
    assert b.socket.damaged


def test_hot_swap_refused():
    b = Bench(part="PA-A")
    b.instruments["PSU"].handle("VOLT 1,(@1)")
    b.instruments["PSU"].handle("OUTP ON,(@1)")
    with pytest.raises(RuntimeError):
        b.mount("LNA-B")


def test_switch_multiport_matrix():
    d = make_dut("SW-C", "NOMINAL")
    d.v["VDD"] = 5.0
    d.word = 3
    S = d.sparams_n(4e9)[0]
    assert S.shape == (9, 9)
    assert abs(S[3, 0]) > abs(S[2, 0]) * 10


def test_divider_split():
    d = make_dut("DIV-D", "NOMINAL")
    S = d.sparams_n(22e9)[0]
    tot = np.sum(np.abs(S[1:, 0]) ** 2)
    assert 0.5 < tot < 1.0  # 8-way, below 1 by the excess loss


# ------------------------------------------------------------ measurement chain
def test_amp_sparams_gain_close_to_truth(ctx):
    ctx.mount("LNA-B", "T1")
    r = ctx.run("amp_sparams", start=1e9, stop=5e9, points=21)
    d = ctx.st.bench.socket
    truth = 20 * np.log10(abs(d.sparams2(3e9)[0, 1, 0]))
    assert np.interp(3e9, r.data["f"], r.data["S21_dB"]) == pytest.approx(truth, abs=0.1)


def test_gate_tune_hits_target(ctx):
    ctx.mount("LNA-D", "T2")
    r = ctx.run("amp_bias_tune", idq_ma=105)
    assert r.metrics["Idq_mA"] == pytest.approx(105, rel=0.02)


def test_guard_blocks_overdrive_before_rf(ctx):
    ctx.mount("PA-A", "T3")
    with pytest.raises(SafetyError):
        ctx.run("amp_power_sweep", freq=2.14e9, pin_start=0, pin_stop=19, step=1)
    assert not ctx.st.bench.socket.damaged


def test_booster_and_pad_auto(ctx):
    ctx.mount("PA-C", "T4")
    r = ctx.run("amp_power_sweep", freq=10e9, pin_start=10, pin_stop=27, step=1)
    assert r.conditions["booster"] and r.conditions["pad_dB"] == 40
    assert r.metrics["Pout_max_dBm"] > 37


def test_noise_source_low_band(ctx):
    ctx.mount("LNA-A", "T5")
    r = ctx.run("amp_nf", start=0.6e9, stop=0.6e9, points=1)
    assert "346B" in r.conditions["noise_source"]
    assert r.metrics["NF_max_dB"] < 1.2


def test_four_port_switch_isolation(ctx):
    ctx.mount("SW-B", "T6")
    r = ctx.run("sw_sparams", start=5e9, stop=10e9, points=11)
    assert r.metrics["ISO_worst_dB"] > 35 and r.metrics["IL_worst_dB"] < 2


def test_switching_time_zero_span(ctx):
    ctx.mount("SW-C", "T7")
    r = ctx.run("sw_switching_time", freq=4e9)
    assert r.metrics["tON_ns"] == pytest.approx(ctx.st.bench.socket.p["ton_ns"], abs=5)


def test_wrong_category_rejected(ctx):
    ctx.mount("FLT-A", "T8")
    with pytest.raises(MeasurementError):
        ctx.run("amp_nf")


# ------------------------------------------------------------ spec judgment
def test_judge_rules():
    p = get_part("DIV-C")
    assert judge(p, "il_db", [0.5], [9e9], {"temp": 25})["verdict"] == "PASS"
    assert judge(p, "il_db", [1.5], [9e9], {"temp": 25})["verdict"] == "FAIL"
    assert judge(p, "il_db", [1.5], [5e9], {"temp": 25})["verdict"] == "REF"  # frequency condition mismatch
    assert judge(get_part("LNA-B"), "nf_db", [1.2], [3e9], {"vdd": 5.0, "temp": 25})["verdict"] == "REF"  # typ only


# ------------------------------------------------------------ plan sheets and policy
def test_plan_order_and_gaps(ctx):
    sh = plans.propose_plan(ctx, "PA-D")
    risks = [ROUTINES[s["routine"]].risk for s in sh["steps"]]
    assert risks == sorted(risks)
    assert sh["gaps"] and not sh["fully_specified"]
    assert any(s["routine"] == "amp_bias_tune" for s in sh["steps"])


def test_run_measurement_requires_confirmation():
    tb = ToolBox(Ctx(Station({"timeout_prob": 0.0})), report_dir="/tmp/rfa_test")
    out = tb.call("run_measurement", {"pn": "PA-A", "routine": "amp_power_sweep", "params_json": json.dumps({"pin_start": -30, "pin_stop": 0, "step": 0.5})})
    assert out["status"] == "needs_confirmation" and "freq" in out["missing"]
    pid = out["plan"]["plan_id"]
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": False})["status"] == "not_confirmed"
    done = tb.call("run_plan", {"plan_id": pid, "confirmed": True, "note": "proceed"})
    assert done["status"] == "done" and done["results"]


def test_agent_mock_confirm_flow():
    ag = Agent(toolbox=ToolBox(Ctx(Station({"timeout_prob": 0.0})), report_dir="/tmp/rfa_test"))
    r1 = ag.ask("Measure everything on DIV-B")
    assert "Plan sheet" in r1.text and not any(s["call"]["name"] == "run_plan" for s in r1.steps)
    r2 = ag.ask("proceed")
    assert any(s["call"]["name"] == "run_plan" for s in r2.steps) and "report" in r2.text


# ------------------------------------------------------------ analysis
def test_compare_and_recommend(ctx):
    c = compare_parts(category="switch")
    assert len(c["table"]) == 5 and c["ranking"]["IL dB"][0] == "SW-E"
    rec = recommend_parts("lna", 2e9, 3e9, {"nf_db": ("<=", 1.5)})
    assert {x["pn"] for x in rec["candidates"]} == {"LNA-A", "LNA-B"}


def test_lot_statistics(ctx):
    lot = lot_test(ctx, "ATT-E", 25, "sparams", ["S21_min_dB"], {"S21_min_dB": [-10.6, -9.4]},
                   params={"start": 1e9, "stop": 18e9, "points": 11})
    st = lot["stats"]["S21_min_dB"]
    assert lot["measured"] == 25 and st["std"] > 0 and st["Cpk"] is not None


def test_pyvisa_compatible_resource():
    b = Bench(part="LNA-B")
    rm = SimResourceManager(b)
    vna = rm.open_resource("SIM::VNA::INSTR")
    assert "N5227B" in vna.query("*IDN?")


def test_tool_layer_blocks_guessed_conditions():
    """If the LLM guesses key conditions not in the conversation the tool refuses; it runs only after the user confirms on the next turn."""
    from rfagent.agent.tools import ToolBox
    tb = ToolBox(report_dir="/tmp/rf_rep")
    tb.begin_turn("Measure LNA-E IIP3")
    args = {"pn": "LNA-E", "routine": "amp_imd3",
            "params_json": json.dumps({"freq": 27e9, "spacing": 10e6, "pin_start": -42, "pin_stop": -22})}
    r1 = tb.call("run_measurement", args)
    assert r1["status"] == "needs_confirmation"
    assert tb.call("run_measurement", args)["status"] == "needs_confirmation"  # a retry in the same turn is also refused
    assert tb.call("run_plan", {"plan_id": r1["plan"]["plan_id"], "confirmed": True})["status"] == "not_confirmed"
    tb.begin_turn("proceed")
    assert tb.call("run_measurement", args)["status"] == "done"


def test_tool_layer_runs_fully_specified_and_temp_sweep():
    from rfagent.agent.tools import ToolBox
    tb = ToolBox(report_dir="/tmp/rf_rep")
    tb.begin_turn("PA-A CW power sweep from -30 to 0 dBm in 0.5 dB steps")
    r = tb.call("run_measurement", {"pn": "PA-A", "routine": "amp_power_sweep", "params_json": json.dumps(
        {"freq": 2.14e9, "pin_start": -30, "pin_stop": 0, "step": 0.5})})
    assert r["status"] == "needs_confirmation" and any("freq" in i for i in r["issues"])  # reusing a frequency from an earlier request is blocked
    tb.reset_conversation()
    tb.begin_turn("LNA-A NF from 1 to 2 GHz at -40/25/85 °C")
    r = tb.call("run_measurement", {"pn": "LNA-A", "routine": "temp_sweep", "params_json": json.dumps(
        {"temps": [-40, 25, 85], "target": "amp_nf", "target_params": {"start": 1e9, "stop": 2e9}})})
    assert r["status"] == "done", r


def test_mock_llm_asks_instead_of_guessing_on_unclear_text():
    from rfagent.agent.llm import parse_command
    assert parse_command("asdfgh", mounted="PA-A")["action"] == "unclear"
    assert parse_command("Check all TX performance of PA-C", mounted="PA-A")["action"] == "plan"
    assert parse_command("측정해줘", mounted="PA-A")["action"] == "plan"


# ------------------------------------------------------------ consent: what the user typed decides, not the LLM
SWEEP = {"freq": 2.14e9, "pin_start": -30, "pin_stop": 0, "step": 0.5}


def _sheet_shown(first="Measure PA-A P1dB"):
    """Turn 1: the LLM guesses conditions, the tool refuses and shows a sheet."""
    tb = ToolBox(Ctx(Station({"timeout_prob": 0.0})), report_dir="/tmp/rfa_test")
    tb.begin_turn(first)
    r = tb.call("run_measurement", {"pn": "PA-A", "routine": "amp_power_sweep", "params_json": json.dumps(SWEEP)})
    assert r["status"] == "needs_confirmation"
    return tb, r["plan"]["plan_id"]


def _run(tb, params=None):
    return tb.call("run_measurement", {"pn": "PA-A", "routine": "amp_power_sweep", "params_json": json.dumps(params or {})})


@pytest.mark.parametrize("text", ["proceed", "Yes", "ok", "yes, go ahead", "Yes, please proceed.", "run it", "looks good", "Approved!", "go for it",
                                  "I confirm the plan", "run plan P003", "진행", "네", "네, 진행해주세요", "좋습니다. 진행해줘", "확인했습니다", "이대로 진행", "응 실행해"])
def test_reply_approve(text):
    assert reply_kind(text) == "approve"
    assert reply_kind(text + "\n\n[Reply in English. Translate any Korean tool output.]") == "approve"


@pytest.mark.parametrize("text", ["no", "No, stop. Do not run it", "stop", "please cancel", "don't run it yet", "Don’t proceed", "do not run it at 28 GHz", "not yet", "wait",
                                  "hold on", "아니요", "아니, 하지 마", "취소해줘", "진행하지 마세요", "잠깐만요", "중지", "ok, stop"])
def test_reply_reject(text):
    assert reply_kind(text) == "reject"


@pytest.mark.parametrize("text", ["", "What is the weather?", "is this ok?", "yes, but at 2.6 GHz", "ok but use a lower drive", "진행하면 얼마나 걸려?", "진행 상황 알려줘",
                                  "데이터시트 먼저 확인해줘", "go through the specs first", "2.6 GHz, -30 to 0 dBm, 0.5 dB steps", "sweep, start 1 GHz, stop 4 GHz",
                                  "No, use PA-B instead", "아니면 PA-B로 해줘", "Noise figure of LNA-A"])
def test_reply_other(text):
    assert reply_kind(text) == "other"


@pytest.mark.parametrize("text", ["No, stop. Do not run it", "What is the weather?", "취소", "yes, but use a lower drive"])
def test_nothing_runs_without_an_approval(text):
    """The reported bug: any next message, even 'no', used to unlock the measurement."""
    tb, pid = _sheet_shown()
    tb.begin_turn(text)
    assert _run(tb, SWEEP)["status"] in ("not_confirmed", "needs_confirmation")
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True, "note": "user confirmed"})["status"] == "not_confirmed"
    assert len(tb.ctx.results) == 0


def test_approval_runs_exactly_the_sheet_and_only_once():
    tb, pid = _sheet_shown()
    shown = tb.pending_conf[("PA-A", "amp_power_sweep")]["values"]
    tb.begin_turn("proceed")
    r = _run(tb, dict(SWEEP, freq=shown["freq"] * 1.01))
    assert r["status"] == "needs_confirmation" and "differs from the sheet" in r["issues"][0]  # swapped value after the approval
    assert len(tb.ctx.results) == 0
    tb, pid = _sheet_shown()
    shown = tb.pending_conf[("PA-A", "amp_power_sweep")]["values"]
    tb.begin_turn("proceed")
    assert _run(tb)["status"] == "done"  # conditions are taken from the sheet
    assert all(tb.ctx.results[-1].conditions[k] == pytest.approx(shown[k]) for k in ("freq", "pin_start", "pin_stop"))
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True})["status"] == "not_confirmed"  # one approval, one run
    assert _run(tb)["status"] == "needs_confirmation"
    tb, pid = _sheet_shown()
    tb.begin_turn("proceed")
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True})["status"] == "done"
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True})["status"] == "not_confirmed"
    assert _run(tb)["status"] == "needs_confirmation"
    assert len(tb.ctx.results) == 1


def test_edited_sheet_replaces_the_first_proposal():
    tb, pid = _sheet_shown()
    tb.call("edit_plan", {"plan_id": pid, "edits_json": json.dumps({"amp_power_sweep": {"freq": 2.6e9}})})  # same turn as the first sheet
    tb.begin_turn("proceed")
    assert _run(tb)["status"] == "needs_confirmation"  # would have used the superseded frequency
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True})["status"] == "done"
    assert tb.ctx.results[-1].conditions["freq"] == pytest.approx(2.6e9)


def test_extra_condition_after_the_approval_is_refused():
    tb, _ = _sheet_shown()
    tb.begin_turn("yes")
    assert _run(tb, {"stop_compression": 9.0})["status"] == "needs_confirmation"


def test_late_approval_and_edited_sheet_need_a_new_look():
    tb, pid = _sheet_shown()
    tb.begin_turn("How long will it take?")
    tb.begin_turn("yes")  # may answer something else by now
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True})["status"] == "not_confirmed"
    assert tb.call("edit_plan", {"plan_id": pid, "edits_json": json.dumps({"amp_power_sweep": {"freq": 2.6e9}})})["status"] == "plan_updated"
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True})["status"] == "not_confirmed"  # edited in this turn
    tb.begin_turn("yes")
    assert tb.call("run_plan", {"plan_id": pid, "confirmed": True})["status"] == "done"


def test_stated_values_in_the_reply_run_without_the_word_yes():
    tb, _ = _sheet_shown()
    tb.begin_turn("2.14 GHz, -30 to 0 dBm, 0.5 dB steps")
    assert _run(tb, SWEEP)["status"] == "done"


def test_guessed_temp_sweep_target_values_are_dropped():
    tb = ToolBox(Ctx(Station({"timeout_prob": 0.0})), report_dir="/tmp/rfa_test")
    tb.begin_turn("LNA-A NF at -40/25/85 °C")
    r = tb.call("run_measurement", {"pn": "LNA-A", "routine": "temp_sweep", "params_json": json.dumps(
        {"temps": [-40, 25, 85], "target": "amp_nf", "target_params": {"start": 1.1e9, "stop": 1.9e9}})})
    assert r["status"] == "needs_confirmation"
    assert not tb.pending_conf[("LNA-A", "temp_sweep")]["values"].get("target_params")


def test_lot_limits_need_an_approval():
    call = {"pn": "LNA-B", "n": 5, "routine": "amp_nf", "metrics": ["NF_max_dB"], "limits_json": json.dumps({"NF_max_dB": [None, 1.5]})}
    for text, status in (("no", "not_confirmed"), ("hmm, interesting", "needs_confirmation"), ("proceed", None)):
        tb = ToolBox(Ctx(Station({"timeout_prob": 0.0})), report_dir="/tmp/rfa_test")
        tb.begin_turn("Show the lot yield of LNA-B, five units")
        assert tb.call("lot_test", call)["status"] == "needs_confirmation"
        tb.begin_turn(text)
        r = tb.call("lot_test", call)
        assert r.get("status") == status, (text, r)
    assert r["measured"] == 5 and r["yield_pct"] is not None
    tb.begin_turn("proceed")  # limits swapped for others the user never saw
    assert tb.call("lot_test", dict(call, limits_json=json.dumps({"NF_max_dB": [None, 9.9]})))["status"] == "needs_confirmation"


def test_agent_declined_then_ui_button():
    ag = Agent(toolbox=ToolBox(Ctx(Station({"timeout_prob": 0.0})), report_dir="/tmp/rfa_test"))
    ag.ask("Measure everything on DIV-B")
    r = ag.ask("No, stop. Do not run it")
    assert not r.steps and "Not run" in r.text and not ag.tb.ctx.results
    sh = plans.propose_plan(ag.tb.ctx, "DIV-B", routines=["div_sparams"])  # card flow after a chat
    assert ag.tb.confirm_and_run(sh["plan_id"])["status"] == "done"
    assert "error" in ag.tb.call("confirm_and_run", {"plan_id": sh["plan_id"]})  # not reachable for the LLM
