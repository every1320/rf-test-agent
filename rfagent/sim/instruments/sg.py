"""Virtual vector signal generator (Keysight M9384B VXG class: 1 MHz–44 GHz, −120…+18 dBm).

Modes: CW / two-tone (RAD:TTON) / modulated OFDM (RAD:MOD: QPSK, QAM16, QAM64, QAM256, bandwidth 20–800 MHz).
POW is the total RMS power; two-tone is −3 dB per tone. The OFDM reference symbols are used by the SA's EVM demodulation.
"""
from __future__ import annotations

import numpy as np

from ..core import SCPIError, SCPIInstrument, fmt, parse_bool, parse_number

MODS = {"QPSK": 4, "QAM16": 16, "QAM64": 64, "QAM256": 256}


def qam_constellation(m):
    if m == 4:
        pts = np.array([1 + 1j, -1 + 1j, -1 - 1j, 1 - 1j])
    else:
        k = int(np.sqrt(m))
        ax = np.arange(-(k - 1), k, 2)
        pts = (ax[:, None] + 1j * ax[None, :]).ravel()
    return pts / np.sqrt(np.mean(np.abs(pts) ** 2))


class SignalGenerator(SCPIInstrument):
    IDN = "Keysight Technologies,M9384B-SIM,SIM00001,A.01.00"
    kind = "sg"
    F_MIN, F_MAX = 1e6, 44e9
    P_MIN = -120.0
    N_ACTIVE, N_FFT, N_SYM = 600, 4096, 14
    RESIDUAL_EVM_DB = -46.0  # instrument residual EVM (~0.5 %)

    def __init__(self, bench, name="SG"):
        super().__init__(bench, name)
        self.reset()
        self.add("[SOURce]:FREQuency[:CW]", self._set_freq, lambda a, s: fmt(self.freq))
        self.add("[SOURce]:POWer[:LEVel][:IMMediate][:AMPLitude]", self._set_pow, lambda a, s: fmt(self.power))
        self.add("OUTPut[:STATe]", lambda a, s: setattr(self, "output_on", parse_bool(a[0])), lambda a, s: fmt(self.output_on))
        self.add("OUTPut:MODulation[:STATe]", lambda a, s: setattr(self, "mod_on", parse_bool(a[0])), lambda a, s: fmt(self.mod_on))
        self.add("[SOURce]:RADio:TTONe[:STATe]", lambda a, s: self._set_tt(parse_bool(a[0])), lambda a, s: fmt(self.tt_on))
        self.add("[SOURce]:RADio:TTONe:SPACing", lambda a, s: setattr(self, "tt_spacing", parse_number(a[0], 1e3, 200e6)),
                 lambda a, s: fmt(self.tt_spacing))
        self.add("[SOURce]:RADio:MODulation[:STATe]", lambda a, s: self._set_ofdm(parse_bool(a[0])), lambda a, s: fmt(self.ofdm_on))
        self.add("[SOURce]:RADio:MODulation:TYPE", self._set_type, lambda a, s: self.mod_type)
        self.add("[SOURce]:RADio:MODulation:BANDwidth", self._set_bw, lambda a, s: fmt(self.mod_bw))
        self.add("[SOURce]:POWer:MAXimum", None, lambda a, s: fmt(self.p_max(self.freq)))

    def reset(self):
        super().reset()
        self.freq = 1e9
        self.power = -135.0 + 0  # safe default (output OFF)
        self.power = -20.0
        self.output_on = False
        self.mod_on = True
        self.tt_on = False
        self.tt_spacing = 10e6
        self.ofdm_on = False
        self.mod_type = "QAM64"
        self.mod_bw = 100e6
        self._ref = None

    @staticmethod
    def p_max(f):
        return 18.0 if f <= 20e9 else (15.0 if f <= 40e9 else 12.0)

    def _set_freq(self, a, s):
        self.freq = parse_number(a[0], self.F_MIN, self.F_MAX)
        if self.power > self.p_max(self.freq):
            self.power = self.p_max(self.freq)
            self.push_error(SCPIError(-221, "power limited at new frequency"))

    def _set_pow(self, a, s):
        self.power = parse_number(a[0], self.P_MIN, self.p_max(self.freq))

    def _set_tt(self, on):
        self.tt_on = on
        if on:
            self.ofdm_on = False

    def _set_ofdm(self, on):
        self.ofdm_on = on
        self._ref = None
        if on:
            self.tt_on = False

    def _set_type(self, a, s):
        t = a[0].strip().strip('"').upper()
        if t not in MODS:
            raise SCPIError(-224 if False else -222, f"modulation {t}; use {list(MODS)}")
        self.mod_type = t
        self._ref = None

    def _set_bw(self, a, s):
        self.mod_bw = parse_number(a[0], 20e6, 800e6)
        self._ref = None

    @property
    def mode(self):
        if self.mod_on and self.tt_on:
            return "TTONE"
        if self.mod_on and self.ofdm_on:
            return "OFDM"
        return "CW"

    # ---------------- waveforms
    def baseband(self):
        """(complex envelope √W, sample rate fs). Mean power = POW setting."""
        p_w = 1e-3 * 10 ** (self.power / 10)
        if self.mode == "TTONE":
            n = 1024
            fs = 64 * self.tt_spacing
            t = np.arange(n) / fs
            a = np.sqrt(p_w / 2)
            v = a * (np.exp(1j * np.pi * self.tt_spacing * t) + np.exp(-1j * np.pi * self.tt_spacing * t))
            return v, fs
        if self.mode == "OFDM":
            ref = self.ofdm_reference()
            v = ref["wave"] * np.sqrt(p_w)
            # residual EVM noise: only inside the occupied band (band-limited in a full-length FFT)
            r = np.random.default_rng(11)
            nz = (r.standard_normal(v.size) + 1j * r.standard_normal(v.size)) / np.sqrt(2)
            Fz = np.fft.fft(nz)
            fr = np.fft.fftfreq(v.size, 1 / ref["fs"])
            Fz[np.abs(fr) > ref["occ_bw"] / 2] = 0
            n = np.fft.ifft(Fz)
            n *= 10 ** (self.RESIDUAL_EVM_DB / 20) / np.sqrt(np.mean(np.abs(n) ** 2))
            return v + n * np.sqrt(p_w), ref["fs"]
        return np.full(256, np.sqrt(p_w), complex), 1e6

    def ofdm_reference(self):
        if self._ref is None:
            m = MODS[self.mod_type]
            const = qam_constellation(m)
            r = np.random.default_rng(2024)
            sym = const[r.integers(0, m, (self.N_SYM, self.N_ACTIVE))]
            k = np.r_[np.arange(-self.N_ACTIVE // 2, 0), np.arange(1, self.N_ACTIVE // 2 + 1)]
            X = np.zeros((self.N_SYM, self.N_FFT), complex)
            X[:, k % self.N_FFT] = sym
            xs = np.fft.ifft(X, axis=1)
            # CP + WOLA (raised-cosine window): suppresses out-of-band emission (as in 5G NR transmitters)
            N, ncp, nw = self.N_FFT, 288, 128
            hop = N + ncp + nw
            ramp = 0.5 - 0.5 * np.cos(np.pi * (np.arange(nw) + 0.5) / nw)
            win = np.r_[ramp, np.ones(N + ncp), ramp[::-1]]
            x = np.zeros(hop * self.N_SYM + nw, complex)
            for i in range(self.N_SYM):
                ext = np.r_[xs[i, -(ncp + nw):], xs[i], xs[i, :nw]] * win
                x[i * hop:i * hop + ext.size] += ext
            x /= np.sqrt(np.mean(np.abs(x) ** 2))
            scs = 0.95 * self.mod_bw / self.N_ACTIVE
            self._ref = {"wave": x, "sym": sym, "bins": k % self.N_FFT, "fs": scs * self.N_FFT, "scs": scs,
                         "hop": hop, "off": nw + ncp,
                         "occ_bw": 0.95 * self.mod_bw, "papr_db": float(10 * np.log10(np.max(np.abs(x) ** 2)))}
        return self._ref
