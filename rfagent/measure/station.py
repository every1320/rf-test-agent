"""Measurement station: instrument connections (virtual or real), SCPI log, error checks, time, path calibration data.

Real instruments: set backend to 'visa' in config and put real addresses (TCPIP0::.../GPIB0::...) in resources.
Routine code does not change.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

DEFAULT_CONFIG = {
    "backend": "sim",
    "seed": 1234,
    "timeout_prob": 0.002,  # virtual I/O timeout probability (exercises the retry logic)
    "resources": {n: f"SIM::{n}::INSTR" for n in
                  ("VNA", "SG", "SA", "PSU", "NS", "NS2", "PM", "CHAMBER", "TUNER", "SW", "DUTCTRL")},
}


class StationError(Exception):
    pass


@dataclass
class LogEntry:
    t: float
    inst: str
    direction: str  # '>' write, '<' response, '!' error/info
    msg: str


class Station:
    def __init__(self, config: dict | None = None, bench=None):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        if config:
            cfg.update({k: v for k, v in config.items() if k != "resources"})
            cfg["resources"].update(config.get("resources", {}))
        self.cfg = cfg
        self.log: list[LogEntry] = []
        self.cal: dict = {}  # path calibration data (filled by routines)
        if cfg["backend"] == "sim":
            from ..sim.bench import Bench
            from ..sim.core import SimResourceManager
            self.bench = bench or Bench(seed=cfg["seed"], timeout_prob=cfg["timeout_prob"])
            self.rm = SimResourceManager(self.bench, timeout_prob=cfg["timeout_prob"])
        elif cfg["backend"] == "visa":
            import pyvisa  # real instruments (needs pyvisa + NI-VISA/Keysight IO on the PC)
            self.bench = None
            self.rm = pyvisa.ResourceManager()
        else:
            raise StationError(f"unknown backend {cfg['backend']}")
        self.res = {}
        for name, addr in cfg["resources"].items():
            self.res[name] = self.rm.open_resource(addr)
            self.res[name].timeout = 20000

    # ---------------------------------------------------------- time
    def now(self) -> float:
        return self.bench.clock.t if self.bench else time.time()

    def wait(self, seconds: float):
        if self.bench:
            self.bench.clock.advance(seconds)
        else:
            time.sleep(seconds)
        self._log("CLOCK", "!", f"wait {seconds:.1f} s")

    # ---------------------------------------------------------- I/O
    def _log(self, inst, d, msg):
        self.log.append(LogEntry(self.now(), inst, d, msg))

    def _retry(self, fn, inst, msg, tries=3):
        last = None
        for k in range(tries):
            try:
                return fn()
            except Exception as e:  # VisaIOError (timeouts etc.)
                last = e
                self._log(inst, "!", f"retry {k + 1}/{tries - 1}: {e}")
        raise StationError(f"{inst}: '{msg}' failed after {tries} tries: {last}")

    def write(self, inst: str, cmd: str):
        self._log(inst, ">", cmd)
        self._retry(lambda: self.res[inst].write(cmd), inst, cmd)

    def query(self, inst: str, cmd: str) -> str:
        self._log(inst, ">", cmd)
        r = self._retry(lambda: self.res[inst].query(cmd), inst, cmd).strip()
        self._log(inst, "<", r if len(r) < 200 else r[:200] + f"...({len(r)} chars)")
        return r

    def query_values(self, inst: str, cmd: str) -> np.ndarray:
        r = self.query(inst, cmd)
        return np.array([float(x) for x in r.replace(";", ",").split(",") if x.strip()])

    def opc(self, inst: str):
        self.query(inst, "*OPC?")

    def errors(self, inst: str) -> list[str]:
        """Read SYST:ERR? until empty. Returns the list of error strings."""
        out = []
        for _ in range(30):
            r = self.query(inst, "SYST:ERR?")
            if r.startswith("0") or r.startswith("+0"):
                break
            out.append(r)
        return out

    def check(self, inst: str, ignore=()):
        errs = [e for e in self.errors(inst) if not any(i in e for i in ignore)]
        if errs:
            self._log(inst, "!", "ERR " + " | ".join(errs))
            raise StationError(f"{inst} error: {' | '.join(errs)}")

    # ---------------------------------------------------------- save
    def scpi_log_text(self, last: int | None = None) -> str:
        items = self.log[-last:] if last else self.log
        return "\n".join(f"[{e.t:9.2f}s] {e.inst:8s} {e.direction} {e.msg}" for e in items)

    def save_log(self, path: Path):
        Path(path).write_text(self.scpi_log_text(), encoding="utf-8")
