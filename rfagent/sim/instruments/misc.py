"""가상 장비: PSU, 전력계, 잡음원, 온도챔버(비 SCPI), 임피던스 튜너, 스위치 매트릭스, DUT 제어기."""
from __future__ import annotations

import re

import numpy as np

from .. import rf
from ..core import SCPIError, SCPIInstrument, fmt, parse_bool, parse_number


def parse_chlist(tok: str, n: int) -> list[int]:
    """'(@1)', '(@1,3)', '(@1:3)' → [1,3]. 없으면 SCPIError."""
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
    """Keysight N6705C 급 DC 전원 분석기 4모듈:
    CH1 0–8 V/5 A(저전압 드레인), CH2 0–30 V/3 A(중전압), CH3 0–60 V/3 A(고전압 GaN), CH4 −15…+15 V/0.5 A(게이트·음전원).
    배선은 부품 프로파일의 핀→채널 정의를 따른다."""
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


# ============================================================ 전력계
class PowerMeter(SCPIInstrument):
    """Keysight N1914A(2채널) + N8487A 급 열전대 센서: 50 MHz–50 GHz, −35…+20 dBm, 손상 +23 dBm.
    채널1(A): 수신 경로(스위치 B=2).  채널2(B): DUT 입력단 20 dB 방향성 결합기(입력 전력 모니터).
    교정계수(CF)는 SENS<n>:FREQ 에 맞춰 적용 → 주파수 미설정 시 오차. 영점 미실시 시 저전력 오프셋(+3 nW)."""
    IDN = "Keysight Technologies,N1914A-SIM,MY00000002,A2.01.07"
    kind = "pm"
    F_MIN, F_MAX, P_MIN, P_MAX, DAMAGE = 50e6, 50e9, -35.0, 20.0, 23.0
    COUPLING_DB = 20.0  # 공칭 결합도 (실제는 주파수에 따라 ±0.15 dB)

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
        """센서 실제 응답(dB): 주파수에 따라 최대 ~0.7 dB 변동."""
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
        # DUT 입력면 입사 전력(소스 튜너 이후) − 결합도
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


# ============================================================ 잡음원
class NoiseSource(SCPIInstrument):
    """스마트 잡음원. NS = Keysight 346CK01 급(1–50 GHz, ENR ≈ 13–21 dB),
    NS2 = 346B 급(10 MHz–18 GHz, ENR ≈ 15 dB, 저대역 LNA 용). SA 의 28 V 출력으로 ON/OFF."""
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
        return self.enr_table_value(f) + 0.05 * np.sin(f / 4e9)  # 교정 불확도 ±0.05 dB


# ============================================================ 온도챔버 (비 SCPI)
class TempChamber(SCPIInstrument):
    """ESPEC SU 급 온도챔버: −70…+180 °C, 가열 3.5 °C/min, 냉각 2.5 °C/min.
    SCPI 가 아닌 자체 ASCII 프로토콜:
      'TEMP?' → '현재,설정,상한,하한'   'TEMP, S<값>' 설정   'MODE, CONSTANT|STANDBY|OFF'   'MODE?'   'MON?' → '온도,습도,모드,알람수'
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
        if abs(err) < 2:  # 목표 근처 1차 수렴 + ±0.1 °C 제어 리플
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


# ============================================================ 임피던스 튜너
class ImpedanceTuner(SCPIInstrument):
    """Focus 자동 튜너 2세트 (TUNer1=소스, TUNer2=로드). 스위치 T 로 선택:
    T=1 HIGH: CCMT 6–50 GHz |Γ|max 0.85,  T=2 LOW: CCMT 0.4–8 GHz |Γ|max 0.9.
    위치 정밀도 ±0.01, 이동 시간 0.5–2 s. LOSS? 는 특성 데이터 기반 삽입손실(오차 ±0.05 dB)."""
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


# ============================================================ 스위치 매트릭스
class SwitchMatrix(SCPIInstrument):
    """Keysight L4491A + 87106/87104 급 DC–40 GHz 스위치 매트릭스.
      A(소스): 1=SG 2=잡음원 HIGH 3=VNA P1 4=잡음원 LOW      B(수신): 1=SA 2=전력계 3=VNA P2
      C(DUT 출력 포트 → 출력 경로): k → DUT 포트 k+1 (1–8)    D: 1=DUT 소켓 2=THRU
      E(출력 패드): 1=직결 2=20 dB/10 W 3=40 dB/50 W          F/G(VNA P3/P4 → DUT 포트 k+1, 0=미연결)
      T(튜너 세트): 1=HIGH 6–50 GHz 2=LOW 0.4–8 GHz     H(SG 구동 증폭기): 1=직결 2=부스터(30 dB, Psat +37 dBm)
    ROUTe:PATH <grp>,<n>   ROUTe:PATH? <grp>   ROUTe:PATH:LOSS? C,<n>,<f>   ROUTe:PATH:LOSS? A,2|4,<f> (특성 데이터)"""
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
                pass  # THRU 로 우회해도 DUT 바이어스는 유지됨(소켓은 RF 만 분리)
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
        if g == "A" and n in (2, 4):  # 잡음원 경로 (NF 손실 보상용)
            key = "NS" if n == 2 else "NS2"
            return fmt(float(self.bench._path_loss_db(key, f)[0]) + self.bench.tuner_loss_db(1, f)[0] + 0.02)
        raise SCPIError(-221, "characterized loss available for C paths and A2/A4 (noise sources) only; calibrate other paths")


# ============================================================ DUT 제어기
class DUTController(SCPIInstrument):
    """DUT 보드 제어기(디지털 I/O 8비트 + DAC 2채널 + 소켓 핸들러 + 보드 온도 센서).
      CTRL:WORD <n>            디지털 제어 워드 (위상/감쇠 상태, 스위치 경로 번호). CTRL:WORD?
      CTRL:DAC1 <V>  (0–15 V)  아날로그 제어 1 (아날로그 위상변위기)
      CTRL:DAC2 <V>  (−5–0 V)  아날로그 제어 2 (VVA)
      CTRL:STEP <from>,<to>    워드 전환 이벤트 생성(SA zero-span 외부 트리거와 동기)
      FIXTure:MOUNt "<P/N>","<serial>"   소켓 부품 교체(모든 PSU 출력 OFF 상태에서만)
      FIXTure:ID?              장착 부품 "P/N,serial"
      TEMPerature:BOARd?       보드 열전대 (±0.3 °C)"""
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
