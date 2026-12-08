"""Virtual signal analyzer (R&S FSW67 / Keysight UXA class: 2 Hz–67 GHz).

Measurement modes (CONFigure): SANalyzer (spectrum), CHPower, ACPower (ACLR), HARMonics, TOI, EVM, NFIGure (Y-factor).
Real-world effects: DANL (depends on frequency, attenuator and preamp), Gaussian RBW filter, absolute amplitude error ±0.3 dB,
mixer overload warning above +10 dBm, input damage above +30 dBm, harmonics beyond the 67 GHz range = 9.91E37 (NaN).
"""
from __future__ import annotations

import numpy as np

from .. import rf
from ..core import SCPIError, SCPIInstrument, fmt, parse_bool, parse_number

NAN = 9.91e37


class SignalAnalyzer(SCPIInstrument):
    IDN = "Rohde&Schwarz,FSW-67-SIM,1312.8000K67/000001,5.30"
    kind = "sa"
    F_MIN, F_MAX = 2.0, 67e9
    DAMAGE_DBM = 30.0
    MIXER_MAX_DBM = 10.0

    def __init__(self, bench, name="SA"):
        super().__init__(bench, name)
        self.damaged = False
        self.reset()
        A = self.add
        A("[SENSe]:FREQuency:CENTer", lambda a, s: setattr(self, "center", parse_number(a[0], self.F_MIN, self.F_MAX)), lambda a, s: fmt(self.center))
        A("[SENSe]:FREQuency:SPAN", lambda a, s: setattr(self, "span", parse_number(a[0], 0, self.F_MAX)), lambda a, s: fmt(self.span))
        A("[SENSe]:FREQuency:STARt", self._set_start, lambda a, s: fmt(self.center - self.span / 2))
        A("[SENSe]:FREQuency:STOP", self._set_stop, lambda a, s: fmt(self.center + self.span / 2))
        A("[SENSe]:BANDwidth[:RESolution]", lambda a, s: setattr(self, "rbw", parse_number(a[0], 1, 80e6)), lambda a, s: fmt(self.rbw))
        A("[SENSe]:BANDwidth:VIDeo", lambda a, s: setattr(self, "vbw", parse_number(a[0], 1, 10e6)), lambda a, s: fmt(self.vbw))
        A("[SENSe]:SWEep:POINts", lambda a, s: setattr(self, "points", int(parse_number(a[0], 101, 100001))), lambda a, s: fmt(self.points))
        A("[SENSe]:AVERage:COUNt", lambda a, s: setattr(self, "avg", int(parse_number(a[0], 1, 10000))), lambda a, s: fmt(self.avg))
        A("INPut:ATTenuation", lambda a, s: setattr(self, "atten", parse_number(a[0], 0, 70)), lambda a, s: fmt(self.atten))
        A("INPut:GAIN:STATe", lambda a, s: setattr(self, "preamp", parse_bool(a[0])), lambda a, s: fmt(self.preamp))
        A("DISPlay:WINDow:TRACe:Y[:SCALe]:RLEVel", lambda a, s: setattr(self, "ref_level", parse_number(a[0], -130, 30)), lambda a, s: fmt(self.ref_level))
        A("CONFigure:SANalyzer", lambda a, s: self._conf("SAN"), None)
        A("CONFigure:CHPower", lambda a, s: self._conf("CHP"), None)
        A("CONFigure:ACPower", lambda a, s: self._conf("ACP"), None)
        A("CONFigure:HARMonics", lambda a, s: self._conf("HARM"), None)
        A("CONFigure:TOI", lambda a, s: self._conf("TOI"), None)
        A("CONFigure:EVM", lambda a, s: self._conf("EVM"), None)
        A("CONFigure:NFIGure", lambda a, s: self._conf("NFIG"), None)
        A("CONFigure?", None, lambda a, s: self.mode)
        A("[SENSe]:CHPower:BANDwidth[:INTegration]", lambda a, s: setattr(self, "chp_bw", parse_number(a[0], 1e3, 2e9)), lambda a, s: fmt(self.chp_bw))
        A("[SENSe]:ACPower:CARRier:BANDwidth", lambda a, s: setattr(self, "acp_bw", parse_number(a[0], 1e3, 2e9)), lambda a, s: fmt(self.acp_bw))
        A("[SENSe]:ACPower:OFFSet[:FREQuency]", lambda a, s: setattr(self, "acp_off", parse_number(a[0], 1e3, 4e9)), lambda a, s: fmt(self.acp_off))
        A("[SENSe]:HARMonics:NUMBer", lambda a, s: setattr(self, "n_harm", int(parse_number(a[0], 2, 10))), lambda a, s: fmt(self.n_harm))
        A("[SENSe]:EVM:MODulation", lambda a, s: setattr(self, "evm_mod", a[0].strip('"').upper()), lambda a, s: self.evm_mod)
        A("[SENSe]:NFIGure:FREQuency", lambda a, s: setattr(self, "nf_freq", parse_number(a[0], 10e6, self.F_MAX)), lambda a, s: fmt(self.nf_freq))
        A("[SENSe]:NFIGure:BANDwidth", lambda a, s: setattr(self, "nf_bw", parse_number(a[0], 100e3, 8e6)), lambda a, s: fmt(self.nf_bw))
        A("[SENSe]:NFIGure:CORRection:ENR[:SPOT]", lambda a, s: setattr(self, "enr_spot", parse_number(a[0], 0, 30)), lambda a, s: fmt(self.enr_spot))
        A("[SENSe]:NFIGure:CORRection:ENR:AUTO", self._enr_auto, lambda a, s: fmt(self.enr_auto))
        A("[SENSe]:NFIGure:CORRection:LOSS:BEFore", lambda a, s: setattr(self, "loss_before", parse_number(a[0], 0, 30)), lambda a, s: fmt(self.loss_before))
        A("[SENSe]:NFIGure:CALibration:INITiate", lambda a, s: self._nf_cal(), None)
        A("[SENSe]:NFIGure:CALibration:STATe", None, lambda a, s: fmt(self.nf_cal is not None and abs(self.nf_cal["f"] - self.nf_freq) < 1))
        A("INITiate[:IMMediate]", lambda a, s: self._init(), None)
        A("CALCulate#:MARKer#:MAXimum[:PEAK]", self._mk_peak, None)
        A("CALCulate#:MARKer#:X", self._mk_set, lambda a, s: fmt(self.markers.get(s[1], (self.center,))[0]))
        A("CALCulate#:MARKer#:Y", None, self._mk_y)
        A("[SENSe]:SWEep:TIME", lambda a, s: setattr(self, "swt", parse_number(a[0], 1e-9, 10.0)), lambda a, s: fmt(self.swt))
        A("TRIGger[:SEQuence]:SOURce", lambda a, s: setattr(self, "trig", a[0].upper()[:3]), lambda a, s: self.trig)
        A("TRACe[:DATA]", None, lambda a, s: (self.require_complete(), fmt(self.trace))[1])
        A("TRACe:X", None, lambda a, s: (self.require_complete(), fmt(self.trace_f))[1])
        A("FETCh:CHPower", None, lambda a, s: (self.require_complete(), fmt(self.result.get("chp", NAN)))[1])
        A("FETCh:ACPower", None, lambda a, s: (self.require_complete(), fmt(self.result.get("acp", [NAN] * 3)))[1])
        A("FETCh:HARMonics", None, lambda a, s: (self.require_complete(), fmt(self.result.get("harm", [NAN])))[1])
        A("FETCh:TOI", None, lambda a, s: (self.require_complete(), fmt(self.result.get("toi", [NAN] * 5)))[1])
        A("FETCh:EVM", None, lambda a, s: (self.require_complete(), fmt(self.result.get("evm", [NAN] * 4)))[1])
        A("FETCh:NFIGure", None, lambda a, s: (self.require_complete(), fmt(self.result.get("nfig", [NAN] * 2)))[1])
        A("READ:CHPower", None, lambda a, s: self._read("chp", "CHP"))
        A("READ:ACPower", None, lambda a, s: self._read("acp", "ACP"))
        A("READ:HARMonics", None, lambda a, s: self._read("harm", "HARM"))
        A("READ:TOI", None, lambda a, s: self._read("toi", "TOI"))
        A("READ:EVM", None, lambda a, s: self._read("evm", "EVM"))
        A("READ:NFIGure", None, lambda a, s: self._read("nfig", "NFIG"))
        A("SOURce:NOISe[:STATe]", lambda a, s: self._ns(parse_bool(a[0])), lambda a, s: fmt(self.bench.active_ns().on))

    def reset(self):
        super().reset()
        self.center, self.span, self.rbw, self.vbw = 1e9, 100e6, 1e6, 1e6
        self.points, self.avg, self.atten, self.preamp, self.ref_level = 1001, 1, 10.0, False, 0.0
        self.mode = "SAN"
        self.swt, self.trig = 1e-6, "IMM"
        self.chp_bw, self.acp_bw, self.acp_off, self.n_harm = 100e6, 95e6, 100e6, 3
        self.evm_mod = "AUTO"
        self.nf_freq, self.nf_bw, self.enr_spot, self.enr_auto, self.loss_before = 1e9, 4e6, 15.0, False, 0.0
        self.nf_cal = None
        self.markers = {}
        self.trace = np.zeros(self.points)
        self.trace_f = np.zeros(self.points)
        self.result = {}

    # ----------------------------------------------------- setup helpers
    def _set_start(self, a, s):
        stop = self.center + self.span / 2
        start = parse_number(a[0], self.F_MIN, self.F_MAX)
        self.center, self.span = (start + stop) / 2, max(stop - start, 0)

    def _set_stop(self, a, s):
        start = self.center - self.span / 2
        stop = parse_number(a[0], self.F_MIN, self.F_MAX)
        self.center, self.span = (start + stop) / 2, max(stop - start, 0)

    def _conf(self, m):
        self.mode = m
        self.result = {}

    def _enr_auto(self, a, s):
        self.enr_auto = parse_bool(a[0])

    def _ns(self, on):
        self.bench.active_ns().on = on

    # ----------------------------------------------------- physics
    def danl_dbm_hz(self, f):
        base = -152.0 if f < 26.5e9 else (-148.0 if f < 50e9 else -142.0)
        base += max(self.atten - 10, 0)
        return base - (14.0 if self.preamp else 0.0)

    def sa_noise_temp(self, f):
        return rf.dbm2w(self.danl_dbm_hz(f)) / rf.K_B

    def amp_error_db(self, f):
        """Absolute amplitude error (fixed per instrument) + measurement repeatability noise."""
        return 0.15 * np.sin(f / 3.7e9) + 0.1 * np.cos(f / 11e9) + self.bench.rng.normal(0, 0.02)

    def _check_input(self, tones):
        if self.damaged:
            raise SCPIError(-240, "RF input damaged (>30 dBm applied)")
        tot = rf.w2dbm(sum(rf.dbm2w(p) for _, p in tones)) if tones else -200
        if tot > self.DAMAGE_DBM:
            self.damaged = True
            raise SCPIError(-240, f"RF input damaged: {tot:.1f} dBm > +30 dBm")
        if tot - self.atten > self.MIXER_MAX_DBM:
            self.push_error(SCPIError(-200, f"IF OVLD: mixer level {tot - self.atten:.1f} dBm, increase attenuation"))
            return tot - self.atten - self.MIXER_MAX_DBM
        return 0.0

    def _signal(self):
        bench = self.bench
        sg = bench.instruments["SG"]
        if bench.receiver != "SA":
            return [], None
        tones, _ = bench.receiver_tones(sg)
        wave = None
        if bench.source == "SG" and sg.output_on and sg.mode == "OFDM":
            v, fs = sg.baseband()
            vo, _ = bench.process_waveform(v, sg.freq)
            wave = (vo, fs, sg.freq)
        return tones, wave

    def _noise_density_w(self, f):
        """Received noise (DUT and path) + SA's own noise, W/Hz."""
        if self.bench.receiver == "SA":
            t = self.bench.receiver_noise_temp(f, ns_hot=self.bench.active_ns().on,
                                               enr_db=self.bench.active_ns().enr_true(f))
        else:
            t = rf.T0
        return rf.K_B * (t + self.sa_noise_temp(f))

    # ----------------------------------------------------- running a measurement
    def _init(self):
        dur = {"SAN": 0.05 + self.span / max(self.rbw, 1) ** 2 * 2e-3 + (self.swt if self.span == 0 else 0), "NFIG": 0.5}.get(self.mode, 0.2) * self.avg
        self.start_operation(min(dur, 60.0))

    def _read(self, key, mode):
        if self.mode != mode:
            self._conf(mode)
        self._init()
        self._complete()
        return fmt(self.result.get(key, NAN))

    def on_complete(self):
        try:
            tones, wave = self._signal()
            comp = self._check_input(tones)
            getattr(self, "_do_" + self.mode.lower())(tones, wave, comp)
        except SCPIError as e:
            self.push_error(e)

    def _psd_trace(self, tones, wave, f, comp):
        rbw = self.rbw
        nd = np.array([self._noise_density_w(fi) for fi in np.linspace(f[0], f[-1], 5)])
        nd = np.interp(f, np.linspace(f[0], f[-1], 5), nd)
        p = nd * rbw * 1.06
        for ft, pt in tones:
            if wave is not None and abs(ft - wave[2]) < 0.6 * wave[1]:
                continue
            p = p + rf.dbm2w(pt - comp) * np.exp(-4 * np.log(2) * ((f - ft) / rbw) ** 2)
        if wave is not None:
            vo, fs, fc = wave
            X = np.fft.fftshift(np.fft.fft(vo)) / vo.size
            fx = fc + np.fft.fftshift(np.fft.fftfreq(vo.size, 1 / fs))
            psd = np.abs(X) ** 2 / (fs / vo.size)  # W/Hz
            k = max(1, int(rbw / (fs / vo.size)))
            psd = np.convolve(psd, np.ones(k) / k, mode="same")
            p = p + np.interp(f, fx, psd, left=0, right=0) * rbw * 10 ** (-comp / 10)
        jitter = self.bench.rng.normal(0, 5.6 / np.sqrt(max(self.avg * self.rbw / max(self.vbw, 1), 1)), f.size)
        noise_frac = (nd * rbw * 1.06) / p
        return rf.w2dbm(p) + jitter * noise_frac + self.amp_error_db(self.center)

    def _do_san(self, tones, wave, comp):
        if self.span == 0:  # zero-span: time domain (10% pre-trigger relative to the trigger)
            t = np.linspace(0, self.swt, self.points)
            t0 = 0.1 * self.swt if self.trig == "EXT" else self.bench.rng.uniform(0, self.swt)
            p = self.bench.zero_span_trace(t - t0, self.center, self.bench.instruments["SG"])
            nd = self._noise_density_w(self.center) * self.rbw * 1.06
            sig = rf.dbm2w(p - comp) if p is not None else 0.0
            if p is not None:  # RBW time response (Gaussian): 10–90 % rise ≈ 0.35/RBW
                dt = t[1] - t[0]
                sig_t = 0.137 / self.rbw
                k = np.arange(-int(4 * sig_t / dt) - 1, int(4 * sig_t / dt) + 2) * dt
                g = np.exp(-0.5 * (k / sig_t) ** 2)
                amp = np.sqrt(sig)
                amp = np.convolve(np.pad(amp, (len(k) // 2, len(k) // 2), mode="edge"), g / g.sum(), mode="valid")[: t.size]
                sig = amp ** 2
            self.trace_f = t
            self.trace = rf.w2dbm(sig + nd) + self.amp_error_db(self.center) + self.bench.rng.normal(0, 0.05, t.size)
            return
        self.trace_f = np.linspace(self.center - self.span / 2, self.center + self.span / 2, self.points)
        self.trace = self._psd_trace(tones, wave, self.trace_f, comp)

    def _band_power_w(self, tones, wave, fc, bw):
        """Integrated power in [fc−bw/2, fc+bw/2] (W), including noise."""
        p = sum(rf.dbm2w(pt) for ft, pt in tones if abs(ft - fc) <= bw / 2 and (wave is None or abs(ft - wave[2]) > 0.6 * wave[1]))
        if wave is not None:
            vo, fs, f0 = wave
            X = np.fft.fft(vo) / vo.size
            fx = f0 + np.fft.fftfreq(vo.size, 1 / fs)
            p += np.sum(np.abs(X[np.abs(fx - fc) <= bw / 2]) ** 2)
        p += self._noise_density_w(fc) * bw
        return p

    def _do_chp(self, tones, wave, comp):
        p = self._band_power_w(tones, wave, self.center, self.chp_bw)
        self.result["chp"] = rf.w2dbm(p) - comp + self.amp_error_db(self.center)

    def _do_acp(self, tones, wave, comp):
        main = self._band_power_w(tones, wave, self.center, self.acp_bw)
        lo = self._band_power_w(tones, wave, self.center - self.acp_off, self.acp_bw)
        hi = self._band_power_w(tones, wave, self.center + self.acp_off, self.acp_bw)
        m = rf.w2dbm(main)
        self.result["acp"] = [m - comp + self.amp_error_db(self.center), rf.w2dbm(lo) - m, rf.w2dbm(hi) - m]

    def _tone_power(self, tones, f, tol=None):
        tol = tol or max(self.rbw, 1e3)
        pw = sum(rf.dbm2w(p) for ft, p in tones if abs(ft - f) <= tol)
        pw += self._noise_density_w(f) * self.rbw * 1.06
        return rf.w2dbm(pw)

    def _do_harm(self, tones, wave, comp):
        f0 = self.center
        fund = self._tone_power(tones, f0) - comp + self.amp_error_db(f0)
        out = [fund]
        for n in range(2, self.n_harm + 1):
            fn = n * f0
            if fn > self.F_MAX:
                out.append(NAN)
                continue
            out.append(self._tone_power(tones, fn) + self.amp_error_db(fn) - fund)
        self.result["harm"] = out

    def _do_toi(self, tones, wave, comp):
        near = [(f, p) for f, p in tones if abs(f - self.center) <= self.span / 2]
        if len(near) < 2:
            raise SCPIError(-221, "TOI: two tones not found in span")
        a, b = sorted(sorted(near, key=lambda t: -t[1])[:2])
        df = b[0] - a[0]
        tl = self._tone_power(tones, a[0]) - comp + self.amp_error_db(a[0])
        tu = self._tone_power(tones, b[0]) - comp + self.amp_error_db(b[0])
        il = self._tone_power(tones, a[0] - df) + self.amp_error_db(a[0])
        iu = self._tone_power(tones, b[0] + df) + self.amp_error_db(b[0])
        toi = min(tl + (tl - il) / 2, tu + (tu - iu) / 2)
        self.result["toi"] = [tl, tu, il, iu, toi]

    def _do_evm(self, tones, wave, comp):
        sg = self.bench.instruments["SG"]
        if wave is None:
            raise SCPIError(-221, "EVM: no modulated signal at input (SG OFDM off or not routed)")
        if self.evm_mod not in ("AUTO", sg.mod_type):
            raise SCPIError(-221, f"EVM: modulation mismatch (SA {self.evm_mod}, signal {sg.mod_type})")
        if abs(self.center - sg.freq) > 1e3:
            raise SCPIError(-221, "EVM: center frequency does not match carrier")
        vo, fs, _ = wave
        ref = sg.ofdm_reference()
        r = self.bench.rng
        n0 = self._noise_density_w(self.center) * fs
        y = vo + (r.standard_normal(vo.size) + 1j * r.standard_normal(vo.size)) * np.sqrt(n0 / 2)
        if comp > 0:
            y = y * 10 ** (-comp / 20)
        seg = np.stack([y[i * ref["hop"] + ref["off"]: i * ref["hop"] + ref["off"] + sg.N_FFT] for i in range(sg.N_SYM)])
        Y = np.fft.fft(seg, axis=1)[:, ref["bins"]]
        X = ref["sym"]
        g = np.sum(Y * np.conj(X)) / np.sum(np.abs(X) ** 2)  # common gain/phase equalization
        err = Y / g - X
        evm = np.sqrt(np.mean(np.abs(err) ** 2) / np.mean(np.abs(X) ** 2))
        peak = np.sqrt(np.max(np.abs(err) ** 2) / np.mean(np.abs(X) ** 2))
        pwr = rf.w2dbm(np.mean(np.abs(vo) ** 2)) - comp + self.amp_error_db(self.center)
        self.result["evm"] = [100 * evm, 100 * peak, -20 * np.log10(max(evm, 1e-9)), pwr]

    # ----------------------------------------------------- noise figure (Y-factor)
    def _enr(self, f):
        ns = self.bench.active_ns()
        if self.enr_auto:
            if not ns.connected_smart:
                raise SCPIError(-221, "ENR auto: smart noise source not detected")
            return ns.enr_table_value(f)
        return self.enr_spot

    def _y_powers(self, f):
        bench, ns = self.bench, self.bench.active_ns()
        if bench.receiver != "SA" or bench.source not in ("NS", "NS2"):
            raise SCPIError(-221, "NFIG: route noise source (A=2 HIGH or A=4 LOW) and SA (B=1)")
        if not (ns.F_MIN * 0.99 <= f <= ns.F_MAX * 1.01):
            raise SCPIError(-221, f"NFIG: {f/1e9:.3f} GHz outside noise source range {ns.F_MIN/1e9:g}–{ns.F_MAX/1e9:g} GHz")
        enr_true = ns.enr_true(f)
        t_sa = self.sa_noise_temp(f)
        b = self.nf_bw
        jit = 1 / np.sqrt(b * 0.01 * self.avg)
        nh = rf.K_B * b * (bench.receiver_noise_temp(f, True, enr_true) + t_sa) * (1 + self.bench.rng.normal(0, jit))
        nc = rf.K_B * b * (bench.receiver_noise_temp(f, False, enr_true) + t_sa) * (1 + self.bench.rng.normal(0, jit))
        return nh, nc

    def _nf_cal(self):
        f = self.nf_freq
        if self.bench.route["D"] != 2:
            raise SCPIError(-221, "NFIG cal: select THRU (D=2) path")
        nh, nc = self._y_powers(f)
        enr = 10 ** (self._enr(f) / 10)
        y = nh / nc
        f2 = enr / (y - 1)  # referred to T0 (Tcold = T0)
        g2 = (nh - nc) / (rf.K_B * self.nf_bw * enr * rf.T0)  # system 'gain' (kTB-normalized)
        self.nf_cal = {"f": f, "F2": f2, "G2": g2}
        self.bench.clock.advance(2.0)

    def _do_nfig(self, tones, wave, comp):
        f = self.nf_freq
        nh, nc = self._y_powers(f)
        enr = 10 ** (self._enr(f) / 10)
        y = nh / nc
        f12 = enr / (y - 1)
        if self.nf_cal is None or abs(self.nf_cal["f"] - f) > 1:
            self.push_error(SCPIError(-221, "NFIG: uncorrected (run NFIG:CAL:INIT at this frequency)"))
            self.result["nfig"] = [10 * np.log10(f12), NAN]
            return
        g12 = (nh - nc) / (rf.K_B * self.nf_bw * enr * rf.T0)
        g1 = g12 / self.nf_cal["G2"]
        f1 = f12 - (self.nf_cal["F2"] - 1) / g1
        lb = 10 ** (self.loss_before / 10)
        f1 = f1 / lb  # input loss compensation
        self.result["nfig"] = [10 * np.log10(max(f1, 1e-3)), 10 * np.log10(max(g1, 1e-12))]

    # ----------------------------------------------------- markers
    def _mk_peak(self, a, s):
        self.require_complete()
        if not self.trace.size or not np.any(self.trace):
            raise SCPIError(-230, "no trace data (INIT first)")
        i = int(np.argmax(self.trace))
        self.markers[s[1]] = (self.trace_f[i], self.trace[i])

    def _mk_set(self, a, s):
        f = parse_number(a[0], self.F_MIN, self.F_MAX)
        self.markers[s[1]] = (f, None)

    def _mk_y(self, a, s):
        self.require_complete()
        f, y = self.markers.get(s[1], (self.center, None))
        if y is None:
            if not self.trace_f.size or not (self.trace_f[0] <= f <= self.trace_f[-1]):
                raise SCPIError(-222, "marker outside trace")
            y = float(np.interp(f, self.trace_f, self.trace))
        return fmt(y)
