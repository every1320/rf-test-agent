"""Unit and integration tests (virtual bench, offline)."""
import json

import numpy as np
import pytest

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
