"""Measurement context: routine registry, part mounting, profile-based bias sequencing, routing, path/VNA calibration, spec judgment."""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from ..parts import Part, get_part
from .safety import PADS, Guard, SafetyError
from .spec import judge
from .station import Station, StationError


@dataclass
class Param:
    default: object = None
    unit: str = ""
    desc: str = ""
    lo: float | None = None
    hi: float | None = None
    choices: tuple | None = None
    key: bool = False                 # key condition the user must set (if missing, shown as a proposed value in the plan sheet)
    auto: Callable | None = None      # part -> proposed value


@dataclass
class RoutineSpec:
    name: str
    cats: tuple
    title: str
    items: list
    instruments: list
    params: dict
    func: Callable
    doc: str = ""
    risk: int = 1   # 1 small-signal, 2 medium, 3 high drive (test-plan order)

    def applies(self, part: Part | None):
        return "any" in self.cats or (part is not None and part.category in self.cats)


ROUTINES: dict[str, RoutineSpec] = {}


def routine(_name, _cats, _title, _items, _instruments, _risk=1, **params):
    cats = tuple(_cats.split("|")) if isinstance(_cats, str) else tuple(_cats)

    def deco(fn):
        ROUTINES[_name] = RoutineSpec(_name, cats, _title, _items, _instruments, params, fn, inspect.getdoc(fn) or "", _risk)
        return fn
    return deco


class MeasurementError(Exception):
    pass


def _clean(v):
    if isinstance(v, (np.floating, float)):
        return round(float(v), 4)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (list, tuple, np.ndarray)):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    return v


@dataclass
class Result:
    routine: str
    pn: str
    serial: str
    title: str
    conditions: dict
    metrics: dict
    data: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    verdicts: list = field(default_factory=list)
    sources: dict = field(default_factory=dict)
    log_span: tuple = (0, 0)
    t_start: float = 0.0
    t_end: float = 0.0
    error: str | None = None

    @property
    def dut(self):
        return self.pn

    def summary(self) -> dict:
        return {"routine": self.routine, "part": f"{self.pn} #{self.serial}", "title": self.title,
                "conditions": _clean(self.conditions), "metrics": _clean(self.metrics),
                "datasheet_check": _clean(self.verdicts), "warnings": self.warnings,
                "virtual_time_s": round(self.t_end - self.t_start, 1), **({"error": self.error} if self.error else {})}


class Ctx:
    def __init__(self, station: Station | None = None, guard: Guard | None = None):
        self.st = station or Station()
        self.guard = guard or Guard()
        self.route_state = {"A": 1, "B": 1, "C": 1, "D": 2, "E": 1, "F": 0, "G": 0, "T": 1, "H": 1}
        self.rf_on = False
        self.p_in_now = None
        self.bias_state: dict = {}
        self.warnings: list[str] = []
        self.results: list[Result] = []
        self.part: Part | None = None
        self.serial: str | None = None
        self.word = None
        self.st.cal.setdefault("power", {})
        b = getattr(self.st, "bench", None)
        if b is not None and b.mounted:
            self.part, self.serial = get_part(b.mounted[0]), b.mounted[1]

    # ------------------------------------------------------------ part
    def mount(self, pn: str, serial: str = "SN0001"):
        part = get_part(pn)
        if self.part is not None and self.part.pn == part.pn and self.serial == serial:
            return part
        self.rf_off()
        self.all_supplies_off()
        self.st.write("DUTCTRL", f'FIXT:MOUN "{part.pn}","{serial}"')
        self.st.check("DUTCTRL")
        self.part, self.serial = part, serial
        self.word = None
        return part

    def require_part(self):
        if self.part is None:
            raise MeasurementError("No part in the socket. Mount a part (P/N) first.")
        return self.part

    # ------------------------------------------------------------ run
    def resolve(self, name: str, kw: dict):
        """(args, sources). sources: user | auto (part-based proposal) | default."""
        if name not in ROUTINES:
            raise MeasurementError(f"unknown routine '{name}'. available: {sorted(ROUTINES)}")
        spec = ROUTINES[name]
        unknown = set(kw) - set(spec.params)
        if unknown:
            raise MeasurementError(f"{name}: unknown parameter(s) {sorted(unknown)}; allowed {sorted(spec.params)}")
        args, src = {}, {}
        for k, p in spec.params.items():
            if kw.get(k) is not None:
                args[k], src[k] = kw[k], "user"
            elif p.auto is not None and self.part is not None:
                args[k], src[k] = p.auto(self.part), "auto"
            else:
                args[k], src[k] = p.default, "default"
            v = args[k]
            if p.choices and v is not None and v not in p.choices:
                raise MeasurementError(f"{name}.{k}={v!r} not in {p.choices}")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if (p.lo is not None and v < p.lo) or (p.hi is not None and v > p.hi):
                    raise MeasurementError(f"{name}.{k}={v} {p.unit} out of range [{p.lo}, {p.hi}]")
        return args, src

    def run(self, name: str, **kw) -> Result:
        spec = ROUTINES.get(name)
        if spec is None:
            raise MeasurementError(f"unknown routine '{name}'. available: {sorted(ROUTINES)}")
        if "any" not in spec.cats:
            self.require_part()
            if not spec.applies(self.part):
                raise MeasurementError(f"{name} is a routine for {spec.cats} (mounted part {self.part.pn} = {self.part.category})")
        args, src = self.resolve(name, kw)
        outer = self.warnings
        self.warnings = []
        i0, t0 = len(self.st.log), self.st.now()
        try:
            out = spec.func(self, **args)
            metrics, data, cond = out[:3]
            checks = out[3] if len(out) > 3 else []
        finally:
            self.safe_state()
            mine = self.warnings
            self.warnings = outer + mine
        meas_cond = {**self.bias_cond(), "temp": self.board_temp(), **cond}
        verdicts = []
        for c in checks:
            key, vals, f = c[0], c[1], c[2]
            lim = c[3] if len(c) > 3 else None
            v = judge(self.part, key, vals, f, meas_cond, lim) if self.part else None
            if v:
                verdicts.append(v)
        r = Result(name, self.part.pn if self.part else "-", self.serial or "-", spec.title, {**args, **cond, **meas_cond},
                   metrics, data, list(mine), verdicts, src, (i0, len(self.st.log)), t0, self.st.now())
        self.results.append(r)
        return r

    def warn(self, msg):
        self.warnings.append(msg)
        self.st._log("AGENT", "!", "WARN " + msg)

    def check_band(self, freqs):
        if self.part is None:
            return
        lo, hi = self.part.band
        f = np.atleast_1d(freqs)
        if f.min() < lo * 0.999 or f.max() > hi * 1.001:
            self.warn(f"Part of the measurement range {f.min()/1e9:.3f}–{f.max()/1e9:.3f} GHz is outside the {self.part.pn} operating band "
                      f"{lo/1e9:g}–{hi/1e9:g} GHz (measured as out-of-band behaviour; excluded from spec judgment)")

    def board_temp(self):
        try:
            return float(self.st.query("DUTCTRL", "TEMP:BOAR?"))
        except Exception:
            return None

    # ------------------------------------------------------------ routing and safety state
    def route(self, **kw):
        for g, n in kw.items():
            if self.route_state.get(g) != n:
                self.st.write("SW", f"ROUT:PATH {g},{n}")
                self.route_state[g] = n
        self.st.check("SW")

    def tuner_band(self, f):
        t = 2 if float(np.max(np.atleast_1d(f))) < 6e9 else 1
        self.route(T=t)
        return t

    def rf_off(self):
        self.st.write("SG", "OUTP OFF")
        self.rf_on = False
        self.p_in_now = None

    def safe_state(self):
        try:
            self.rf_off()
            self.st.write("SG", "RAD:TTON OFF;:RAD:MOD OFF")
        except StationError:
            pass

    # ------------------------------------------------------------ bias (profile-based sequence)
    def _psu(self, cmd):
        self.st.write("PSU", cmd)

    def bias_on(self, overrides: dict | None = None):
        part = self.require_part()
        if not part.supplies:
            return {}
        target = {pin: float(s["nom"]) for pin, s in part.supplies.items()}
        target.update({k: float(v) for k, v in (overrides or {}).items() if k in target})
        if self.bias_state == target:
            return target
        self.guard.sequence_bias_change(self.rf_on, part)
        for pin, v in target.items():
            self.guard.bias(part, pin, v, part.supplies[pin].get("i_lim", 0.1))
        gate = part.gate_pin
        neg = [p for p, s in part.supplies.items() if s["nom"] < 0 and p != gate]
        pos = [p for p, s in part.supplies.items() if s["nom"] >= 0]
        if self.bias_state:  # supply change: lower the drain first (safe for gate devices)
            self.bias_off()

        def apply(pin, v):
            s = part.supplies[pin]
            ch = s["ch"]
            lim = max(abs(s.get("max", 0) or 0), abs(s.get("min", 0) or 0), abs(v)) + 0.3
            self._psu(f"VOLT:PROT {lim:.2f},(@{ch})")
            self._psu(f"CURR {s.get('i_lim', 0.1):.4f},(@{ch})")
            self._psu(f"VOLT {v:.4f},(@{ch})")
            self._psu(f"OUTP ON,(@{ch})")
            self.st.wait(0.05)
        if gate:
            g = part.supplies[gate]
            v_pinch = max(g.get("min", g["vp"] * 1.5), g["vp"] * 1.15)
            apply(gate, v_pinch)
        for pin in neg:
            apply(pin, target[pin])
        for pin in pos:
            if gate and pin == part.drain_pin:
                self.guard.gate_sequence(part, True, float(self.st.query("PSU", f"MEAS:VOLT? (@{part.supplies[gate]['ch']})")))
            apply(pin, target[pin])
        if gate:
            apply(gate, target[gate])
        self.st.wait(0.2)
        self.st.check("PSU")
        self.bias_state = target
        dp = part.drain_pin or (pos[0] if pos else None)
        if dp:
            mode = self.st.query("PSU", f"OUTP:MODE? (@{part.supplies[dp]['ch']})")
            if mode != "CV":
                raise MeasurementError(f"{part.pn} bias anomaly: {dp} CH{part.supplies[dp]['ch']} mode {mode} (current limit reached or protection tripped)")
        return target

    def bias_off(self):
        part = self.part
        if part is None or not self.bias_state:
            return
        self.guard.sequence_bias_change(self.rf_on, part)
        order = [p for p, s in part.supplies.items() if s["nom"] >= 0] + [p for p, s in part.supplies.items() if s["nom"] < 0]
        for pin in order:
            self._psu(f"OUTP OFF,(@{part.supplies[pin]['ch']})")
            self.st.wait(0.02)
        self.bias_state = {}

    def all_supplies_off(self):
        if self.part is not None and self.bias_state:
            self.bias_off()
        for ch in (1, 2, 3, 4):
            self._psu(f"OUTP OFF,(@{ch})")
        self.bias_state = {}

    def supply(self, pin=None):
        part = self.require_part()
        pin = pin or part.drain_pin or next(iter(part.supplies))
        ch = part.supplies[pin]["ch"]
        v = float(self.st.query("PSU", f"MEAS:VOLT? (@{ch})"))
        i = float(self.st.query("PSU", f"MEAS:CURR? (@{ch})"))
        return v, i

    def bias_cond(self):
        p = self.part
        if p is None or not self.bias_state:
            return {}
        out = {}
        if p.drain_pin:
            out["vdd"] = self.bias_state.get(p.drain_pin)
        for k, ck in (("VEE", "vee"), ("VR", "vr")):
            if k in self.bias_state:
                out[ck] = self.bias_state[k]
        if p.gate_pin:
            out["vgg"] = self.bias_state.get(p.gate_pin)
        return out

    # ------------------------------------------------------------ control
    def set_word(self, w: int):
        part = self.require_part()
        if self.word == w:
            return
        if part.category == "switch":
            self.guard.hot_switch(part, self.rf_on, self.p_in_now)
        self.st.write("DUTCTRL", f"CTRL:WORD {int(w)}")
        self.word = int(w)

    def set_dac(self, ch: int, v: float):
        self.guard.dac(self.require_part(), ch, v)
        self.st.write("DUTCTRL", f"CTRL:DAC{ch} {v:.4f}")

    def select_out(self, port_idx: int = 1):
        """Connect DUT output port k (1..N) to the output path."""
        part = self.require_part()
        if not (1 <= port_idx <= part.n_out):
            raise MeasurementError(f"{part.pn} output port must be 1..{part.n_out}")
        self.route(D=1, C=port_idx)

    # ------------------------------------------------------------ path calibration data
    def _cal_key(self, pad, f):
        return (pad, self.route_state["T"], self.route_state["H"], float(f))

    def _cal_lookup(self, key, f, pad):
        T, H = self.route_state["T"], self.route_state["H"]
        tbl = {k[3]: v for k, v in self.st.cal["power"].items() if k[:3] == (pad, T, H)}
        if not tbl:
            return None
        fs = np.array(sorted(tbl))
        if np.min(np.abs(fs - f)) < 1e3:
            return tbl[fs[np.argmin(np.abs(fs - f))]][key]
        if fs[0] <= f <= fs[-1]:
            i = np.searchsorted(fs, f)
            if fs[i] - fs[i - 1] <= max(1.0e9, 0.05 * f):
                a, b = tbl[fs[i - 1]][key], tbl[fs[i]][key]
                return a + (b - a) * (f - fs[i - 1]) / (fs[i] - fs[i - 1])
        return None

    def l_in(self, f, pad=None):
        return self._cal_lookup("l_in", f, self.route_state["E"] if pad is None else pad)

    def l_out(self, f, receiver, pad=None):
        return self._cal_lookup("l_out_" + receiver, f, self.route_state["E"] if pad is None else pad)

    def ensure_power_cal(self, freqs, pad):
        missing = [f for f in np.atleast_1d(freqs) if self.l_in(f, pad) is None]
        if missing:
            self.warn(f"Path-loss calibration run automatically ({len(missing)} frequencies, pad {PADS[pad][0]:g} dB"
                      f"{', booster' if self.route_state['H'] == 2 else ''})")
            power_path_cal(self, np.array(missing), pad)

    # ------------------------------------------------------------ SG
    def sg_max(self, f):
        self.st.write("SG", f"FREQ {f:.0f}")
        return float(self.st.query("SG", "POW:MAX?"))

    def plan_drive(self, f, p_dut_in_max, receiver="PM", p_avg_max=None):
        """Drive plan: choose the booster (H=2) if needed and the output pad. The setup is chosen automatically and recorded in the conditions.
        p_dut_in_max = max (peak) input for pad choice, p_avg_max = average input for the DUT protection check (same value if None)."""
        part = self.require_part()
        pad = self.guard.choose_pad(part, p_dut_in_max, receiver)
        self.guard.rf_drive(part, p_avg_max if p_avg_max is not None else p_dut_in_max, None, None, True, pad)  # check before starting
        h = 1
        fs = np.atleast_1d(f)
        if p_dut_in_max + 4.0 > min(self.sg_max(x) for x in (fs.min(), fs.max())) - 0.5:  # ~4 dB path-loss margin
            if 0.4e9 <= fs.min() and fs.max() <= 40e9:
                h = 2
            else:
                self.warn("SG max output may not reach the requested drive (outside the booster band)")
        self.route(E=pad, H=h)
        return {"pad_dB": PADS[pad][0], "booster": h == 2}

    def sg_drive(self, f, p_dut_in, receiver, mode="CW"):
        part = self.require_part()
        lin = self.l_in(f)
        lout = self.l_out(f, receiver) if receiver else None
        self.guard.rf_drive(part, p_dut_in, receiver, lout, lin is not None, self.route_state["E"])
        p_sg = p_dut_in + (lin if lin is not None else 0.0)
        pmax = self.sg_max(f)
        if p_sg > pmax:
            raise MeasurementError(f"SG setting {p_sg:.1f} dBm > max {pmax:.1f} dBm: the booster amplifier (H=2) is required")
        self.st.write("SG", f"POW {p_sg:.2f}")
        if not self.rf_on:
            self.st.write("SG", "OUTP ON")
            self.rf_on = True
        self.p_in_now = p_dut_in
        self.st.check("SG")
        return p_sg

    # ------------------------------------------------------------ VNA
    def vna_setup(self, start, stop, points, ifbw=1e3, power=-15.0, avg=1):
        s = self.st
        s.write("VNA", f"SENS:FREQ:STAR {start:.0f};:SENS:FREQ:STOP {stop:.0f};:SENS:SWE:POIN {int(points)}")
        s.write("VNA", f"SENS:BAND {ifbw:g};:SENS:AVER:COUN {int(avg)};:SOUR:POW {power:g}")
        s.check("VNA")

    def ensure_vna_cal(self, start, stop, points, ifbw=1e3, power=-15.0, nports=2):
        rs = self.route_state
        key = (round(start), round(stop), int(points), rs["E"], rs["T"], rs["C"], rs["F"], rs["G"], nports)
        if self.st.cal.get("vna") == key:
            return
        self.warn(f"VNA {nports}-port calibration: {start/1e9:.3f}–{stop/1e9:.3f} GHz, {int(points)} pts (ECal, reference plane = DUT ports)")
        self.route(A=3, B=3)
        self.st.write("TUNER", "TUN1:INIT;:TUN2:INIT")
        self.st.opc("TUNER")
        self.st.write("VNA", "SENS:CORR OFF")
        self.vna_setup(start, stop, points, ifbw, power)
        self.st.write("VNA", "SENS:CORR:COLL:ECAL:SOLT4 1,2,3,4" if nports == 4 else "SENS:CORR:COLL:ECAL:SOLT2 1,2")
        self.st.check("VNA")
        self.st.cal["vna"] = key

    def vna_sweep(self, params=("S11", "S21", "S12", "S22")):
        s = self.st
        s.write("VNA", "INIT")
        s.opc("VNA")
        out = {"f": s.query_values("VNA", "SENS:FREQ:DATA?")}
        for p in params:
            s.write("VNA", f"CALC:PAR:DEF {p}")
            v = s.query_values("VNA", "CALC:DATA? SDATA")
            out[p] = v[0::2] + 1j * v[1::2]
        s.check("VNA", ignore=())
        return out

    def vna_measure(self, start, stop, points, ifbw=1e3, power=-15.0, params=("S11", "S21", "S12", "S22"),
                    out=1, f3=0, f4=0, pad=1):
        """Measure DUT port 1 <-> output out (1..N) [+ VNA P3/P4 <-> outputs f3/f4]."""
        self.check_band([start, stop])
        nports = 4 if (f3 or f4) else 2
        self.tuner_band((start + stop) / 2)
        self.route(E=pad, D=1, C=out, F=f3, G=f4)
        self.ensure_vna_cal(start, stop, points, ifbw, power, nports)
        self.route(A=3, B=3)
        self.vna_setup(start, stop, points, ifbw, power)
        return self.vna_sweep(params)

    # ------------------------------------------------------------ SA
    def sa_tone(self, f, span=2e6, rbw=100e3):
        s = self.st
        s.write("SA", "CONF:SAN")
        s.write("SA", f"FREQ:CENT {f:.0f};:FREQ:SPAN {span:g};:BAND {rbw:g};:SWE:POIN 1001")
        s.write("SA", "INIT")
        s.opc("SA")
        s.write("SA", "CALC1:MARK1:MAX")
        return float(s.query("SA", "CALC1:MARK1:Y?"))


# ---------------------------------------------------------------- path-loss calibration (2-channel power meter + THRU)
def power_path_cal(ctx: Ctx, freqs, pad: int):
    """On the THRU path, measure SG->DUT input plane (coupler sensor) and DUT output plane->PM/SA loss vs frequency."""
    s = ctx.st
    prev = dict(ctx.route_state)
    ctx.rf_off()
    ctx.route(A=1, B=2, D=2, E=pad)
    s.write("TUNER", "TUN1:INIT;:TUN2:INIT")
    s.opc("TUNER")
    for ch in (1, 2):
        s.write("PM", f"CAL{ch}:ZERO:AUTO ONCE")
    s.check("PM")
    coup = float(s.query("PM", "COUP:FACT?"))
    p_sg = 0.0 if ctx.route_state["H"] == 1 else -25.0
    s.write("SG", f"POW {p_sg}")
    for f in np.atleast_1d(freqs):
        ctx.route(B=2)
        s.write("SG", f"FREQ {f:.0f}")
        s.write("SG", f"POW {p_sg}")
        s.write("SG", "OUTP ON")
        s.write("PM", f"SENS1:FREQ {f:.0f};:SENS2:FREQ {f:.0f}")
        p_plane = float(s.query("PM", "READ2?")) + coup
        p_pm = float(s.query("PM", "READ1?"))
        ctx.route(B=1)
        s.write("SA", "INP:ATT 10")
        p_sa = ctx.sa_tone(f)
        s.write("SG", "OUTP OFF")
        s.cal["power"][ctx._cal_key(pad, f)] = {"l_in": p_sg - p_plane, "l_out_PM": p_plane - p_pm, "l_out_SA": p_plane - p_sa}
    s.check("PM")
    s.check("SA")
    ctx.rf_on = False
    ctx.route(B=prev["B"], D=prev["D"], E=prev["E"], A=prev["A"])


__all__ = ["Param", "routine", "ROUTINES", "Ctx", "Result", "MeasurementError", "SafetyError", "power_path_cal"]
