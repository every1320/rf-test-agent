"""Command-line interface.

  python -m rfagent.cli parts [--category pa]                    (list the 35 parts)
  python -m rfagent.cli catalog [--category pa] [--detail] [--export catalog.yaml]
  python -m rfagent.cli run PA-A amp_power_sweep freq=2.14e9 pin_start=-30 pin_stop=0 step=0.5 [--report]
  python -m rfagent.cli plan PA-C [--options loadpull temperature] [--yes]   (plan sheet -> confirm -> run)
  python -m rfagent.cli agent [--llm mock|gemini] [--model gemini-3.5-flash-lite]
  python -m rfagent.cli demo                 (mock-agent demo scenario + report)
  python -m rfagent.cli eval [--llm gemini]  (evaluate 27 natural-language commands)
  python -m rfagent.cli validate             (measured vs model truth)
  python -m rfagent.cli gui                  (launch the Streamlit GUI)
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from pathlib import Path


def _val(s):
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError):
        return s


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rfagent", description="LLM agent for RF measurement automation (virtual bench)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("parts", help="list parts")
    pp.add_argument("--category")
    c = sub.add_parser("catalog", help="show parts, routines and parameters")
    c.add_argument("--category")
    c.add_argument("--detail", action="store_true")
    c.add_argument("--export", metavar="PATH")
    r = sub.add_parser("run", help="run one routine directly (e.g. run PA-A amp_power_sweep freq=2.14e9 ...)")
    r.add_argument("pn")
    r.add_argument("routine")
    r.add_argument("params", nargs="*")
    r.add_argument("--serial", default="SN0001")
    r.add_argument("--report", action="store_true")
    pl = sub.add_parser("plan", help="test plan: show plan sheet -> confirm -> run")
    pl.add_argument("pn")
    pl.add_argument("--serial", default="SN0001")
    pl.add_argument("--options", nargs="*", default=[])
    pl.add_argument("--yes", action="store_true", help="run without asking for confirmation")
    sub.add_parser("validate")
    for name in ("agent", "eval"):
        a = sub.add_parser(name)
        a.add_argument("--llm", default="mock", choices=("mock", "gemini"))
        a.add_argument("--model")
        a.add_argument("--delay", type=float, default=0.0, help="eval: pause between commands (free-tier rate limit)")
        a.add_argument("--lang", default="en", choices=("en", "ko"), help="eval: English (default) or Korean command set")
    sub.add_parser("demo")
    sub.add_parser("gui")
    args = ap.parse_args(argv)

    if args.cmd == "parts":
        from .agent.tools import ToolBox
        from .ui.en import CAT_EN, tr
        out = ToolBox().t_list_parts(args.category)
        for c, v in out["categories"].items():
            print(f"■ {CAT_EN.get(c, v['label'])}")
            for p in v["parts"]:
                print(f"  · {p['pn']:7s} {p['band']:14s} {tr(p['key_specs'])}")
    elif args.cmd == "catalog":
        from .catalog import build_catalog, export_yaml, render_text
        if args.export:
            print("saved", export_yaml(args.export))
        print(render_text(build_catalog(), args.category, args.detail))
    elif args.cmd == "run":
        from .agent.tools import ToolBox
        tb = ToolBox()
        kw = dict(p.split("=", 1) for p in args.params)
        res = tb.call("run_measurement", {"pn": args.pn, "serial": args.serial, "routine": args.routine,
                                          "params_json": json.dumps({k: _val(v) for k, v in kw.items()})})
        if res.get("status") == "needs_confirmation":
            from .ui.en import sheet_md
            print("\n".join(res.get("issues", [])))
            print(sheet_md(res["plan"]))
            if input("\nProceed? [y/N] ").strip().lower() == "y":
                res = tb.call("run_plan", {"plan_id": res["plan"]["plan_id"], "confirmed": True, "note": "CLI y"})
        print(json.dumps(res, ensure_ascii=False, indent=1))
        if args.report and res.get("status") == "done" and "report" not in res:
            print(tb.call("make_report", {}))
    elif args.cmd == "plan":
        from .agent.tools import ToolBox
        from .ui.en import sheet_md
        tb = ToolBox()
        res = tb.call("propose_plan", {"pn": args.pn, "serial": args.serial, "options": args.options})
        print(sheet_md(res["plan"]))
        if args.yes or input("\nProceed? [y/N] ").strip().lower() == "y":
            out = tb.call("run_plan", {"plan_id": res["plan"]["plan_id"], "confirmed": True, "note": "CLI confirm"})
            print(json.dumps({k: out[k] for k in ("status", "verdict_summary", "failures", "stopped", "report")}, ensure_ascii=False, indent=1))
    elif args.cmd == "validate":
        from .validate import run_validation
        rows = run_validation()
        print(f"{sum(r['pass'] for r in rows)}/{len(rows)} pass → validation/validation.md")
    elif args.cmd == "agent":
        from .agent.core import Agent, make_llm
        ag = Agent(make_llm(args.llm, args.model))
        print("RF Test Agent — ask for a measurement in plain language (English or Korean). e.g. 'Which PAs do you have?', 'Check all TX performance of PA-C'.  Quit: q")
        while True:
            try:
                q = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if q.lower() in ("q", "quit", "exit"):
                break
            if not q:
                continue
            rep = ag.ask(q, on_event=lambda k, x: print(f"  · tool call: {x.name}({json.dumps(x.args, ensure_ascii=False)[:160]})") if k == "call" else None)
            print("\n" + rep.text)
    elif args.cmd == "eval":
        from .agent.evaluate import run_eval
        try:
            run_eval(args.llm, args.model, delay=args.delay, lang=args.lang)
        except RuntimeError as e:
            print(e)
            return 1
    elif args.cmd == "demo":
        from .agent.core import Agent
        ag = Agent()
        for q in ["Which PAs do you have?", "PA-A CW power sweep at 2.14 GHz from -30 to 0 dBm in 0.5 dB steps",
                  "Check all TX performance of PA-C", "proceed", "Recommend an LNA for 2 to 3 GHz with gain >= 15 dB and NF <= 1.5 dB",
                  "Show the lot yield for 20 units of LNA-B", "PA-A power sweep at 2.14 GHz from 0 to 20 dBm in 1 dB steps"]:
            print(f"\n> {q}")
            print(ag.ask(q).text[:2000])
    elif args.cmd == "gui":
        app = Path(__file__).parent / "ui" / "app.py"
        subprocess.run([sys.executable, "-m", "streamlit", "run", str(app), "--server.address", "localhost",
                        "--browser.gatherUsageStats", "false"])


if __name__ == "__main__":
    main()
