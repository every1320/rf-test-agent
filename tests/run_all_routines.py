"""Run every applicable routine on all 35 parts with part-based proposals and check for exceptions or damage (virtual bench).
python tests/run_all_routines.py  -> prints a table, exit code 1 on failure
"""
import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))  # allow "python tests/<script>.py" from the repo root
import sys
import time

from rfagent.measure import plans, routines  # noqa: F401
from rfagent.measure.context import ROUTINES, Ctx
from rfagent.measure.station import Station
from rfagent.parts import load_parts

SKIP = {"temp_sweep", "set_temperature", "cal_vna", "cal_power_path", "spectrum"}


def main():
    ctx = Ctx(Station({"timeout_prob": 0.002}))
    bad, n = [], 0
    t0 = time.time()
    for pn, part in load_parts().items():
        ctx.mount(pn, "ALL-01")
        for r in ROUTINES:
            if r in SKIP or not plans._applicable(r, part):
                continue
            n += 1
            try:
                res = ctx.run(r)
                v = {k: sum(1 for x in res.verdicts if x["verdict"] == k) for k in ("PASS", "FAIL", "REF")}
                print(f"OK   {pn:16s} {r:18s} PASS {v['PASS']} FAIL {v['FAIL']} REF {v['REF']}")
            except Exception as e:
                bad.append((pn, r, f"{type(e).__name__}: {e}"))
                print(f"ERR  {pn:16s} {r:18s} {type(e).__name__}: {str(e)[:120]}")
        if ctx.st.bench.socket.damaged:
            bad.append((pn, "-", "DUT damaged: " + ctx.st.bench.socket.damage_reason))
        ctx.all_supplies_off()
    inst = [k for k, i in ctx.st.bench.instruments.items() if getattr(i, "damaged", False) is True]
    print(f"\n{n} runs, {len(bad)} errors, instrument damage {inst}, wall {time.time() - t0:.0f} s, virtual {ctx.st.now() / 3600:.1f} h")
    return 1 if bad or inst else 0


if __name__ == "__main__":
    sys.exit(main())
