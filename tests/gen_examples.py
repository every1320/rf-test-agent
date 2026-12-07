"""Generate examples: 4 test plans (integrated reports) + lot test + compare/recommend -> examples/"""
import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))  # allow "python tests/<script>.py" from the repo root
import json
import shutil
from pathlib import Path

from rfagent.agent.tools import ToolBox
from rfagent.measure import analysis
from rfagent.measure.context import Ctx
from rfagent.measure.station import Station


def main():
    tb = ToolBox(Ctx(Station({"timeout_prob": 0.002})), report_dir="/tmp/ex_reports")
    out = {}
    for pn, opts in [("PA-C", ["loadpull"]), ("SW-B", []), ("ATT-B", ["linearity"]), ("DIV-D", [])]:
        sh = tb.call("propose_plan", {"pn": pn, "options": opts})
        r = tb.call("run_plan", {"plan_id": sh["plan"]["plan_id"], "confirmed": True, "note": "example generation (user confirmation assumed)"})
        out[pn] = {"plan": sh["plan"], "run": {k: r[k] for k in ("status", "verdict_summary", "failures", "report")}}
        d = Path("examples") / f"report_{pn.replace('+', '')}"
        shutil.copytree(Path(r["report"]).parent, d, dirs_exist_ok=True)
        print(pn, r["status"], r["verdict_summary"], r["failures"])
    lot = analysis.lot_test(tb.ctx, "PA-A", 50, "amp_sparams", ["gain_min_dB", "S11_worst_dB"],
                            {"gain_min_dB": [29.5, None], "S11_worst_dB": [None, -11.5]},
                            params={"start": 1.8e9, "stop": 2.7e9, "points": 19})
    d = Path("examples/lot_PA-A")
    d.mkdir(parents=True, exist_ok=True)
    for i, (cap, png) in enumerate(analysis.lot_report_png(lot)):
        (d / f"lot_{i}.png").write_bytes(png)
    lot.pop("rows")
    (d / "lot.json").write_text(json.dumps(lot, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print("lot yield", lot["yield_pct"], {k: (round(v["mean"], 2), round(v["std"], 3), v["Cpk"]) for k, v in lot["stats"].items()}, lot["pareto"])
    cmp_ = analysis.compare_parts(category="pa")
    rec = analysis.recommend_parts("lna", 2e9, 3e9, {"gain_db": (">=", 15), "nf_db": ("<=", 1.5)}, True, tb.ctx)
    Path("examples/analysis.json").write_text(json.dumps({"compare_pa": cmp_, "recommend_lna": rec, "plans": out},
                                                         ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
