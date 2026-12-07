"""Active DUTs (PA, LNA): gain compression, AM-PM, IMD, EVM and ACLR all come from one nonlinear envelope model.

Normalized envelope x = v_in·√(G/Psat)
  |y| = Rapp_p(r) + a3·r³·w(r),  ∠y = ∠x + α·r²/(1+r²)   (Saleh-type AM-PM),  v_out = y·√Psat
Small-signal third-order coefficient |c3| = Psat/OIP3 → 3:1 IMD3 slope, OIP3 matches the parameter.
The Rapp exponent p is tuned to the datasheet OP1dB (when an OP1dB spec exists).
Band: third-order Butterworth H(f). Impedance: unilateral transducer gain + Cripps load-line Psat. Noise: Fmin·Rn·Γopt.
Gate bias (depletion mode): Idq = Idq_nom·((Vg−Vp)/(Vg_nom−Vp))², gain and Psat depend weakly on Idq.
Turning the drain on before the gate (Vg≈0 V) damages the device through overcurrent.
"""
from __future__ import annotations

import numpy as np

from ..rf import Z0, db10, nf_from_noise_params, polar, transducer_gain_unilateral
from .base import DUT, rapp


class Amplifier(DUT):
    category = "amp"

    def setup(self):
        p = self.p
        part = self.part
        self.drain = part.drain_pin
        self.gate = part.gate_pin
        self.fc = np.sqrt(p["f_lo3"] * p["f_hi3"])
        self.fbw = (p["f_hi3"] - p["f_lo3"]) / self.fc
        n = 3
        self._poles = np.exp(1j * np.pi * (2 * np.arange(1, n + 1) + n - 1) / (2 * n))
        c3 = 10 ** ((p["psat_dbm"] - p["oip3_dbm"]) / 10)
        self.alpha = min(2 * np.deg2rad(p["ampm_deg"]), 0.8 * c3)
        self.a3 = -np.sqrt(max(c3 ** 2 - self.alpha ** 2, 0.0))
        self.gpopt = polar(*p["gamma_popt"])
        self._fit_rapp()
        self._fit_fmin()

    def _fit_rapp(self):
        tgt = self.p.get("op1db_target")
        if tgt is None:
            return
        best = None
        for pp in np.arange(1.0, 8.01, 0.1):
            self.p["rapp_p"] = pp
            op1 = self._op1db_static()
            if op1 is not None and (best is None or abs(op1 - tgt) < best[1]):
                best = (pp, abs(op1 - tgt))
        self.p["rapp_p"] = best[0] if best else 2.0

    def _op1db_static(self):
        pins = np.arange(self.p["psat_dbm"] - self.p["gain_db"] - 30, self.p["psat_dbm"] - self.p["gain_db"] + 12, 0.05)
        g = 10 ** (self.p["gain_db"] / 10)
        ps = 1e-3 * 10 ** (self.p["psat_dbm"] / 10)
        r = np.sqrt(1e-3 * 10 ** (pins / 10) * g / ps)
        w = 1 / (1 + (r / 0.6) ** 4)
        mag = np.maximum(rapp(r, self.p["rapp_p"]) + self.a3 * r ** 3 * w, 1e-9)
        pout = 10 * np.log10(mag ** 2 * ps / 1e-3)
        gain = pout - pins
        i = np.argmax(gain <= gain[0] - 1.0)
        return float(pout[i]) if i else None

    def _fit_fmin(self):
        """Fmin chosen so that the 50 Ω NF equals the datasheet NF."""
        p = self.p
        nf50 = p["nf50_db"]
        fmin = nf50
        for _ in range(30):
            got = float(nf_from_noise_params(fmin, p["rn_ohm"], polar(*p["gamma_nopt"]), 0j))
            fmin -= got - nf50
        p["nf_min_db"] = fmin

    # ---------------------------------------------------------- bias
    @property
    def vdd(self):
        return self.v.get(self.drain, 0.0)

    @property
    def vg(self):
        return self.v.get(self.gate, 0.0) if self.gate else None

    def idq_ratio(self):
        if not self.gate:
            return 1.0
        vp, vgn = self.p["vp"], self.p["vg_nom"]
        x = (self.vg - vp) / (vgn - vp)
        return float(np.clip(x, 0, 2.5) ** 2)

    def check_supplies(self):
        super().check_supplies()
        if self.damaged or not self.gate:
            return
        # depletion mode: gate near 0 V (pinch-off not applied) with the drain powered -> overcurrent damage
        if self.vdd > 0.3 * self.p["vdd_nom"] and self.vg > 0.25 * self.p["vp"]:
            self._damage(f"drain {self.vdd:.1f} V applied with gate {self.vg:.2f} V (no pinch-off) → Idss over-current")

    @property
    def on(self):
        return (not self.damaged) and self.vdd >= 0.5 * self.p["vdd_min"] and self.idq_ratio() > 0.03

    def _vdd_eff(self):
        return min(self.vdd, self.p["vdd_abs_max"])

    def gain0_db(self):
        p = self.p
        r = max(self.idq_ratio(), 0.03)
        return p["gain_db"] + p["gain_tc"] * self.dT + p["gain_vdd_slope"] * (self._vdd_eff() - p["vdd_nom"]) \
            + 3.0 * np.log10(min(r, 2.0))

    def psat50_w(self):
        p = self.p
        v = self._vdd_eff()
        scale = ((v - p["vk"]) / (p["vdd_nom"] - p["vk"])) ** 2 if v > p["vk"] else 1e-6
        r = min(max(self.idq_ratio(), 0.03), 1.5)
        return 1e-3 * 10 ** ((p["psat_dbm"] + p["psat_tc"] * self.dT) / 10) * scale * r ** 0.15

    # ---------------------------------------------------------- small signal
    def H(self, f):
        f = np.atleast_1d(f).astype(float)
        om = (f / self.fc - self.fc / f) / self.fbw
        h = 1 / np.prod(1j * om[:, None] - self._poles[None, :], axis=1)
        return h / np.abs(1 / np.prod(-self._poles))

    def _match(self, f, in_db):
        f = np.atleast_1d(f).astype(float)
        om = (f / self.fc - self.fc / f) / (self.fbw * 1.6)
        h2 = 1 / (1 + om ** 6)
        rin = 10 ** (in_db / 20)
        mag = np.minimum(np.sqrt(1 - h2 * (1 - rin ** 2)), 0.9)
        return mag * np.exp(-1j * (2 * np.pi * f * 25e-12 + 0.6))

    def sparams2(self, f):
        f = np.atleast_1d(f).astype(float)
        if self.damaged:
            return self._damaged_s(f)
        p = self.p
        s = np.zeros((f.size, 2, 2), complex)
        s[:, 0, 0] = self._match(f, p["s11_db"])
        s[:, 1, 1] = self._match(f, p["s22_db"])
        s[:, 0, 1] = 10 ** (p["s12_db"] / 20) * np.exp(-1j * 2 * np.pi * f * 40e-12)
        if self.on:
            g = 10 ** (self.gain0_db() / 20)
            s[:, 1, 0] = g * self.H(f) * np.exp(-2j * np.pi * f * p["delay_ps"] * 1e-12) \
                + 10 ** (-60 / 20) * np.exp(-2j * np.pi * f * 90e-12)
        else:
            s[:, 1, 0] = 10 ** ((p["s12_db"] + 5) / 20) * np.exp(-1j * 2 * np.pi * f * 40e-12)
        return s

    # ---------------------------------------------------------- load-dependent saturated power
    def _cripps(self, gl):
        def raw(g):
            gp = (g - self.gpopt) / (1 - np.conj(self.gpopt) * g)
            z = (1 + gp) / (1 - gp)
            i = np.where(np.abs(z) <= 1, 1.0, 1 / np.abs(z))
            return 0.5 * i ** 2 * np.real(z) * 2, i
        p_l, i_l = raw(np.asarray(gl, complex))
        p_0, i_0 = raw(np.asarray(0j))
        return np.maximum(p_l / p_0, 1e-3), i_l / i_0

    # ---------------------------------------------------------- envelope nonlinearity
    def envelope(self, v_in, f, out_port=2, gs=0j, gl=0j):
        v_in = np.asarray(v_in, complex)
        self.check_input(10 * np.log10(np.mean(np.abs(v_in) ** 2) / 1e-3 + 1e-30))
        if not self.on:
            return v_in * self.sparams2(f)[0, 1, 0], 0.0
        p = self.p
        s = self.sparams2(f)[0]
        gt = transducer_gain_unilateral(s[1, 0], s[0, 0], s[1, 1], gs, gl)
        psat_ratio, i_ratio = self._cripps(gl)
        psat = self.psat50_w() * psat_ratio
        x = v_in * np.sqrt(gt / psat)
        r = np.abs(x)
        w = 1 / (1 + (r / 0.6) ** 4)
        mag = rapp(r, p["rapp_p"]) + self.a3 * r ** 3 * w
        ph = np.angle(x) + self.alpha * r ** 2 / (1 + r ** 2) + np.angle(s[1, 0])
        v_out = np.maximum(mag, 0) * np.sqrt(psat) * np.exp(1j * ph)
        vdd = max(self._vdd_eff(), 1e-3)
        isat = self.psat50_w() / (p["eta_sat"] * vdd)
        iq = p["iq_ma"] * 1e-3 * self.idq_ratio()
        idd = iq + max(isat - iq, 0) * np.mean(np.abs(v_out)) / np.sqrt(psat) * i_ratio
        return v_out, float(idd)

    def cw(self, f, pin_dbm, out_port=2, gs=0j, gl=0j):
        v = np.sqrt(1e-3 * 10 ** (pin_dbm / 10))
        vo, idd = self.envelope(np.array([v]), f, out_port, gs, gl)
        pout = float(10 * np.log10(abs(vo[0]) ** 2 / 1e-3 + 1e-30))
        p = self.p
        if self.on:
            h2 = 2 * pout - p["oih2_dbm"]
            h3 = 3 * pout - 2 * p["oih3_dbm"]
            h2 = h2 - db10(1 + 10 ** ((h2 - (pout - 8)) / 10))
            h3 = h3 - db10(1 + 10 ** ((h3 - (pout - 12)) / 10))
        else:
            h2 = h3 = -200.0
        return {"pout": pout, "phase_deg": float(np.degrees(np.angle(vo[0]))), "h2": float(h2), "h3": float(h3),
                "idd": idd if self.on else 0.0}

    def idle_current(self):
        return self.p["iq_ma"] * 1e-3 * self.idq_ratio() if self.on else 0.0

    def supply_current(self, pin, idd_signal=None):
        if pin == self.drain:
            if self.vdd <= 0.05:
                return 0.0
            if self.damaged:
                return 0.02
            return idd_signal if idd_signal is not None else self.idle_current()
        return super().supply_current(pin)

    # ---------------------------------------------------------- noise
    def nf_db(self, f, gs=0j):
        p = self.p
        f = np.atleast_1d(f).astype(float)
        fmin = p["nf_min_db"] + p["nf_slope_per_ghz"] * np.abs(f - self.fc) / 1e9 + p["nf_tc"] * self.dT
        nf = nf_from_noise_params(fmin, p["rn_ohm"], polar(*p["gamma_nopt"]), gs)
        h2 = np.abs(self.H(f)) ** 2
        F = 10 ** (nf / 10) + 9 * (1 / np.maximum(h2, 1e-12) - 1) / 10 ** (self.gain0_db() / 10)
        if not self.on:
            F = 1 / np.abs(self.sparams2(f)[:, 1, 0]) ** 2
        return 10 * np.log10(F)

    def noise_gain_and_te(self, f, out_port=2, gs=0j):
        s21 = self.sparams2(f)[0, 1, 0]
        g = abs(s21) ** 2
        te = (10 ** (self.nf_db(f, gs)[0] / 10) - 1) * 290.0
        return g, te

    # ---------------------------------------------------------- true-value summary (for validation)
    def truth(self, f=None):
        save = dict(self.v), self.temp_c, self.damaged
        p = self.p
        self.v[self.drain] = p["vdd_nom"]
        if self.gate:
            self.v[self.gate] = p["vg_nom"]
        self.temp_c = 25.0
        f = f or self.fc
        pins = np.arange(-50, self.pin_max_dbm - 1, 0.05)
        r = [self.cw(f, x) for x in pins]
        self.damaged = save[2]
        pout = np.array([x["pout"] for x in r])
        g = pout - pins
        i1 = np.argmax(g <= g[0] - 1)
        res = {"f_GHz": round(f / 1e9, 3), "gain_dB": round(float(g[0]), 2),
               "OP1dB_dBm": round(float(pout[i1]), 2) if i1 else None, "Psat_dBm": round(float(pout.max()), 2),
               "OIP3_dBm": round(p["oip3_dbm"], 2), "NF50_dB": round(float(self.nf_db(f)[0]), 2), "Iq_mA": round(p["iq_ma"], 1)}
        self.v, self.temp_c, self.damaged = save
        return res
