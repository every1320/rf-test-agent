"""Passive DUTs: filters (LPF/HPF/BPF, LTCC and cavity), fixed attenuators.

Filter = real L/C elements of a Chebyshev prototype ladder + unloaded-Q (Qu) loss. Qu is derived from the datasheet typical IL
(low Qu for LTCC, high for cavity -> IL and selectivity differ naturally even in the same band).
Package leakage is added as a parallel path at floor_db, which sets the stopband limit.
"""
from __future__ import annotations

import numpy as np

from ..rf import Z0, abcd2s, db20
from .base import DUT, match_curve


def chebyshev_g(n: int, ripple_db: float) -> np.ndarray:
    """Chebyshev low-pass prototype g1..g_{n+1} (Pozar 8.3)."""
    beta = np.log(1 / np.tanh(ripple_db / 17.37))
    gam = np.sinh(beta / (2 * n))
    a = [np.sin((2 * k - 1) * np.pi / (2 * n)) for k in range(1, n + 1)]
    b = [gam ** 2 + np.sin(k * np.pi / n) ** 2 for k in range(1, n + 1)]
    g = [2 * a[0] / gam]
    for k in range(2, n + 1):
        g.append(4 * a[k - 2] * a[k - 1] / (b[k - 2] * g[-1]))
    g.append(1.0 if n % 2 else 1 / np.tanh(beta / 4) ** 2)
    return np.array(g)


def _shunt(y):
    m = np.zeros((y.size, 2, 2), complex)
    m[:, 0, 0] = m[:, 1, 1] = 1
    m[:, 1, 0] = y
    return m


def _series(z):
    m = np.zeros((z.size, 2, 2), complex)
    m[:, 0, 0] = m[:, 1, 1] = 1
    m[:, 0, 1] = z
    return m


class Filter(DUT):
    category = "filter"

    def setup(self):
        p = self.p
        self.g = chebyshev_g(int(p["order"]), p["ripple_db"])
        if "qu" not in p:
            p["qu"] = self._fit_qu(p["il_target_db"])

    def _edges(self):
        p = self.p
        k = 1 + p.get("tc_ppm", -15.0) * 1e-6 * self.dT
        if p["shape"] == "bpf":
            return p["f0"] * k, p["bw"]
        return p["fp"] * k, None

    def _ladder(self, f, qu):
        p = self.p
        w = 2 * np.pi * f
        n = int(p["order"])
        a = np.tile(np.eye(2, dtype=complex), (f.size, 1, 1))
        fe, bw = self._edges()
        we = 2 * np.pi * fe
        for k in range(n):
            gk = self.g[k]
            shunt = k % 2 == 0
            if p["shape"] == "lpf":
                if shunt:
                    C = gk / (we * Z0)
                    m = _shunt(1j * w * C + w * C / qu)
                else:
                    L = gk * Z0 / we
                    m = _series(1j * w * L + w * L / qu)
            elif p["shape"] == "hpf":
                if shunt:
                    L = Z0 / (we * gk)
                    m = _shunt(1 / (1j * w * L) + 1 / (w * L * qu))
                else:
                    C = 1 / (we * gk * Z0)
                    m = _series(1 / (1j * w * C) + 1 / (w * C * qu))
            else:
                dlt = bw / p["f0"]
                if shunt:
                    C = gk / (we * dlt * Z0)
                    L = dlt * Z0 / (we * gk)
                    m = _shunt(1j * w * C + 1 / (1j * w * L) + we * C / qu)
                else:
                    L = gk * Z0 / (we * dlt)
                    C = dlt / (we * gk * Z0)
                    m = _series(1j * w * L + 1 / (1j * w * C) + we * L / qu)
            a = a @ m
        return abcd2s(a)

    def _fit_qu(self, il_db):
        lo, hi = self.part.cond.get("f", self.part.band)
        f = np.linspace(max(lo, 1e7), hi, 41)
        a, b = np.log(3.0), np.log(1e5)
        for _ in range(40):
            m = 0.5 * (a + b)
            s21 = db20(self._ladder(f, np.exp(m))[:, 1, 0])
            il = -0.5 * (s21.mean() + s21.min())  # typ ≈ (mean + worst)/2
            if il > il_db:
                a = m
            else:
                b = m
        return float(np.exp(0.5 * (a + b)))

    def sparams2(self, f):
        f = np.atleast_1d(f).astype(float)
        if self.damaged:
            return self._damaged_s(f)
        qu = self.p["qu"] * (1 - 0.0015 * self.dT)
        s = self._ladder(f, qu)
        s[:, 0, 1] = s[:, 1, 0]  # reciprocity (avoids numerical AD−BC cancellation error)
        leak = 10 ** (self.p["floor_db"] / 20) * np.exp(-2j * np.pi * f * 80e-12)
        s[:, 1, 0] += leak
        s[:, 0, 1] += leak
        return s

    def truth(self):
        lo, hi = self.part.cond.get("f", self.part.band)
        f = np.linspace(max(lo, 1e7), hi, 201)
        s21 = db20(self.sparams2(f)[:, 1, 0])
        return {"IL_mean_dB": round(-float(s21.mean()), 3), "IL_max_dB": round(-float(s21.min()), 3), "Qu": round(self.p["qu"], 1)}


class FixedAttenuator(DUT):
    category = "attenuator"

    def sparams2(self, f):
        f = np.atleast_1d(f).astype(float)
        p = self.p
        att = p["atten_db"] + p.get("atten_slope_db_per_ghz", 0.0) * f / 1e9
        s = np.zeros((f.size, 2, 2), complex)
        s[:, 1, 0] = s[:, 0, 1] = 10 ** (-att / 20) * np.exp(-2j * np.pi * f * 70e-12)
        vs = p.get("vswr_max", 1.2)
        gm = (vs - 1) / (vs + 1) * (0.3 + 0.7 * np.clip(f / 18e9, 0, 1))
        s[:, 0, 0] = gm * np.exp(-1j * 2 * np.pi * f * 40e-12)
        s[:, 1, 1] = gm * 0.9 * np.exp(-1j * (2 * np.pi * f * 40e-12 + 1.0))
        return s

    def truth(self):
        return {"atten_at_1GHz_dB": round(self.p["atten_db"] + self.p.get("atten_slope_db_per_ghz", 0), 3)}


__all__ = ["Filter", "FixedAttenuator", "chebyshev_g", "match_curve"]
