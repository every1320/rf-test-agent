"""DUT base class (v2: instances built from part profiles).

- Every DUT has an N-port S(f). Port 1 = input (common/sum), ports 2.. = outputs.
- The bench computes signals on the 2-port view of the input and the selected output port (other ports terminated in 50 Ω).
- Supply voltages (per pin), control word, DAC voltage and temperature set the operating state.
- Nonlinearity (compression, IMD) uses a common envelope model (third-order coefficient + Rapp saturation); amplifiers override it.
"""
from __future__ import annotations

import numpy as np

from ..rf import db10, db20, polar


def rapp(r, p):
    return r / (1 + r ** (2 * p)) ** (1 / (2 * p))


class DUT:
    category = "generic"

    def __init__(self, part=None, serial: str = "SIM", params: dict | None = None, rng=None):
        self.part = part
        self.serial = serial
        self.p = dict(params or {})
        self.rng = rng or np.random.default_rng(0)
        self.temp_c = 25.0
        self.v = {k: 0.0 for k in (part.supplies if part else {})}  # supply voltage per pin
        self.word = 0          # digital control word
        self.dac = {1: 0.0, 2: 0.0}
        self.damaged = False
        self.damage_reason = ""
        self.pin_max_dbm = (part.abs_max.get("pin_dbm") if part else None) or 30.0
        if part and part.power_w and not part.abs_max.get("pin_dbm"):
            self.pin_max_dbm = 10 * np.log10(part.power_w * 1e3)
        self.n_ports = part.n_ports if part else 2
        self.setup()

    # ---------------------------------------------------------- subclasses
    def setup(self):
        pass

    def sparams_n(self, f) -> np.ndarray:
        """(F, N, N) full S."""
        return self.sparams2(f)

    def sparams2(self, f):
        raise NotImplementedError

    def truth(self) -> dict:
        """Summary of the hidden true values, for validation."""
        return {}

    # ---------------------------------------------------------- common state
    @property
    def dT(self):
        return self.temp_c - 25.0

    @property
    def powered(self) -> bool:
        """Whether every required supply is at 60% of nominal or more."""
        if not self.part or not self.part.supplies:
            return True
        for k, s in self.part.supplies.items():
            nom = s.get("nom", 0.0)
            v = self.v.get(k, 0.0)
            if nom > 0 and v < 0.6 * nom:
                return False
            if nom < 0 and v > 0.6 * nom:
                return False
        return True

    def view(self, f, out_port: int = 2):
        """Input(1)–out_port 2-port view (F,2,2)."""
        s = self.sparams_n(f)
        i, j = 0, out_port - 1
        if j >= s.shape[1]:
            raise IndexError(f"{self.part.pn if self.part else 'DUT'} has no port {out_port}")
        return s[:, [i, j]][:, :, [i, j]]

    def set_supplies(self, v: dict):
        self.v.update(v)
        self.check_supplies()

    def check_supplies(self):
        if self.damaged or not self.part:
            return
        for k, s in self.part.supplies.items():
            v = self.v.get(k, 0.0)
            vmax, vmin = s.get("max"), s.get("min")
            if vmax is not None and v > vmax + 1e-6:
                self._damage(f"{k} {v:.2f} V > abs max {vmax:.2f} V")
            if vmin is not None and v < vmin - 1e-6:
                self._damage(f"{k} {v:.2f} V < abs min {vmin:.2f} V")

    def check_input(self, pin_dbm: float, port_state: str = "on"):
        if not self.damaged and pin_dbm > self.pin_max_dbm:
            self._damage(f"RF input {pin_dbm:.1f} dBm > abs max {self.pin_max_dbm:.1f} dBm")

    def _damage(self, why):
        self.damaged = True
        self.damage_reason = why

    def _damaged_s(self, f):
        f = np.atleast_1d(f)
        n = self.n_ports
        s = np.zeros((f.size, n, n), complex)
        for k in range(n):
            s[:, k, k] = 0.9
        for a in range(n):
            for b in range(n):
                if a != b:
                    s[:, a, b] = 10 ** (-45 / 20)
        return s

    def supply_current(self, pin: str, idd_signal: float | None = None) -> float:
        if not self.part or pin not in self.part.supplies:
            return 0.0
        s = self.part.supplies[pin]
        v = self.v.get(pin, 0.0)
        nom = s.get("nom", 0.0)
        if abs(v) < 0.05 * abs(nom) or nom == 0:
            return 0.0
        return s.get("i_nom", 0.0) * min(abs(v / nom), 1.2)

    # ---------------------------------------------------------- signal (common to passive/control devices)
    def _compress(self, v, s21):
        """v (√W) → output. Third-order coefficient (IIP3) + Rapp saturation (near input P1dB)."""
        iip3 = self.p.get("iip3_dbm", 60.0)
        ip1 = self.p.get("ip1db_dbm", iip3 - 10.0)
        p3 = 1e-3 * 10 ** (iip3 / 10)
        x = v * (1 - np.abs(v) ** 2 / p3 * np.exp(1j * 0.2))  # third order: |a3/a1| = 1/P3
        psat_in = 1e-3 * 10 ** ((ip1 + 1.5) / 10)
        r = np.abs(x) / np.sqrt(psat_in)
        y = rapp(r, 3.0) * np.sqrt(psat_in) * np.exp(1j * np.angle(x))
        return y * s21

    def envelope(self, v_in, f, out_port=2, gs=0j, gl=0j):
        v_in = np.asarray(v_in, complex)
        self.check_input(10 * np.log10(np.mean(np.abs(v_in) ** 2) / 1e-3 + 1e-30))
        s = self.view(f, out_port)[0]
        gt = _gt(s, gs, gl)
        return self._compress(v_in, np.sqrt(gt) * np.exp(1j * np.angle(s[1, 0]))), None

    def cw(self, f, pin_dbm, out_port=2, gs=0j, gl=0j):
        v = np.sqrt(1e-3 * 10 ** (pin_dbm / 10))
        vo, _ = self.envelope(np.array([v]), f, out_port, gs, gl)
        return {"pout": float(10 * np.log10(abs(vo[0]) ** 2 / 1e-3 + 1e-30)),
                "phase_deg": float(np.degrees(np.angle(vo[0]))), "h2": -200.0, "h3": -200.0, "idd": None}

    def noise_gain_and_te(self, f, out_port=2, gs=0j):
        """(available gain linear, equivalent noise temperature K). Passive device: loss L → Te = (L−1)T."""
        s21 = self.view(f, out_port)[0, 1, 0]
        g = max(abs(s21) ** 2, 1e-12)
        t_phys = 290.0 + self.dT
        return g, (1 / g - 1) * t_phys

    # ---------------------------------------------------------- switching transient (SA zero-span)
    def transient(self, t, t_trig, f, from_word, to_word, out_port=2):
        """|S21| time waveform (linear amplitude) of the out_port path when the control word changes."""
        w0, w1 = self.word, self.word
        self.word = from_word
        a0 = abs(self.view(f, out_port)[0, 1, 0])
        self.word = to_word
        a1 = abs(self.view(f, out_port)[0, 1, 0])
        self.word = w1
        ton = self.p.get("ton_ns", 100.0) * 1e-9
        tr = max(self.p.get("trise_ns", 30.0) * 1e-9, 1e-12)
        tau = tr / np.log(9.0)
        # 50% control → 90% RF = ton: first-order response after delay td (10–90% = tr)
        td = max(ton - tau * np.log(10.0), 0.0)
        x = np.clip(np.asarray(t) - t_trig - td, 0, None)
        g = np.where(np.asarray(t) - t_trig > td, 1 - np.exp(-x / tau), 0.0)
        # rise: amplitude / fall: symmetric on power
        return a0 + (a1 - a0) * g


def _gt(s, gs, gl):
    s11, s12, s21, s22 = s[0, 0], s[0, 1], s[1, 0], s[1, 1]
    num = abs(s21) ** 2 * (1 - abs(gs) ** 2) * (1 - abs(gl) ** 2)
    den = abs((1 - s11 * gs) * (1 - s22 * gl) - s12 * s21 * gs * gl) ** 2
    return num / den


class Thru(DUT):
    """Bypass (THRU) path: for path-loss calibration."""
    category = "thru"

    def sparams2(self, f):
        f = np.atleast_1d(f).astype(float)
        s = np.zeros((f.size, 2, 2), complex)
        s[:, 1, 0] = s[:, 0, 1] = np.exp(-2j * np.pi * f * 20e-12)
        return s


def match_curve(f, f_lo, f_hi, rl_db, rl_out_db=1.0):
    """rl_db in band, reflection growing out of band (|Γ|≤0.9). Returns complex Γ."""
    f = np.atleast_1d(f).astype(float)
    f_lo = max(f_lo, 1e6)
    fc = np.sqrt(f_lo * f_hi)
    om = np.log(np.maximum(f, 1e3) / fc) / max(np.log(f_hi / fc) * 1.3, 1e-3)
    h2 = 1 / (1 + om ** 16)
    rin = 10 ** (-abs(rl_db) / 20)
    mag = np.minimum(np.sqrt(1 - h2 * (1 - rin ** 2)), 10 ** (-rl_out_db / 20))
    return mag * np.exp(-1j * (2 * np.pi * f * 25e-12 + 0.6))


__all__ = ["DUT", "Thru", "rapp", "match_curve", "_gt", "db10", "db20", "polar"]
