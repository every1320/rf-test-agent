"""Virtual vector network analyzer (Keysight PNA N5227B class, 4 ports: 10 MHz–43.5 GHz).

  SENS:FREQ:STAR|STOP|CENT|SPAN, SENS:SWE:POIN(2–100001), SENS:BAND(1 Hz–15 MHz), SOUR:POW(−90…+13 dBm)
  CALC:PAR:DEF Sij (i,j=1..4), CALC:FORM MLOG|PHAS|UPH|GDEL|SWR|REAL|IMAG|SMIT|POL|MLIN
  INIT, *OPC?, CALC:DATA? FDATA|SDATA, SENS:FREQ:DATA?, SENS:AVER:COUN
  SENS:CORR:COLL:ECAL:SOLT2 1,2  |  SENS:CORR:COLL:ECAL:SOLT4 1,2,3,4  (reference plane = DUT ports), SENS:CORR:STAT?
Calibration stores, per port, the error box of the path (switches, tuners, cables) at calibration time and de-embeds it.
→ changing switch positions or tuners after calibration introduces that much error (as on a real bench).
"""
from __future__ import annotations

import numpy as np

from .. import rf
from ..bench import deembed
from ..core import SCPIError, SCPIInstrument, fmt, parse_bool, parse_number

PARAMS = {f"S{i}{j}": (i - 1, j - 1) for i in range(1, 5) for j in range(1, 5)}
FORMATS = ("MLOG", "PHAS", "UPH", "GDEL", "SWR", "REAL", "IMAG", "SMIT", "POL", "MLIN")


class NetworkAnalyzer(SCPIInstrument):
    IDN = "Keysight Technologies,N5227B-SIM,MY00000008,A.17.10.05"
    kind = "vna"
    F_MIN, F_MAX = 10e6, 43.5e9
    RX_COMP_DBM, DAMAGE_DBM = 10.0, 30.0
    NPORTS = 4

    def __init__(self, bench, name="VNA"):
        super().__init__(bench, name)
        self.damaged = False
        self.reset()
        A = self.add
        A("[SENSe#]:FREQuency:STARt", lambda a, s: self._range(start=parse_number(a[0], self.F_MIN, self.F_MAX)), lambda a, s: fmt(self.start))
        A("[SENSe#]:FREQuency:STOP", lambda a, s: self._range(stop=parse_number(a[0], self.F_MIN, self.F_MAX)), lambda a, s: fmt(self.stop))
        A("[SENSe#]:FREQuency:CENTer", self._set_center, lambda a, s: fmt((self.start + self.stop) / 2))
        A("[SENSe#]:FREQuency:SPAN", self._set_span, lambda a, s: fmt(self.stop - self.start))
        A("[SENSe#]:FREQuency:DATA", None, lambda a, s: fmt(self.freqs()))
        A("[SENSe#]:SWEep:POINts", lambda a, s: setattr(self, "points", int(parse_number(a[0], 2, 100001))), lambda a, s: fmt(self.points))
        A("[SENSe#]:SWEep:TIME", None, lambda a, s: fmt(self.sweep_time()))
        A("[SENSe#]:BANDwidth[:RESolution]", lambda a, s: setattr(self, "ifbw", parse_number(a[0], 1, 15e6)), lambda a, s: fmt(self.ifbw))
        A("[SENSe#]:AVERage:COUNt", lambda a, s: setattr(self, "avg", int(parse_number(a[0], 1, 65536))), lambda a, s: fmt(self.avg))
        A("SOURce#:POWer[:LEVel][:IMMediate][:AMPLitude]", self._set_pow, lambda a, s: fmt(self.power))
        A("CALCulate#:PARameter:DEFine", self._set_par, lambda a, s: self.par)
        A("CALCulate#:FORMat", self._set_fmt, lambda a, s: self.form)
        A("CALCulate#:DATA", None, self._data)
        A("INITiate[:IMMediate]", lambda a, s: self.start_operation(self.sweep_time()), None)
        A("[SENSe#]:CORRection:COLLect:ECAL:SOLT2", lambda a, s: self._ecal(2), None)
        A("[SENSe#]:CORRection:COLLect:ECAL:SOLT4", lambda a, s: self._ecal(4), None)
        A("[SENSe#]:CORRection[:STATe]", lambda a, s: self._corr(parse_bool(a[0])), lambda a, s: fmt(self.corr_on))
        A("[SENSe#]:CORRection:FREQuency", None, lambda a, s: fmt([self.cal["f"][0], self.cal["f"][-1]]) if self.cal else "0,0")
        A("[SENSe#]:CORRection:PORTs", None, lambda a, s: str(self.cal["nports"]) if self.cal else "0")

    def reset(self):
        super().reset()
        self.start, self.stop, self.points, self.ifbw, self.avg, self.power = 10e6, 43.5e9, 201, 1e3, 1, -10.0
        self.par, self.form = "S21", "MLOG"
        self.cal, self.corr_on = None, False
        self.s_meas = None

    def freqs(self):
        return np.linspace(self.start, self.stop, self.points)

    def sweep_time(self):
        nsw = 4 if (self.cal and self.cal["nports"] == 4) else 2
        return (self.points * (1.0 / self.ifbw + 20e-6) * nsw / 2 + 0.01) * self.avg

    def _range(self, start=None, stop=None):
        if start is not None:
            self.start = start
        if stop is not None:
            self.stop = stop
        if self.stop <= self.start:
            self.stop = min(self.start + 1e6, self.F_MAX)
        self._check_cal_range()

    def _set_center(self, a, s):
        span = self.stop - self.start
        c = parse_number(a[0], self.F_MIN, self.F_MAX)
        self._range(start=max(c - span / 2, self.F_MIN), stop=min(c + span / 2, self.F_MAX))

    def _set_span(self, a, s):
        c = (self.start + self.stop) / 2
        sp = parse_number(a[0], 10, self.F_MAX)
        self._range(start=max(c - sp / 2, self.F_MIN), stop=min(c + sp / 2, self.F_MAX))

    def _set_pow(self, a, s):
        pmax = 13.0 if (self.start + self.stop) / 2 < 26.5e9 else 10.0
        self.power = parse_number(a[0], -90, pmax)

    def _set_par(self, a, s):
        p = a[-1].strip("'\"").upper()
        if p not in PARAMS:
            raise SCPIError(-222, f"parameter {p}; use Sij (i,j=1..4)")
        self.par = p

    def _set_fmt(self, a, s):
        f = a[0].upper()
        f = {"MLOGARITHMIC": "MLOG", "PHASE": "PHAS", "UPHASE": "UPH", "GDELAY": "GDEL", "SMITH": "SMIT", "POLAR": "POL"}.get(f, f)
        if f not in FORMATS:
            raise SCPIError(-222, f"format {f}")
        self.form = f

    # ---------------------------------------- calibration
    def _ecal(self, nports):
        b = self.bench
        if b.source != "VNA" or b.receiver != "VNA":
            raise SCPIError(-221, "ECal: route VNA ports (A=3, B=3)")
        f = self.freqs()
        r = np.random.default_rng(int(b.cfg["seed"]) + 5)
        self.cal = {"f": f, "E": b.vna_err_boxes(f), "nports": nports,
                    "dir": 10 ** (-42 / 20) * np.exp(1j * r.uniform(0, 2 * np.pi, 4)[None, :] + 1j * f[:, None] / 2e9),
                    "trk": 10 ** (0.03 * np.sin(f / 3e9) / 20)}
        self.corr_on = True
        b.clock.advance(30.0 if nports == 2 else 55.0)

    def _corr(self, on):
        if on and self.cal is None:
            raise SCPIError(-221, "no calibration")
        self.corr_on = on

    def _check_cal_range(self):
        if self.cal is not None and self.corr_on:
            cf = self.cal["f"]
            if self.start < cf[0] - 1 or self.stop > cf[-1] + 1:
                self.corr_on = False
                self.push_error(SCPIError(-221, "stimulus outside calibrated range: correction turned OFF"))

    # ---------------------------------------- measurement
    def on_complete(self):
        if self.damaged:
            self.push_error(SCPIError(-240, "test port damaged"))
            return
        b = self.bench
        f = self.freqs()
        try:
            raw = b.vna_raw(f, self.power)
        except ValueError as e:
            self.push_error(SCPIError(-221, str(e)))
            return
        p_rx = self.power + rf.db20(np.abs(raw) + 1e-30)
        np.einsum("fii->fi", p_rx)[:] = -200  # reflections are excluded from the receiver-overload check
        if p_rx.max() > self.DAMAGE_DBM:
            self.damaged = True
            self.push_error(SCPIError(-240, f"test port damaged: {p_rx.max():.1f} dBm"))
            return
        if p_rx.max() > self.RX_COMP_DBM:
            self.push_error(SCPIError(-200, f"receiver overload {p_rx.max():.1f} dBm > +10 dBm: reduce power or add attenuator"))
        floor = -115 + 10 * np.log10(self.ifbw / 10) - 5 * np.log10(self.avg)
        sig = 10 ** ((floor - self.power) / 20)
        r = b.rng
        noise = (r.standard_normal(raw.shape) + 1j * r.standard_normal(raw.shape)) * sig / np.sqrt(2)
        hi = 1 + 1e-4 * np.sqrt(self.ifbw / 1e3) / np.sqrt(self.avg) * r.standard_normal(raw.shape)
        meas = raw * hi + noise
        if self.corr_on and self.cal is not None:
            cf = self.cal["f"]
            E = self.cal["E"]
            if not (cf.size == f.size and np.allclose(cf, f)):
                Ei = np.empty((f.size,) + E.shape[1:], complex)
                for idx in np.ndindex(E.shape[1:]):
                    sl = (slice(None),) + idx
                    Ei[sl] = np.interp(f, cf, E[sl].real) + 1j * np.interp(f, cf, E[sl].imag)
                E = Ei
            E = E.copy()
            if self.cal["nports"] == 2:  # uncalibrated ports 3 and 4: unit error box
                E[:, 2:, 0, 0] = E[:, 2:, 1, 1] = 0
                E[:, 2:, 0, 1] = E[:, 2:, 1, 0] = 1
            s = deembed(meas, E)
            d = np.stack([np.interp(f, cf, self.cal["dir"][:, k].real) + 1j * np.interp(f, cf, self.cal["dir"][:, k].imag)
                          for k in range(4)], axis=1)
            trk = np.interp(f, cf, self.cal["trk"])
            n = self.cal["nports"]
            for k in range(n):
                s[:, k, k] += d[:, k]
            for i in range(n):
                for j in range(n):
                    if i != j:
                        s[:, i, j] *= trk
            self.s_meas = s
        else:
            self.s_meas = meas

    def _data(self, a, s):
        self.require_complete()
        if self.s_meas is None:
            raise SCPIError(-230, "no data: INIT then *OPC?")
        kind = (a[0].upper() if a else "FDATA")
        i, j = PARAMS[self.par]
        x = self.s_meas[:, i, j]
        if kind == "SDATA":
            return fmt(np.column_stack([x.real, x.imag]).ravel())
        f = self.freqs()
        F = self.form
        if F == "MLOG":
            y = rf.db20(x)
        elif F == "MLIN":
            y = np.abs(x)
        elif F == "PHAS":
            y = np.degrees(np.angle(x))
        elif F == "UPH":
            y = np.degrees(np.unwrap(np.angle(x)))
        elif F == "GDEL":
            y = -np.gradient(np.unwrap(np.angle(x)), 2 * np.pi * f)
        elif F == "SWR":
            m = np.minimum(np.abs(x), 0.9999)
            y = (1 + m) / (1 - m)
        elif F == "REAL":
            y = x.real
        elif F == "IMAG":
            y = x.imag
        else:
            return fmt(np.column_stack([x.real, x.imag]).ravel())
        return fmt(y)
