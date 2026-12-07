"""Virtual instruments: PSU, power meter, noise sources, thermal chamber (non-SCPI), impedance tuners, switch matrix, DUT controller."""
from __future__ import annotations

import re

import numpy as np

from .. import rf
from ..core import SCPIError, SCPIInstrument, fmt, parse_bool, parse_number


def parse_chlist(tok: str, n: int) -> list[int]:
    """'(@1)', '(@1,3)', '(@1:3)' → [1,3]. SCPIError if missing."""
    m = re.match(r"^\(@([\d,:\s]+)\)$", tok.strip())
    if not m:
        raise SCPIError(-104, f"channel list '{tok}'")
    out = []
    for part in m.group(1).split(","):
        if ":" in part:
            a, b = (int(x) for x in part.split(":"))
            out += list(range(a, b + 1))
        else:
            out.append(int(part))
    if any(c < 1 or c > n for c in out):
        raise SCPIError(-222, f"channel {out}")
    return out


# ============================================================ PSU
class PowerSupply(SCPIInstrument):
    """Keysight N6705C-class DC power analyzer with 4 modules:
    CH1 0–8 V/5 A (low-voltage drain), CH2 0–30 V/3 A (mid voltage), CH3 0–60 V/3 A (high-voltage GaN), CH4 −15…+15 V/0.5 A (gate/negative supply).
    Wiring follows the pin → channel definitions in the part profile."""
    IDN = "Keysight Technologies,N6705C-SIM,MY00000001,D.03.02"
    kind = "psu"
    LIMITS = {1: (8.0, 5.0), 2: (30.0, 3.0), 3: (60.0, 3.0), 4: (15.0, 0.5)}
    BIPOLAR = {4}

    def __init__(self, bench, name="PSU"):
        super().__init__(bench, name)
        self.reset()
        A = self.add
        A("[SOURce]:VOLTage[:LEVel][:IMMediate][:AMPLitude]", self._set("v"), self._get("v"))
        A("[SOURce]:CURRent[:LEVel][:IMMediate][:AMPLitude]", self._set("i"), self._get("i"))
        A("[SOURce]:VOLTage:PROTection[:LEVel]", self._set("ovp"), self._get("ovp"))
        A("OUTPut[:STATe]", self._set_out, self._get("on"))
        A("MEASure[:SCALar]:VOLTage[:DC]", None, self._meas_v)
        A("MEASure[:SCALar]:CURRent[:DC]", None, self._meas_i)
        A("OUTPut:MODE", None, self._mode)
        A("OUTPut:PROTection:TRIPped", None, self._get("tripped"))
        A("OUTPut:PROTection:CLEar", lambda a, s: [self.ch[c].update(tripped=False) for c in self._chs(a[-1:])], None)

    def reset(self):
        super().reset()
        self.ch = {c: dict(v=0.0, i=0.1, ovp=lim[0] + 0.5, on=False, tripped=False) for c, lim in self.LIMITS.items()}

    def _chs(self, a):
        return parse_chlist(a[-1], 4) if a and a[-1].startswith("(@") else [1]

    def _set(self, key):
        def fn(a, s):
            chs = self._chs(a)
            for c in chs:
                vmax, imax = self.LIMITS[c]
                hi = {"v": vmax, "i": imax, "ovp": vmax + 1.0}[key]
                lo = {"v": -vmax if c in self.BIPOLAR else 0, "i": 0.001, "ovp": 0.5}[key]
                self.ch[c][key] = parse_number(a[0], lo, hi)
            self.bench.update_bias()
            self._check_ovp()
        return fn

    def _get(self, key):
        return lambda a, s: ",".join(fmt(self.ch[c][key]) for c in self._chs(a))

    def _set_out(self, a, s):
        on = parse_bool(a[0])
        for c in self._chs(a):
            self.ch[c]["on"] = on and not self.ch[c]["tripped"]
        self.bench.update_bias()
        self._check_ovp()

    def _check_ovp(self):
        for c, st in self.ch.items():
            if st["on"] and abs(st["v"]) > st["ovp"]:
                st["on"], st["tripped"] = False, True
                self.push_error(SCPIError(-200, f"CH{c} over-voltage protection tripped"))
        self.bench.update_bias()

    def output_voltage(self, c):
        st = self.ch[c]
        if not st["on"]:
            return 0.0
        return st["v"] * self._cc_factor(c)

    def _cc_factor(self, c):
        st = self.ch[c]
        if not st["on"] or st["v"] == 0 or getattr(self, "_in_cc", False):
            return 1.0
        self._in_cc = True
        try:
            demand = self.bench.supply_current(c)
        finally:
            self._in_cc = False
        return min(1.0, st["i"] / demand) if demand > 0 else 1.0

    def _meas_v(self, a, s):
        return ",".join(fmt(self.output_voltage(c) + self.bench.rng.normal(0, 1e-4)) for c in self._chs(a))

    def _meas_i(self, a, s):
        self.bench.update_bias()
        out = []
        for c in self._chs(a):
            i = min(self.bench.supply_current(c), self.ch[c]["i"]) if self.ch[c]["on"] else 0.0
            out.append(fmt(i + self.bench.rng.normal(0, 2e-5)))
        return ",".join(out)

    def _mode(self, a, s):
        return ",".join(("OFF" if not self.ch[c]["on"] else ("CC" if self._cc_factor(c) < 0.999 else "CV")) for c in self._chs(a))


# ============================================================ power meter
class PowerMeter(SCPIInstrument):
    """Keysight N1914A (2 channels) + N8487A-class thermocouple sensors: 50 MHz–50 GHz, −35…+20 dBm, damage at +23 dBm.
    Channel 1 (A): receive path (switch B=2).  Channel 2 (B): 20 dB directional coupler at the DUT input (input power monitor).
    The calibration factor (CF) follows SENS<n>:FREQ → error if the frequency is not set. Without zeroing, a low-power offset (+3 nW)."""
    IDN = "Keysight Technologies,N1914A-SIM,MY00000002,A2.01.07"
    kind = "pm"
    F_MIN, F_MAX, P_MIN, P_MAX, DAMAGE = 50e6, 50e9, -35.0, 20.0, 23.0
    COUPLING_DB = 20.0  # nominal coupling (±0.15 dB over frequency in practice)

    def __init__(self, bench, name="PM"):
        super().__init__(bench, name)
        self.damaged = {1: False, 2: False}
        self.reset()
        A = self.add
        A("[SENSe#]:FREQuency[:CW]", self._set_f, lambda a, s: fmt(self.freq[self._c(s)]))
        A("[SENSe#]:AVERage:COUNt", lambda a, s: self.avg.__setitem__(self._c(s), int(parse_number(a[0], 1, 1024))),
          lambda a, s: fmt(self.avg[self._c(s)]))
        A("CALibration#:ZERO:AUTO", lambda a, s: self._zero(self._c(s)), None)
        A("UNIT#:POWer", lambda a, s: None, lambda a, s: "DBM")
        A("INITiate#[:IMMediate]", lambda a, s: self.start_operation(0.05 * self.avg[self._c(s)]), None)
        A("FETCh#[:SCALar][:POWer][:AC]", None, lambda a, s: (self.require_complete(), self._read(self._c(s)))[1])
        A("READ#[:SCALar][:POWer][:AC]", None, lambda a, s: self._read(self._c(s)))
        A("MEASure#[:SCALar][:POWer][:AC]", None, lambda a, s: self._read(self._c(s)))
        A("COUPler:FACTor", None, lambda a, s: fmt(self.COUPLING_DB))

    def reset(self):
        super().reset()
        self.freq, self.avg, self.zeroed = {1: 50e6, 2: 50e6}, {1: 4, 2: 4}, {1: False, 2: False}

    def _c(self, s):
        c = s[0] if s else 1
        if c not in (1, 2):
            raise SCPIError(-113, "channel 1|2")
        return c

    def _set_f(self, a, s):
        self.freq[self._c(s)] = parse_number(a[0], self.F_MIN, self.F_MAX)

    def _zero(self, c):
        if self._tones(c):
            self.push_error(SCPIError(-221, f"CH{c} zero with RF applied: result invalid"))
            self.zeroed[c] = False
        else:
            self.zeroed[c] = True
        self.bench.clock.advance(8.0)

    @staticmethod
    def cal_factor_db(f):
        """Actual sensor response (dB): varies by up to ~0.7 dB over frequency."""
        return -0.1 - 0.012 * f / 1e9 + 0.15 * np.sin(f / 9e9)

    def coupling_true(self, f):
        return self.COUPLING_DB + 0.15 * np.sin(f / 6e9)

    def _tones(self, c):
        b = self.bench
        sg = b.instruments["SG"]
        if c == 1:
            return b.receiver_tones(sg)[0] if b.receiver == "PM" else []
        if b.source != "SG" or not sg.output_on:
            return []
        # incident power at the DUT input plane (after the source tuner) − coupling
        v, _ = sg.baseband()
        p = sg.power if sg.mode == "CW" else rf.w2dbm(np.mean(np.abs(v) ** 2))
        return [(sg.freq, b.dut_input_dbm(p, sg.freq) - self.coupling_true(sg.freq))]

    def _read(self, c):
        if self.damaged[c]:
            raise SCPIError(-240, f"sensor {c} damaged")
        tones = self._tones(c)
        p_true_dbm = rf.w2dbm(sum(rf.dbm2w(p) for _, p in tones) + 1e-15)
        if p_true_dbm > self.DAMAGE:
            self.damaged[c] = True
            raise SCPIError(-240, f"sensor {c} damaged: {p_true_dbm:.1f} dBm > +23 dBm")
        if p_true_dbm > self.P_MAX:
            self.push_error(SCPIError(-222, f"CH{c} over range"))
        sensed = sum(rf.dbm2w(p + self.cal_factor_db(f)) for f, p in tones) + 1e-12
        offset = 0.0 if self.zeroed[c] else 3e-9
        meas = rf.w2dbm(sensed + offset) - self.cal_factor_db(self.freq[c])
        noise = 0.01 / np.sqrt(self.avg[c]) + 1e-10 / max(sensed, 1e-12)
        return fmt(meas + self.bench.rng.normal(0, noise))


# ============================================================ noise sources
class NoiseSource(SCPIInstrument):
    """Smart noise sources. NS = Keysight 346CK01 class (1–50 GHz, ENR ≈ 13–21 dB),
    NS2 = 346B class (10 MHz–18 GHz, ENR ≈ 15 dB, for low-band LNAs). Switched ON/OFF by the SA's 28 V output."""
    IDN = "Keysight Technologies,346CK01-SNS-SIM,MY00000003,1.0"
    kind = "ns"
    F_MIN, F_MAX = 1e9, 50e9
    connected_smart = True

    def __init__(self, bench, name="NS", low_band=False):
        super().__init__(bench, name)
        self.on = False
        if low_band:
            self.IDN = "Keysight Technologies,346B-SNS-SIM,MY00000013,1.0"
            self.F_MIN, self.F_MAX = 10e6, 18e9
            self._tf = np.array([0.01, 0.1, 1, 4, 8, 12, 18]) * 1e9
            self._te = np.array([15.6, 15.4, 15.2, 15.0, 14.9, 14.7, 14.5])
        else:
            self._tf = np.array([1, 5, 10, 18, 26.5, 30, 40, 50]) * 1e9
            self._te = np.array([20.6, 16.2, 15.1, 14.9, 14.3, 14.0, 13.6, 13.1])
        self.add("ENR:TABLe", None, lambda a, s: ",".join(f"{f:.6E},{e:.3f}" for f, e in zip(self._tf, self._te)))
        self.add("ENR[:SPOT]", None, lambda a, s: fmt(self.enr_table_value(parse_number(a[0], self.F_MIN, self.F_MAX))))
        self.add("STATe", None, lambda a, s: fmt(self.on))

    def enr_table_value(self, f):
        return float(np.interp(f, self._tf, self._te))

    def enr_true(self, f):
        if not (self.F_MIN * 0.5 <= f <= self.F_MAX * 1.1):
            return 0.0
        return self.enr_table_value(f) + 0.05 * np.sin(f / 4e9)  # calibration uncertainty ±0.05 dB


# ============================================================ thermal chamber (non-SCPI)
class TempChamber(SCPIInstrument):
    """ESPEC SU-class thermal chamber: −70…+180 °C, heating 3.5 °C/min, cooling 2.5 °C/min.
    Own ASCII protocol, not SCPI:
      'TEMP?' → 'current,setpoint,upper,lower'   'TEMP, S<value>' set   'MODE, CONSTANT|STANDBY|OFF'   'MODE?'   'MON?' → 'temp,humidity,mode,alarms'
    """
    IDN = "ESPEC,SU-662-SIM,00000004,1.10"
    kind = "chamber"
    T_MIN, T_MAX = -70.0, 180.0

    def __init__(self, bench, name="CHAMBER"):
        self.bench = bench
        self.name = name
        self.errors, self.remote_log = [], []
        self.op_pending = False
        self.setpoint, self.mode = 25.0, "STANDBY"
        self.upper, self.lower = 155.0, -65.0
        bench.chamber = self

    def thermal_step(self, dt):
        b = self.bench
        target = self.setpoint if self.mode == "CONSTANT" else (b.ambient if self.mode == "OFF" else b.chamber_temp)
        err = target - b.chamber_temp
        rate = (3.5 if err > 0 else 2.5) / 60.0
        step = np.clip(err, -rate * dt, rate * dt)
        b.chamber_temp += step
        if abs(err) < 2:  # first-order convergence near the target + ±0.1 °C control ripple
            b.chamber_temp += (target - b.chamber_temp) * (1 - np.exp(-dt / 20))

    def handle(self, msg: str):
        self.remote_log.append(msg)
        m = msg.strip().upper()
        b = self.bench
        if m == "*IDN?" or m == "ROM?":
            return self.IDN
        if m == "TEMP?":
            return f"{b.chamber_temp + b.rng.normal(0, 0.05):.1f},{self.setpoint:.1f},{self.upper:.1f},{self.lower:.1f}"
        if m == "MON?":
            return f"{b.chamber_temp:.1f},0,{self.mode},0"
        if m == "MODE?":
            return self.mode
        mm = re.match(r"^TEMP,\s*S\s*([+-]?\d+(\.\d+)?)$", m)
        if mm:
            t = float(mm.group(1))
            if not (self.lower <= t <= self.upper):
                return "NA:DATA OUT OF RANGE"
            self.setpoint = t
            return "OK: TEMP, S%.1f" % t
        mm = re.match(r"^MODE,\s*(CONSTANT|STANDBY|OFF)$", m)
        if mm:
            self.mode = mm.group(1)
            return "OK: MODE, " + self.mode
        return "NA:COMMAND"


# ============================================================ impedance tuners
class ImpedanceTuner(SCPIInstrument):
    """Two Focus automatic tuner sets (TUNer1 = source, TUNer2 = load). Selected with switch T:
    T=1 HIGH: CCMT 6–50 GHz |Γ|max 0.85,  T=2 LOW: CCMT 0.4–8 GHz |Γ|max 0.9.
    position accuracy ±0.01, move time 0.5–2 s. LOSS? returns insertion loss from characterization data (±0.05 dB error)."""
    IDN = "Focus Microwaves,CCMT-5050-SIM,00000005,3.2"
    kind = "tuner"
    F_MIN, F_MAX, GMAX = 6e9, 50e9, 0.85

    def __init__(self, bench, name="TUNER"):
        super().__init__(bench, name)
        self.freq = {1: None, 2: None}
        self.add("TUNer#:FREQuency", self._set_f, lambda a, s: fmt(self.freq[s[0]] or 0.0))
        self.add("TUNer#:GAMMa", self._set_g, self._get_g)
        self.add("TUNer#:INITialize", self._init, None)
        self.add("TUNer#:LOSS", None, self._loss)

    def _n(self, s):
        if s[0] not in (1, 2):
            raise SCPIError(-113, "TUNer1|TUNer2")
        return s[0]

    def _band(self):
        return {1: (6e9, 50e9, 0.85), 2: (0.4e9, 8e9, 0.9)}[self.bench.route["T"]]

    def _set_f(self, a, s):
        lo, hi, _ = self._band()
        self.freq[self._n(s)] = parse_number(a[0], lo, hi)

    def _set_g(self, a, s):
        n = self._n(s)
        lo, hi, gmax = self._band()
        if self.freq[n] is None or not (lo <= self.freq[n] <= hi):
            raise SCPIError(-221, "set TUNer:FREQ first (within the selected tuner band)")
        mag = parse_number(a[0], 0, 1)
        ang = parse_number(a[1], -360, 360) if len(a) > 1 else 0.0
        if mag > gmax:
            raise SCPIError(-222, f"|Gamma| {mag:.2f} > {gmax}")
        r = self.bench.rng
        g = rf.polar(mag, ang) + (r.normal(0, 0.007) + 1j * r.normal(0, 0.007)) * (mag > 0)
        move = 0.5 + 1.5 * abs(g - self.bench.tuner_gamma[n])
        self.bench.tuner_gamma[n] = g
        self.start_operation(move)

    def _get_g(self, a, s):
        g = self.bench.tuner_gamma[self._n(s)]
        return f"{abs(g):.4f},{np.degrees(np.angle(g)):.2f}"

    def _init(self, a, s):
        n = self._n(s)
        self.bench.tuner_gamma[n] = 0j
        self.start_operation(2.0)

    def _loss(self, a, s):
        n = self._n(s)
        f = self.freq[n] or sum(self._band()[:2]) / 2
        return fmt(float(self.bench.tuner_loss_db(n, f)[0]) + 0.05 * np.sin(f / 5e9 + n))


# ============================================================ switch matrix
class SwitchMatrix(SCPIInstrument):
    """Keysight L4491A + 87106/87104-class DC–40 GHz switch matrix.
      A (source): 1=SG 2=noise source HIGH 3=VNA P1 4=noise source LOW      B (receiver): 1=SA 2=power meter 3=VNA P2
      C (DUT output port → output path): k → DUT port k+1 (1–8)    D: 1=DUT socket 2=THRU
      E (output pad): 1=direct 2=20 dB/10 W 3=40 dB/50 W          F/G (VNA P3/P4 → DUT port k+1, 0=not connected)
      T (tuner set): 1=HIGH 6–50 GHz 2=LOW 0.4–8 GHz     H (SG driver amplifier): 1=direct 2=booster (30 dB, Psat +37 dBm)
    ROUTe:PATH <grp>,<n>   ROUTe:PATH? <grp>   ROUTe:PATH:LOSS? C,<n>,<f>   ROUTe:PATH:LOSS? A,2|4,<f> (characterization data)"""
    IDN = "Keysight Technologies,L4491A-SIM,MY00000006,1.05"
    kind = "switch"
    NPOS = {"A": (1, 4), "B": (1, 3), "C": (1, 8), "D": (1, 2), "E": (1, 3), "F": (0, 8), "G": (0, 8), "T": (1, 2), "H": (1, 2)}

    def __init__(self, bench, name="SW"):
        super().__init__(bench, name)
        self.add("ROUTe:PATH", self._set, lambda a, s: str(self.bench.route[self._grp(a)]))
        self.add("ROUTe:PATH:LOSS", None, self._loss)
        self.add("ROUTe:PATH:ALL", None, lambda a, s: ",".join(f"{k}{v}" for k, v in self.bench.route.items()))

    def _grp(self, a):
        if not a or a[0].upper() not in self.NPOS:
            raise SCPIError(-104, "switch group A|B|C|D|E|F|G|T|H")
        return a[0].upper()

    def _set(self, a, s):
        g = self._grp(a)
        lo, hi = self.NPOS[g]
        n = int(parse_number(a[1], lo, hi))
        if g == "D" and self.bench.route["D"] != n:
            psu = self.bench.instruments.get("PSU")
            if psu and any(psu.ch[c]["on"] for c in psu.ch) and n == 2:
                pass  # bypassing via THRU keeps the DUT bias on (the socket disconnects RF only)
        self.bench.route[g] = n
        self.bench.clock.advance(0.015)
        self.bench.update_bias()

    def _loss(self, a, s):
        g = self._grp(a)
        lo, hi = self.NPOS[g]
        n = int(parse_number(a[1], lo, hi))
        f = parse_number(a[2], 10e6, 40e9)
        if g == "C":
            return fmt(self.bench.path_c_loss_characterized(f, n))
        if g == "A" and n in (2, 4):  # noise-source path (for NF loss compensation)
            key = "NS" if n == 2 else "NS2"
            return fmt(float(self.bench._path_loss_db(key, f)[0]) + self.bench.tuner_loss_db(1, f)[0] + 0.02)
        raise SCPIError(-221, "characterized loss available for C paths and A2/A4 (noise sources) only; calibrate other paths")


# ============================================================ DUT controller
class DUTController(SCPIInstrument):
    """DUT board controller (8-bit digital I/O + 2 DAC channels + socket handler + board temperature sensor).
      CTRL:WORD <n>            digital control word (phase/attenuation state, switch path number). CTRL:WORD?
      CTRL:DAC1 <V>  (0–15 V)  analog control 1 (analog phase shifter)
      CTRL:DAC2 <V>  (−5–0 V)  analog control 2 (VVA)
      CTRL:STEP <from>,<to>    create a word-change event (synchronized with the SA zero-span external trigger)
      FIXTure:MOUNt "<P/N>","<serial>"   swap the socket part (only with every PSU output OFF)
      FIXTure:ID?              mounted part "P/N,serial"
      TEMPerature:BOARd?       board thermocouple (±0.3 °C)"""
    IDN = "SimLab,DUT-CTRL-2,00000007,2.0"
    kind = "dutctrl"

    def __init__(self, bench, name="DUTCTRL"):
        super().__init__(bench, name)
        A = self.add
        A("CTRL:WORD", self._word, lambda a, s: str(self.bench.socket.word))
        A("CTRL:DAC#", self._dac, lambda a, s: fmt(self.bench.socket.dac.get(s[0], 0.0)))
        A("CTRL:STEP", self._step, None)
        A("FIXTure:MOUNt", self._mount, None)
        A("FIXTure:ID", None, lambda a, s: ",".join(self.bench.mounted) if self.bench.mounted else "NONE")
        A("TEMPerature:BOARd", None, lambda a, s: f"{self.bench.board_temp + self.bench.rng.normal(0, 0.1) + 0.2:.2f}")

    def _word(self, a, s):
        self.bench.socket.word = int(parse_number(a[0], 0, 255))
        self.bench.clock.advance(1e-6)

    def _dac(self, a, s):
        ch = s[0]
        if ch not in (1, 2):
            raise SCPIError(-113, "DAC1|DAC2")
        lo, hi = (0.0, 15.0) if ch == 1 else (-5.0, 0.0)
        self.bench.socket.dac[ch] = parse_number(a[0], lo, hi)
        self.bench.clock.advance(1e-4)

    def _step(self, a, s):
        w0, w1 = int(parse_number(a[0], 0, 255)), int(parse_number(a[1], 0, 255))
        self.bench.zs_event = (w0, w1, 0.0)
        self.bench.socket.word = w1

    def _mount(self, a, s):
        if len(a) < 1:
            raise SCPIError(-109, 'FIXT:MOUN "<P/N>","<serial>"')
        pn = a[0].strip("'\"")
        serial = a[1].strip("'\"") if len(a) > 1 else "SN0001"
        try:
            self.bench.mount(pn, serial)
        except KeyError as e:
            raise SCPIError(-224, str(e))
        except RuntimeError as e:
            raise SCPIError(-221, str(e))
        self.bench.clock.advance(20.0)
