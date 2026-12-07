"""Shared SCPI base: unit parsing, header matching, error queue, virtual clock, VISA-like transport.

A layer for driving virtual instruments the same way as real ones (string SCPI write/query).
A virtual clock (VirtualClock) advances chamber settling, sweep times etc. without real waiting.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

# ---------------------------------------------------------------- errors
SCPI_ERRORS = {
    -100: "Command error",
    -102: "Syntax error",
    -104: "Data type error",
    -113: "Undefined header",
    -200: "Execution error",
    -221: "Settings conflict",
    -222: "Data out of range",
    -230: "Data corrupt or stale",
    -240: "Hardware error",
    -310: "System error",
}


class SCPIError(Exception):
    def __init__(self, code: int, detail: str = ""):
        self.code = code
        self.detail = detail
        msg = SCPI_ERRORS.get(code, "Error")
        super().__init__(f'{code},"{msg}{"; " + detail if detail else ""}"')


class VisaIOError(Exception):
    """Counterpart of pyvisa.errors.VisaIOError (timeouts and other I/O errors)."""


# ---------------------------------------------------------------- units
_UNIT_SCALE = {
    "": 1.0,
    "HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9, "MAHZ": 1e6,
    "S": 1.0, "MS": 1e-3, "US": 1e-6, "NS": 1e-9,
    "V": 1.0, "MV": 1e-3, "A": 1.0, "MA": 1e-3, "UA": 1e-6,
    "DBM": 1.0, "DB": 1.0, "DEG": 1.0, "C": 1.0, "CEL": 1.0, "OHM": 1.0, "PCT": 1.0,
    "K": 1e3, "M": 1e-3, "G": 1e9,  # SCPI: M = milli (MA/MHZ handled above)
}
_NUM_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-z]*)\s*$")


def parse_number(tok: str, lo: float | None = None, hi: float | None = None,
                 default: float | None = None) -> float:
    """'28GHz', '-10 dBm', '2.5e9', 'MIN', 'MAX', 'DEF' → float.

    MIN/MAX/DEF are replaced by lo/hi/default. Out of range -> SCPIError(-222).
    """
    t = tok.strip().upper()
    if t in ("MIN", "MINIMUM") and lo is not None:
        return lo
    if t in ("MAX", "MAXIMUM") and hi is not None:
        return hi
    if t in ("DEF", "DEFAULT") and default is not None:
        return default
    m = _NUM_RE.match(tok)
    if not m:
        raise SCPIError(-104, f"'{tok}'")
    val = float(m.group(1))
    unit = m.group(2).upper()
    if unit not in _UNIT_SCALE:
        raise SCPIError(-104, f"unit '{unit}'")
    val *= _UNIT_SCALE[unit]
    tol = 1e-9 * max(1.0, abs(val))
    if lo is not None and val < lo - tol:
        raise SCPIError(-222, f"{tok} < {lo:g}")
    if hi is not None and val > hi + tol:
        raise SCPIError(-222, f"{tok} > {hi:g}")
    return val


def parse_bool(tok: str) -> bool:
    t = tok.strip().upper()
    if t in ("1", "ON"):
        return True
    if t in ("0", "OFF"):
        return False
    raise SCPIError(-104, f"bool '{tok}'")


def fmt(x) -> str:
    if isinstance(x, (bool, np.bool_)):
        return "1" if x else "0"
    if isinstance(x, (int, np.integer)):
        return str(int(x))
    if isinstance(x, (float, np.floating)):
        return f"{float(x):.6E}" if (x != 0 and (abs(x) >= 1e6 or abs(x) < 1e-3)) else f"{float(x):.6f}"
    if isinstance(x, (list, tuple, np.ndarray)):
        return ",".join(f"{float(v):.6E}" for v in np.ravel(x))
    return str(x)


def split_args(argstr: str) -> list[str]:
    """Split arguments on commas, keeping commas inside '(@1,2)' and quotes."""
    out, cur, depth, quote = [], "", 0, False
    for ch in argstr:
        if ch in "\"'":
            quote = not quote
        elif ch == "(" and not quote:
            depth += 1
        elif ch == ")" and not quote:
            depth -= 1
        if ch == "," and depth == 0 and not quote:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    out.append(cur.strip())
    return out


# ---------------------------------------------------------------- header matching
@dataclass
class _Node:
    short: str
    long: str
    optional: bool
    suffix: bool  # numeric suffix allowed (e.g. CALCulate1, TRACe2)


def _compile(pattern: str) -> list[_Node]:
    nodes = []
    for raw in pattern.replace("[:", ":[").strip(":").split(":"):
        opt = raw.startswith("[") and raw.endswith("]")
        name = raw.strip("[]")
        suf = name.endswith("#")
        name = name.rstrip("#")
        short = "".join(c for c in name if c.isupper() or c.isdigit() or c == "*")
        nodes.append(_Node(short.upper(), name.upper(), opt, suf))
    return nodes


_TOK_RE = re.compile(r"^([A-Z*]+?)(\d*)$")


def _match_nodes(nodes: list[_Node], toks: list[str], sfx: list[int]) -> list[int] | None:
    if not nodes:
        return sfx if not toks else None
    n = nodes[0]
    if toks:
        m = _TOK_RE.match(toks[0])
        if m:
            word, num = m.group(1), m.group(2)
            if num and not n.suffix:
                word, num = toks[0], ""
            if word in (n.short, n.long):
                r = _match_nodes(nodes[1:], toks[1:], sfx + ([int(num) if num else 1] if n.suffix else []))
                if r is not None:
                    return r
    if n.optional:
        return _match_nodes(nodes[1:], toks, sfx + ([1] if n.suffix else []))
    return None


# ---------------------------------------------------------------- virtual clock
class VirtualClock:
    """Virtual time (s) shared by the whole bench. advance() calls the registered callbacks."""

    def __init__(self):
        self.t = 0.0
        self._listeners: list[Callable[[float], None]] = []

    def on_advance(self, fn: Callable[[float], None]):
        self._listeners.append(fn)

    def advance(self, dt: float):
        if dt <= 0:
            return
        # integrate in steps well below the thermal time constants (tens of seconds)
        steps = max(1, int(np.ceil(dt / 1.0)))
        h = dt / steps
        for _ in range(steps):
            self.t += h
            for fn in self._listeners:
                fn(h)


# ---------------------------------------------------------------- instrument base class
@dataclass
class _Cmd:
    nodes: list[_Node]
    set_fn: Callable | None
    get_fn: Callable | None
    pattern: str


class SCPIInstrument:
    """Base class for virtual SCPI instruments.

    Subclasses register commands with self.add(pattern, set_fn, get_fn).
    set_fn(args: list[str], sfx: list[int]) / get_fn(args, sfx) -> str
    """

    IDN = "Sim,Generic,0,1.0"
    kind = "generic"

    def __init__(self, bench, name: str):
        self.bench = bench
        self.name = name
        self.errors: list[str] = []
        self._cmds: list[_Cmd] = []
        self.op_pending = False  # True after INIT until *OPC?/*WAI
        self.op_time = 0.0  # virtual time taken by the pending operation
        self.remote_log: list[str] = []
        self.add("*IDN", None, lambda a, s: self.IDN)
        self.add("*RST", lambda a, s: self.reset(), None)
        self.add("*CLS", lambda a, s: self.errors.clear(), None)
        self.add("*OPC", lambda a, s: self._complete(), lambda a, s: (self._complete(), "1")[1])
        self.add("*WAI", lambda a, s: self._complete(), None)
        self.add("*ESR", None, lambda a, s: "4" if self.errors else "0")
        self.add("*TST", None, lambda a, s: "0")
        self.add("SYSTem:ERRor[:NEXT]", None, lambda a, s: self._pop_error())
        self.add("SYSTem:ERRor:ALL", None, lambda a, s: self._pop_all())

    # --- registration and state
    def add(self, pattern, set_fn=None, get_fn=None):
        self._cmds.append(_Cmd(_compile(pattern), set_fn, get_fn, pattern))

    def reset(self):
        self.op_pending = False
        self.op_time = 0.0

    def push_error(self, e: SCPIError | str):
        if len(self.errors) < 30:
            self.errors.append(str(e))

    def _pop_error(self):
        return self.errors.pop(0) if self.errors else '0,"No error"'

    def _pop_all(self):
        out = ";".join(self.errors) if self.errors else '0,"No error"'
        self.errors.clear()
        return out

    def start_operation(self, duration: float):
        """INIT-type command: start an operation. *OPC?/*WAI is needed before reading results."""
        self.op_pending = True
        self.op_time = duration

    def _complete(self):
        if self.op_pending:
            self.bench.clock.advance(self.op_time)
            self.op_pending = False
            self.on_complete()

    def on_complete(self):
        """Finalize the data when the operation completes (overridden by subclasses)."""

    def require_complete(self):
        if self.op_pending:
            raise SCPIError(-230, "query before *OPC? (sweep in progress)")

    # --- execution
    def _dispatch(self, line: str, query: bool) -> str | None:
        line = line.strip()
        if not line:
            return None
        head, _, argstr = line.partition(" ")
        is_q = head.endswith("?")
        head = head.rstrip("?").upper()
        args = split_args(argstr) if argstr.strip() else []
        toks = [t for t in head.strip(":").split(":") if t]
        for c in self._cmds:
            sfx = _match_nodes(c.nodes, toks, [])
            if sfx is None:
                continue
            if is_q:
                if c.get_fn is None:
                    raise SCPIError(-113, f"{head}? (query not supported)")
                return c.get_fn(args, sfx)
            if c.set_fn is None:
                raise SCPIError(-113, f"{head} (query only)")
            c.set_fn(args, sfx)
            return None
        raise SCPIError(-113, head)

    def handle(self, msg: str) -> str | None:
        """Process several ';'-separated commands. Query responses are joined with ';'."""
        self.remote_log.append(msg)
        outs = []
        for part in msg.split(";"):
            try:
                r = self._dispatch(part, query=True)
                if r is not None:
                    outs.append(r)
            except SCPIError as e:
                self.push_error(e)
        return ";".join(outs) if outs else None


# ---------------------------------------------------------------- transport (pyvisa-like)
class SimResource:
    """Same interface as a pyvisa Resource (write/query/read/query_ascii_values)."""

    def __init__(self, inst, rng: np.random.Generator, timeout_prob: float, latency: float):
        self._inst = inst
        self._rng = rng
        self._timeout_prob = timeout_prob
        self._latency = latency
        self._out: str | None = None
        self.timeout = 5000  # ms (pyvisa-compatible attribute)
        self.resource_name = f"SIM::{inst.name}::INSTR"

    def _io(self):
        self._inst.bench.clock.advance(self._latency)
        if self._timeout_prob > 0 and self._rng.random() < self._timeout_prob:
            raise VisaIOError("VI_ERROR_TMO (-1073807339): Timeout expired before operation completed.")

    def write(self, cmd: str):
        self._io()
        out = self._inst.handle(cmd)
        if out is not None:
            self._out = out

    def read(self) -> str:
        self._io()
        if self._out is None:
            raise VisaIOError("VI_ERROR_TMO: no data in output buffer (query without '?')")
        out, self._out = self._out, None
        return out

    def query(self, cmd: str) -> str:
        self._io()
        out = self._inst.handle(cmd)
        if out is None:
            raise VisaIOError("VI_ERROR_TMO: Timeout expired (command produced no response)")
        return out

    def query_ascii_values(self, cmd: str) -> list[float]:
        return [float(v) for v in self.query(cmd).replace(";", ",").split(",") if v.strip()]

    def close(self):
        pass


class SimResourceManager:
    """Counterpart of pyvisa.ResourceManager('@sim'). Address 'SIM::<name>::INSTR'."""

    def __init__(self, bench, timeout_prob: float | None = None, latency: float = 0.002):
        self.bench = bench
        self.timeout_prob = bench.cfg.get("timeout_prob", 0.0) if timeout_prob is None else timeout_prob
        self.latency = latency

    def list_resources(self):
        return tuple(f"SIM::{n}::INSTR" for n in self.bench.instruments)

    def open_resource(self, address: str, **kw):
        m = re.match(r"^SIM::(\w+)(::INSTR)?$", address, re.I)
        if not m or m.group(1).upper() not in self.bench.instruments:
            raise VisaIOError(f"VI_ERROR_RSRC_NFOUND: {address}")
        inst = self.bench.instruments[m.group(1).upper()]
        return SimResource(inst, self.bench.rng, self.timeout_prob, self.latency)
