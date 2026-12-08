"""Control and distribution devices: phase shifters (digital/analog), attenuators (digital/VVA), RF switches (SPnT), power dividers (N-way).

All bit, path and output errors are hidden true values seeded by the serial number, and the headline metrics (RMS phase error etc.)
are scaled to land near the datasheet typical value (with σ unit-to-unit spread).
"""
from __future__ import annotations

import numpy as np

from .base import DUT, match_curve

GHz = 1e9


def _table(spec_val, f, default):
    """[[lo,hi,v],...] or scalar → value array over f (interpolated at segment centres)."""
    f = np.atleast_1d(f).astype(float)
    if spec_val is None:
        return np.full(f.size, float(default))
    if not isinstance(spec_val, list):
        return np.full(f.size, float(spec_val))
    xs = [0.5 * (lo + hi) for lo, hi, _ in spec_val]
    ys = [v for _, _, v in spec_val]
    return np.interp(f, xs, ys)


# ============================================================ phase shifter
class PhaseShifter(DUT):
    category = "phase_shifter"

    def setup(self):
        p = self.p
        lo, hi = self.part.band
        self.fc = 0.5 * (lo + hi)
        if p["ctrl"] == "digital":
            n = int(p["bits"])
            e = self.rng.normal(0, 1, n)
            self.bit_disp = self.rng.normal(0, 0.03, n)
            self.bit_loss = self.rng.normal(0, 1, n)
            # scale the bit errors so the RMS phase error (all states) hits the target
            words = np.arange(2 ** n)
            bits = (words[:, None] >> np.arange(n)) & 1
            rms = np.sqrt(np.mean((bits @ e) ** 2))
            self.bit_err = e * p["bit_err_deg"] / max(rms, 1e-9)
            rms_l = np.sqrt(np.mean((bits @ self.bit_loss) ** 2))
            self.bit_loss = self.bit_loss * p["bit_loss_db"] / max(rms_l, 1e-9)

    def phase_deg(self, f, word=None):
        """True value: phase delay (°) relative to the reference state."""
        p = self.p
        f = np.atleast_1d(f).astype(float)
        if p["ctrl"] == "analog":
            v = np.clip(self.dac.get(1, 0.0), 0, 15)
            x = (1 - np.exp(-v / p["v_half"])) / (1 - np.exp(-15 / p["v_half"]))
            rng = p["range_deg"] * (1 - 0.22 * ((f - 0.7e9) / 0.3e9) ** 2)
            return x * rng
        w = self.word if word is None else word
        if not self.powered:
            w = 0
        n = int(p["bits"])
        ph = np.zeros(f.size)
        for k in range(n):
            if (w >> k) & 1:
                nominal = p["lsb_deg"] * 2 ** k
                ph += (nominal + self.bit_err[k]) * (1 + self.bit_disp[k] * (f - self.fc) / self.fc) \
                    + p.get("disp_deg_per_ghz", 0.0) * (k + 1) / n * (f - self.fc) / GHz
        return ph

    def il_db(self, f):
        p = self.p
        f = np.atleast_1d(f).astype(float)
        il = p["il_db"] + p.get("il_tc", 0.006) * self.dT + 0.3 * ((f - self.fc) / max(self.part.band[1] - self.part.band[0], 1)) ** 2
        if p["ctrl"] == "analog":
            v = np.clip(self.dac.get(1, 0.0), 0, 15)
            return il + p.get("il_ripple_db", 0.3) * np.sin(np.pi * v / 7.5) ** 2
        w = self.word if self.powered else 0
        extra = sum(self.bit_loss[k] for k in range(int(p["bits"])) if (w >> k) & 1)
        return il + extra + (0.0 if self.powered else 2.0)

    def sparams2(self, f):
        f = np.atleast_1d(f).astype(float)
        if self.damaged:
            return self._damaged_s(f)
        lo, hi = self.part.band
        s = np.zeros((f.size, 2, 2), complex)
        s21 = 10 ** (-self.il_db(f) / 20) * np.exp(-1j * (2 * np.pi * f * 300e-12 + np.deg2rad(self.phase_deg(f))))
        s[:, 1, 0] = s[:, 0, 1] = s21
        s[:, 0, 0] = match_curve(f, lo, hi, 16.0, 3.0)
        s[:, 1, 1] = match_curve(f, lo, hi, 13.0, 3.0) * np.exp(-0.7j)
        return s

    def truth(self):
        p = self.p
        if p["ctrl"] == "analog":
            return {"range_at_0.775GHz_deg": round(float(p["range_deg"] * (1 - 0.22 * 0.0625)), 1)}
        n = int(p["bits"])
        words = np.arange(2 ** n)
        err = [float(self.phase_deg(self.fc, w)[0] - w * p["lsb_deg"]) for w in words]
        return {"rms_phase_err_deg@fc": round(float(np.sqrt(np.mean(np.square(err)))), 3)}


# ============================================================ attenuator (digital / VVA)
class StepAttenuator(DUT):
    category = "attenuator"

    def setup(self):
        p = self.p
        lo, hi = self.part.band
        self.fc = np.sqrt(lo * hi)
        if p["ctrl"] == "digital":
            n = int(p["bits"])
            self.bit_err = self.rng.normal(0, p["bit_err_pct"] / 100, n)
            self.bit_fd = self.rng.normal(0, 0.015, n)  # relative change of bit values across the band (about ±1.5 %)

    def atten_db(self, f, word=None):
        """True value: attenuation (dB) relative to the reference (0) state."""
        p = self.p
        f = np.atleast_1d(f).astype(float)
        if p["ctrl"] == "vva":
            v = float(np.clip(self.dac.get(2, 0.0), -5, 0))
            return np.full(f.size, p["range_db"] / (1 + np.exp((v - p["v_mid"]) / p["v_width"])))
        w = self.word if word is None else word
        if not self.powered:
            w = 0
        a = np.zeros(f.size)
        for k in range(int(p["bits"])):
            if (w >> k) & 1:
                nom = p["lsb_db"] * 2 ** k
                lo, hi = self.part.band
                a += nom * (1 + self.bit_err[k] + self.bit_fd[k] * (f - 0.5 * (lo + hi)) / (hi - lo))
        return a

    def il_db(self, f):
        p = self.p
        f = np.atleast_1d(f).astype(float)
        return p["il_db"] + p.get("il_slope_db_per_ghz", 0.1) * f / GHz + 0.004 * self.dT + (0.0 if self.powered or p["ctrl"] == "vva" else 3.0)

    def sparams2(self, f):
        f = np.atleast_1d(f).astype(float)
        if self.damaged:
            return self._damaged_s(f)
        p = self.p
        lo, hi = self.part.band
        att = self.atten_db(f)
        ph = p.get("rel_phase_deg_per_db_ghz", 0.05) * att * f / GHz
        s = np.zeros((f.size, 2, 2), complex)
        s21 = 10 ** (-(self.il_db(f) + att) / 20) * np.exp(-1j * (2 * np.pi * f * 150e-12 - np.deg2rad(ph)))
        s[:, 1, 0] = s[:, 0, 1] = s21
        rl = 18.0 - 3.0 * np.clip(att / 32, 0, 1)
        s[:, 0, 0] = match_curve(f, lo, hi, 18.0, 4.0) * 10 ** ((18.0 - rl) / 20 * 0)
        s[:, 1, 1] = match_curve(f, lo, hi, 16.0, 4.0) * np.exp(-0.5j)
        return s

    def envelope(self, v_in, f, out_port=2, gs=0j, gl=0j):
        if self.p["ctrl"] == "vva":  # VVA: worst linearity at mid attenuation
            x = float(self.atten_db(f)[0] / self.p["range_db"])
            base = self.p["_iip3_0"] = self.p.get("_iip3_0", self.p["iip3_dbm"])
            self.p["iip3_dbm"] = base - 14 * x * (1 - x) * 4 / 4
        return super().envelope(v_in, f, out_port, gs, gl)

    def truth(self):
        p = self.p
        if p["ctrl"] == "vva":
            return {"range_db": p["range_db"], "v_mid": round(p["v_mid"], 3)}
        n = int(p["bits"])
        errs = [float(self.atten_db(self.fc, w)[0] - w * p["lsb_db"]) for w in range(2 ** n)]
        return {"max_state_err_db@fc": round(float(np.max(np.abs(errs))), 3)}


# ============================================================ RF switch (SPnT)
class Switch(DUT):
    category = "switch"

    def setup(self):
        p = self.p
        part = self.part
        n = int(p["throws"])
        lo, hi = part.band
        self.lo, self.hi = lo, hi
        self.path_il_off = self.rng.normal(0, 0.05, n)
        self.path_iso_off = self.rng.normal(0, 1.5, n)
        self.word = 1

    def _il(self, f):
        p, part = self.p, self.part
        spec = part.spec_value("il_db") if not isinstance((part.spec("il_db") or {}).get("typ"), list) else None
        f = np.atleast_1d(f).astype(float)
        if spec is not None:  # single-frequency spec → frequency curve
            fs = np.mean(part.cond.get("f", [self.hi, self.hi]))
            lf = p.get("il_lf_db", 0.6 * spec)
            base = lf + (spec - lf) * (f / fs)
        else:
            base = _table((part.spec("il_db") or {}).get("typ"), f, 1.0)
        return base * p.get("il_scale", 1.0) + 0.003 * self.dT

    def _iso(self, f):
        p, part = self.p, self.part
        sv = part.spec("iso_db") or {}
        val = sv.get("typ", sv.get("min"))
        f = np.atleast_1d(f).astype(float)
        if not isinstance(val, list):
            fs = np.mean(part.cond.get("f", [self.hi, self.hi]))
            lf = p.get("iso_lf_db", val + 15)
            base = lf - (lf - val) * (f / fs)
            if sv.get("min") is not None and sv.get("typ") is None:
                base = base + 4.0  # when only a minimum spec exists, the true value keeps some margin
        else:
            base = _table(val, f, 40.0)
        return base + p.get("iso_offset_db", 0.0)

    def sparams_n(self, f):
        f = np.atleast_1d(f).astype(float)
        n = int(self.p["throws"])
        if self.damaged:
            return self._damaged_s(f)
        sel = self.word if self.powered else -1
        if sel > n:
            sel = -1
        S = np.zeros((f.size, n + 1, n + 1), complex)
        il, iso = self._il(f), self._iso(f)
        ph = np.exp(-2j * np.pi * f * 120e-12)
        refl_off = 0.93 if self.p["reflective"] else 0.15
        S[:, 0, 0] = match_curve(f, self.lo, self.hi, 18.0, 3.0) if sel >= 1 else (0.9 if self.p["reflective"] else 0.2)
        for k in range(1, n + 1):
            if k == sel:
                a = 10 ** (-(il + self.path_il_off[k - 1]) / 20) * ph
                S[:, k, k] = match_curve(f, self.lo, self.hi, 17.0, 3.0) * np.exp(-0.4j)
            else:
                a = 10 ** (-(iso + self.path_iso_off[k - 1] + (3.0 if not self.powered else 0.0) * 0) / 20) * ph * np.exp(0.7j * k)
                a = a if self.powered else 10 ** (-20 / 20) * ph
                S[:, k, k] = refl_off * np.exp(-1j * (2 * np.pi * f * 60e-12 + 0.3))
            S[:, 0, k] = S[:, k, 0] = a
            for j in range(k + 1, n + 1):
                c = 10 ** (-(iso + 6.0) / 20) * np.exp(-1j * (2 * np.pi * f * 150e-12 + 0.2 * (j + k)))
                S[:, k, j] = S[:, j, k] = c
        return S

    def check_input(self, pin_dbm, port_state="on"):
        lim = self.part.abs_max.get("pin_terminated_dbm") if self.word == 0 else None
        if lim is not None and pin_dbm > lim and not self.damaged:
            self._damage(f"RF {pin_dbm:.1f} dBm into terminated state > {lim} dBm")
        super().check_input(pin_dbm)

    def envelope(self, v_in, f, out_port=2, gs=0j, gl=0j):
        # PIN switch: P0.1dB depends on the reverse bias (datasheet table)
        if self.part.pn == "SW-D":
            vr = self.v.get("VR", 0.0)
            key = "p01db_dbm" if vr <= -7.5 else "p01db_m5v_dbm"
            p01 = self.part.spec_value(key, "typ", f)
            self.p["ip1db_dbm"] = p01 + 3.0
        elif "p01db_dbm" in self.p:
            self.p["ip1db_dbm"] = self.p["p01db_dbm"] + 3.0
        return super().envelope(v_in, f, out_port, gs, gl)

    def truth(self):
        f = np.mean(self.part.cond.get("f", self.part.band))
        return {"IL_dB@spec_f": round(float(self._il(f)[0] + self.path_il_off[0]), 3),
                "ISO_dB@spec_f": round(float(self._iso(f)[0] + self.path_iso_off[1 % len(self.path_iso_off)]), 2)}


# ============================================================ power divider (N-way)
class Divider(DUT):
    category = "divider"

    def setup(self):
        p = self.p
        n = int(p["ways"])
        u = self.rng.uniform(-1, 1, n)
        u -= u.mean()
        self.amp_off = u / max(np.ptp(u), 1e-9) * p["amp_unbal_db"]
        v = self.rng.uniform(-1, 1, n)
        v -= v.mean()
        self.ph_off = v / max(np.ptp(v), 1e-9) * p["phase_unbal_deg"]
        self.iso_off = self.rng.normal(0, 1.0, (n, n))

    def sparams_n(self, f):
        f = np.atleast_1d(f).astype(float)
        if self.damaged:
            return self._damaged_s(f)
        p = self.p
        n = int(p["ways"])
        lo, hi = self.part.band
        S = np.zeros((f.size, n + 1, n + 1), complex)
        il = p["il_db"] + p.get("il_slope_db_per_ghz", 0.03) * f / GHz
        fc = p.get("f_center", np.sqrt(lo * hi))
        grow = 1 + p.get("unbal_slope_per_ghz", 0.1) * np.abs(f - fc) / GHz
        split = 1 / n if p["kind"] == "wilkinson" else 0.25
        for k in range(1, n + 1):
            a = np.sqrt(split) * 10 ** (-(il + self.amp_off[k - 1] * grow) / 20)
            ph = 2 * np.pi * f * 200e-12 + np.deg2rad(self.ph_off[k - 1] * grow)
            S[:, 0, k] = S[:, k, 0] = a * np.exp(-1j * ph)
        if p["kind"] == "resistive":
            S[:, 0, 0] = 0.02 * np.exp(-1j * f / 3e9)
            for k in range(1, n + 1):
                S[:, k, k] = 0.025 * np.exp(-1j * (f / 2e9 + k))
                for j in range(k + 1, n + 1):
                    S[:, k, j] = S[:, j, k] = 0.5 * 10 ** (-(il * 0.5) / 20) * np.exp(-1j * 2 * np.pi * f * 50e-12)
        else:
            oct_ = np.log2(np.maximum(f, 1e6) / fc)
            roll = 10 * np.log10(1 + (oct_ / (p.get("bw_oct", 2.0) / 2 * 1.15)) ** 6)
            S[:, 0, 0] = match_curve(f, lo, hi, 18.0, 6.0)
            for k in range(1, n + 1):
                S[:, k, k] = match_curve(f, lo, hi, 20.0, 6.0) * np.exp(-1j * k)
                for j in range(k + 1, n + 1):
                    near = 0.0 if abs(j - k) == 1 else 4.0
                    iso = np.maximum(p["iso_db"] + near + self.iso_off[k - 1, j - 1] - roll, 6.0)
                    S[:, k, j] = S[:, j, k] = 10 ** (-iso / 20) * np.exp(-1j * (2 * np.pi * f * 100e-12 + 0.3 * j))
        return S

    def truth(self):
        return {"amp_unbal_db@fc": round(float(np.ptp(self.amp_off)), 3), "phase_unbal_deg@fc": round(float(np.ptp(self.ph_off)), 2)}
