"""가상 측정 벤치 v2: 장비 ↔ 스위치 매트릭스 ↔ 튜너 ↔ DUT 소켓 ↔ 챔버.

토폴로지 (스위치 매트릭스 SW 가 모든 연결을 결정):
  소스 [A: 1=SG, 2=잡음원 HIGH(1–50 GHz), 3=VNA P1, 4=잡음원 LOW(10 MHz–18 GHz)]
    → 입력 경로 → 소스 튜너 [T: 1=HIGH 6–50 GHz, 2=LOW 0.4–8 GHz] → DUT 포트1 [D: 1=DUT 소켓, 2=THRU]
  DUT 출력 포트 선택 [C: k → DUT 포트 k+1] → 로드 튜너 → 패드 [E: 1=직결, 2=20 dB/10 W, 3=40 dB/50 W]
    → 출력 경로 → 수신 [B: 1=SA, 2=전력계, 3=VNA P2]
  SG 입력 경로 구동 증폭기 [H: 1=직결, 2=부스터 0.4–40 GHz, 30 dB, Psat +37 dBm] (고출력 PA 포화 구동용)
  VNA P3·P4 → DUT 포트 [F, G: 0=미연결, k → DUT 포트 k+1] (다포트 DUT: 스위치·디바이더 격리 측정)
  미선택 DUT 포트는 매트릭스 내부 50 Ω 로 종단된다.
바이어스: 부품 프로파일의 핀→PSU 채널 배선(CH1 0–8 V/5 A, CH2 0–30 V/3 A, CH3 0–60 V/3 A, CH4 ±15 V/0.5 A).
제어: DUT 제어기(디지털 워드, DAC1 0–15 V, DAC2 −5–0 V). 보드 전체가 온도챔버 안에 있다.
경로 손실은 '참값'으로만 존재하며, 측정자는 전력계/VNA 보정으로 알아내야 한다.
"""
from __future__ import annotations

import numpy as np

from . import rf
from .core import VirtualClock
from .dut import Amplifier, Thru, make_dut
from .dut.base import _gt

SOURCE_POS = {1: "SG", 2: "NS", 3: "VNA", 4: "NS2"}
RECV_POS = {1: "SA", 2: "PM", 3: "VNA"}
PADS = {1: (0.0, None), 2: (20.0, 40.0), 3: (40.0, 47.0)}  # (감쇠 dB, 정격 dBm)
TUNER_BANDS = {1: (6e9, 50e9), 2: (0.4e9, 8e9)}
BOOSTER = dict(f_lo=0.4e9, f_hi=40e9, gain_db=30.0, psat_dbm=37.0)  # 입력 경로 구동 증폭기 (H=2)


class EmptySocket(Thru):
    """DUT 미장착 소켓: 개방."""
    def sparams2(self, f):
        f = np.atleast_1d(f).astype(float)
        s = np.zeros((f.size, 2, 2), complex)
        s[:, 0, 0] = s[:, 1, 1] = 0.95
        s[:, 1, 0] = s[:, 0, 1] = 10 ** (-80 / 20)
        return s


class Bench:
    def __init__(self, seed: int = 1234, timeout_prob: float = 0.0, part: str | None = None, serial: str = "SN0001"):
        self.cfg = {"seed": seed, "timeout_prob": timeout_prob}
        self.rng = np.random.default_rng(seed)
        self.clock = VirtualClock()
        self.thru = Thru()
        self.socket = EmptySocket()
        self.mounted = None  # (pn, serial)
        self.route = {"A": 1, "B": 1, "C": 1, "D": 2, "E": 1, "F": 0, "G": 0, "T": 1, "H": 1}
        r = np.random.default_rng(seed + 99)
        self._ripple_ph = r.uniform(0, 2 * np.pi, 12)
        self._c_var = r.normal(0, 0.08, 8)
        self.tuner_gamma = {1: 0j, 2: 0j}
        self.pad_damaged = {2: False, 3: False}
        self.ambient = 25.0
        self.chamber_temp = 25.0
        self.board_temp = 25.0
        self.tau_board = 90.0
        self.clock.on_advance(self._thermal_step)
        self.chamber = None
        self.zs_event = None  # zero-span 트리거 이벤트 (from_word, to_word)
        from .instruments import build_instruments
        self.instruments = build_instruments(self)
        self.log: list[str] = []
        if part:
            self.mount(part, serial)

    # ------------------------------------------------------------ DUT 소켓
    def mount(self, pn: str, serial: str = "SN0001"):
        """소켓에 부품 장착(작업자/핸들러). 바이어스는 꺼진 상태로 시작."""
        psu = self.instruments.get("PSU")
        if psu and any(psu.ch[c]["on"] and psu.ch[c]["v"] != 0 for c in psu.ch):
            raise RuntimeError("hot-swap refused: turn all PSU outputs OFF before changing DUT")
        self.socket = make_dut(pn, serial)
        self.socket.temp_c = self.board_temp
        self.mounted = (self.socket.part.pn, serial)
        self.update_bias()
        return self.socket

    def _thermal_step(self, dt):
        if self.chamber is not None:
            self.chamber.thermal_step(dt)
        self.board_temp += (self.chamber_temp - self.board_temp) * (1 - np.exp(-dt / self.tau_board))
        self.socket.temp_c = self.board_temp

    @property
    def source(self):
        return SOURCE_POS.get(self.route["A"])

    @property
    def receiver(self):
        return RECV_POS.get(self.route["B"])

    def dut(self):
        return self.thru if self.route["D"] == 2 else self.socket

    @property
    def out_port(self):
        return 2 if self.route["D"] == 2 else self.route["C"] + 1

    def active_ns(self):
        return self.instruments["NS2" if self.route["A"] == 4 else "NS"]

    def update_bias(self):
        """PSU 출력·DUT 제어기 상태를 DUT 에 반영."""
        if getattr(self, "_bias_busy", False):
            return
        self._bias_busy = True
        try:
            d = self.socket
            psu = self.instruments.get("PSU")
            if d.part is not None and psu is not None:
                d.set_supplies({pin: psu.output_voltage(s["ch"]) for pin, s in d.part.supplies.items()})
        finally:
            self._bias_busy = False

    # ------------------------------------------------------------ 경로 '참값'
    def _path_loss_db(self, which: str, f):
        f = np.atleast_1d(f).astype(float)
        g = np.sqrt(f / 1e9)
        base = {"SG": (0.8, 0.35), "NS": (0.25, 0.05), "NS2": (0.25, 0.05), "VNA1": (0.9, 0.38),
                "SA": (1.0, 0.40), "PM": (1.1, 0.42), "VNA2": (0.9, 0.38), "VNA3": (1.0, 0.40), "VNA4": (1.05, 0.40)}[which]
        rip = 0.08 * np.sin(2 * np.pi * f / 1.3e9 + self._ripple_ph[len(which) % 12])
        return base[0] + base[1] * g + rip

    def _pos_loss_db(self, f, pos):
        f = np.atleast_1d(f).astype(float)
        return 0.3 + 0.03 * np.sqrt(f / 1e9) + self._c_var[(pos - 1) % 8]

    def path_c_loss_characterized(self, f, pos):
        return float(self._pos_loss_db(f, pos)[0] + 0.03 * np.sin(pos + f / 7e9))

    def _pad_db(self, f):
        e = self.route["E"]
        if e == 1:
            return 0.0
        att = PADS[e][0] + 0.2 * np.sin(np.atleast_1d(f) / 5e9) * (e - 1)
        return att + (3.0 if self.pad_damaged.get(e) else 0.0)

    def path_s(self, side: str, f):
        f = np.atleast_1d(f).astype(float)
        if side == "in":
            key = {"SG": "SG", "NS": "NS", "NS2": "NS2", "VNA": "VNA1"}[self.source]
            loss = self._path_loss_db(key, f)
        else:
            key = {"SA": "SA", "PM": "PM", "VNA": "VNA2"}[self.receiver]
            loss = self._path_loss_db(key, f) + self._pad_db(f)
            if self.route["D"] == 1 and self.socket.n_ports > 2:
                loss = loss + self._pos_loss_db(f, self.route["C"])
        return rf.line(f, loss, delay_s=4.5e-9, rho=0.05)

    def tuner_loss_db(self, n: int, f):
        f = np.atleast_1d(f).astype(float)
        a, b = (0.2, 0.05) if self.route["T"] == 1 else (0.1, 0.03)
        return a + b * np.sqrt(f / 1e9) + 0.8 * abs(self.tuner_gamma[n]) ** 2

    def tuner_s(self, n: int, f):
        f = np.atleast_1d(f).astype(float)
        g = self.tuner_gamma[n]
        a, b = (0.2, 0.05) if self.route["T"] == 1 else (0.1, 0.03)
        t = np.sqrt(1 - abs(g) ** 2) * 10 ** (-(a + b * np.sqrt(f / 1e9)) / 20) * np.exp(-2j * np.pi * f * 0.6e-9)
        s = np.zeros((f.size, 2, 2), complex)
        s[:, 0, 1] = s[:, 1, 0] = t
        dut_side, sys_side = (1, 0) if n == 1 else (0, 1)
        s[:, dut_side, dut_side] = g
        s[:, sys_side, sys_side] = -np.conj(g)
        return s

    # ------------------------------------------------------------ VNA (4-포트)
    def vna_ports(self):
        """VNA 포트(1..4) → DUT 포트 번호 (None=미연결)."""
        d = self.dut()
        n = d.n_ports
        m = {1: 1, 2: self.out_port if self.receiver == "VNA" else None}
        if self.source != "VNA":
            m[1] = None
        for vp, g in ((3, "F"), (4, "G")):
            k = self.route[g]
            m[vp] = (k + 1) if (k and self.route["D"] == 1 and k + 1 <= n) else None
        used = [v for v in m.values() if v]
        if len(used) != len(set(used)):
            raise ValueError("two VNA ports routed to the same DUT port")
        return m

    def vna_err_boxes(self, f):
        """VNA 포트별 오차 박스 (F,4,2,2): [0]=VNA측, [1]=DUT측."""
        f = np.atleast_1d(f).astype(float)
        e1 = rf.cascade(self.path_s("in", f), self.tuner_s(1, f)) if self.source == "VNA" else rf.line(f, self._path_loss_db("VNA1", f), 4.5e-9, 0.05)
        if self.receiver == "VNA":
            o = rf.cascade(self.tuner_s(2, f), self.path_s("out", f))
        else:
            o = rf.line(f, self._path_loss_db("VNA2", f), 4.5e-9, 0.05)
        e2 = o[:, ::-1, ::-1]
        e3 = rf.line(f, self._path_loss_db("VNA3", f) + self._pos_loss_db(f, max(self.route["F"], 1)), 5e-9, 0.05)
        e4 = rf.line(f, self._path_loss_db("VNA4", f) + self._pos_loss_db(f, max(self.route["G"], 1)), 5e-9, 0.05)
        return np.stack([e1, e2, e3, e4], axis=1)

    def vna_raw(self, f, port_power_dbm: float):
        """VNA 원시 4×4 S (경로·튜너 포함, 미보정)."""
        f = np.atleast_1d(f).astype(float)
        self.update_bias()
        pm = self.vna_ports()
        sd = self.dut_s_at_power(f, port_power_dbm)
        S = np.zeros((f.size, 4, 4), complex)
        for a in range(4):
            pa = pm[a + 1]
            if pa is None:
                S[:, a, a] = 0.85
                continue
            for b in range(4):
                pb = pm[b + 1]
                if pb is not None:
                    S[:, a, b] = sd[:, pa - 1, pb - 1]
        return embed(S, self.vna_err_boxes(f))

    def dut_s_at_power(self, f, port_power_dbm):
        d = self.dut()
        s = d.sparams_n(f).copy()
        if isinstance(d, Amplifier) and d.on:
            pin = port_power_dbm - self._path_loss_db("VNA1", f)
            for i, (fi, pi) in enumerate(zip(np.atleast_1d(f), pin)):
                cw = d.cw(fi, pi, 2, self.tuner_gamma[1], self.tuner_gamma[2])
                g_lin = abs(s[i, 1, 0])
                if g_lin > 0:
                    ratio = 10 ** ((cw["pout"] - pi) / 20) / g_lin
                    s[i, 1, 0] *= min(ratio, 1.0) * np.exp(1j * (np.deg2rad(cw["phase_deg"]) - np.angle(s[i, 1, 0])))
        else:
            d.check_input(port_power_dbm - 1.0)
        return s

    # ------------------------------------------------------------ 전력 경로 (SG → DUT → SA/PM)
    def _booster_on(self):
        return self.route["H"] == 2 and self.source == "SG"

    def _booster_gain_db(self, f):
        f = np.atleast_1d(f).astype(float)
        inband = (f >= BOOSTER["f_lo"]) & (f <= BOOSTER["f_hi"])
        return np.where(inband, BOOSTER["gain_db"] + 0.8 * np.sin(f / 4.1e9), -20.0)

    def booster_limit_w(self, v_w_sqrt):
        """부스터 출력 포화 (Rapp p=2) — 복소 포락선 √W."""
        ps = 1e-3 * 10 ** (BOOSTER["psat_dbm"] / 10)
        r = np.abs(v_w_sqrt) / np.sqrt(ps)
        return v_w_sqrt / (1 + r ** 6) ** (1 / 6)

    def dut_input_dbm(self, p_sg, f):
        """SG 설정 → DUT 입력면 전력(dBm), 부스터 포화 포함."""
        gin, _ = self._gains_db(np.array([f]))
        if not self._booster_on():
            return p_sg + gin[0]
        x = p_sg - self._path_loss_db("SG", f)[0] + self._booster_gain_db(f)[0]
        v = self.booster_limit_w(np.array([np.sqrt(1e-3 * 10 ** (x / 10))]))
        return rf.w2dbm(abs(v[0]) ** 2) - self.tuner_loss_db(1, f)[0]

    def _gains_db(self, f):
        key = {"SG": "SG", "NS": "NS", "NS2": "NS2", "VNA": "VNA1"}[self.source]
        gin = -self._path_loss_db(key, f) - self.tuner_loss_db(1, f)
        if self._booster_on():
            gin = gin + self._booster_gain_db(f)
        gout = rf.db20(self.path_s("out", f)[:, 1, 0]) - self.tuner_loss_db(2, f)
        return gin, gout

    def _check_pad(self, p_dut_out_dbm):
        e = self.route["E"]
        if e in (2, 3) and p_dut_out_dbm > PADS[e][1] and not self.pad_damaged[e]:
            self.pad_damaged[e] = True
            self.log.append(f"PAD{e} overpower {p_dut_out_dbm:.1f} dBm > {PADS[e][1]} dBm: attenuator damaged")

    def dut_cw(self, f: float, pin_dut_dbm: float):
        d = self.dut()
        gs, gl = self.tuner_gamma[1], self.tuner_gamma[2]
        r = d.cw(f, pin_dut_dbm, self.out_port, gs, gl)
        self._check_pad(r["pout"])
        return r["pout"], {2: r["h2"], 3: r["h3"]}, r["idd"]

    def receiver_tones(self, sg):
        self.update_bias()
        if self.source != "SG" or not sg.output_on or self.receiver not in ("SA", "PM"):
            return [], None
        f0, p0 = sg.freq, sg.power
        tones = []
        if sg.mode == "CW":
            gin, gout = self._gains_db(np.array([f0]))
            pout, harm, idd = self.dut_cw(f0, self.dut_input_dbm(p0, f0))
            tones.append((f0, pout + gout[0]))
            for n, ph in harm.items():
                if ph > -190:
                    tones.append((n * f0, ph + self._harm_out_gain(n * f0)))
            for n in (2, 3):
                fn = n * f0
                if fn < 70e9:
                    gi, go = self._gains_db(np.array([fn]))
                    s = self.dut().view(fn, self.out_port)[0, 1, 0]
                    tones.append((fn, p0 - 30 + gi[0] + rf.db20(s) + go[0]))
            return self._merge(tones), idd
        v, fs = sg.baseband()
        vo, idd = self.process_waveform(v, f0)
        n = v.size
        X = np.fft.fft(vo) / n
        fr = np.fft.fftfreq(n, 1 / fs)
        keep = np.abs(X) ** 2 > 1e-3 * 1e-15
        for k in np.nonzero(keep)[0]:
            tones.append((f0 + fr[k], rf.w2dbm(abs(X[k]) ** 2)))
        return self._merge(tones), idd

    def _harm_out_gain(self, fh):
        if fh > 70e9:
            return -200.0
        return float(-self._path_loss_db({"SA": "SA", "PM": "PM", "VNA": "VNA2"}[self.receiver], fh)[0]
                     - (0.2 + 0.05 * np.sqrt(fh / 1e9)) - np.atleast_1d(self._pad_db(fh))[0])

    @staticmethod
    def _merge(tones):
        out = {}
        for f, p in tones:
            key = round(f, 0)
            out[key] = rf.w2dbm(rf.dbm2w(p) + (rf.dbm2w(out[key]) if key in out else 0))
        return sorted(out.items())

    def process_waveform(self, v_sg, f0):
        gin, gout = self._gains_db(np.array([f0]))
        v = v_sg * 10 ** (gin[0] / 20)
        if self._booster_on():
            lt = 10 ** (-self.tuner_loss_db(1, f0)[0] / 20)
            v = self.booster_limit_w(v / lt) * lt
        d = self.dut()
        vo, idd = d.envelope(v, f0, self.out_port, self.tuner_gamma[1], self.tuner_gamma[2])
        self._check_pad(rf.w2dbm(np.mean(np.abs(vo) ** 2)))
        return vo * 10 ** (gout[0] / 20), idd

    def supply_current(self, ch: int):
        """PSU 채널 부하 전류(A): 해당 채널에 배선된 DUT 핀 전류 합."""
        d = self.socket
        if d.part is None:
            return 0.0
        idd_sig = None
        if self.route["D"] == 1 and isinstance(d, Amplifier) and self.source == "SG" and self.instruments["SG"].output_on \
                and self.receiver in ("SA", "PM"):
            idd_sig = self.receiver_tones(self.instruments["SG"])[1]
        return sum(d.supply_current(pin, idd_sig) for pin, s in d.part.supplies.items() if s["ch"] == ch)

    # ------------------------------------------------------------ 잡음
    def receiver_noise_temp(self, f, ns_hot: bool | None = None, enr_db: float = 0.0):
        self.update_bias()
        f = float(f)
        t_src = rf.T0
        if self.source in ("NS", "NS2") and ns_hot:
            t_src = rf.T0 * (1 + 10 ** (enr_db / 10))
        gin_db, gout_db = self._gains_db(np.array([f]))
        t = rf.lossy_noise_temp(t_src, 10 ** (gin_db[0] / 10))
        g, te = self.dut().noise_gain_and_te(f, self.out_port, self.tuner_gamma[1])
        t = g * (t + te)
        return rf.lossy_noise_temp(t, 10 ** (gout_db[0] / 10))

    # ------------------------------------------------------------ 스위칭 과도 (SA zero-span)
    def zero_span_trace(self, t, f, sg):
        """SA zero-span 입력 전력(dBm) 시간 파형. 트리거 = DUT 제어기 STEP 이벤트."""
        d = self.dut()
        if self.source != "SG" or not sg.output_on or self.receiver != "SA" or self.zs_event is None or not hasattr(d, "transient"):
            return None
        w0, w1, t_trig = self.zs_event
        gin, gout = self._gains_db(np.array([f]))
        pin = self.dut_input_dbm(sg.power, f)
        d.check_input(pin)
        a = d.transient(t, t_trig, f, w0, w1, self.out_port)
        return pin + 20 * np.log10(np.maximum(a, 1e-9)) + gout[0]


def embed(S, E):
    """포트별 오차 박스 E(F,N,2,2) 로 DUT S(F,N,N) 를 임베딩: Sm = E00 + E01·S·(I − E11·S)⁻¹·E10."""
    n = S.shape[1]
    I = np.eye(n)
    E00 = np.einsum("fi,ij->fij", E[:, :, 0, 0], I)
    E01 = np.einsum("fi,ij->fij", E[:, :, 0, 1], I)
    E10 = np.einsum("fi,ij->fij", E[:, :, 1, 0], I)
    E11 = np.einsum("fi,ij->fij", E[:, :, 1, 1], I)
    return E00 + E01 @ S @ np.linalg.inv(I - E11 @ S) @ E10


def deembed(Sm, E):
    """embed 의 역: A = E01⁻¹(Sm − E00)E10⁻¹, S = (I + A·E11)⁻¹·A."""
    n = Sm.shape[1]
    I = np.eye(n)
    E00 = np.einsum("fi,ij->fij", E[:, :, 0, 0], I)
    iE01 = np.einsum("fi,ij->fij", 1 / E[:, :, 0, 1], I)
    iE10 = np.einsum("fi,ij->fij", 1 / E[:, :, 1, 0], I)
    E11 = np.einsum("fi,ij->fij", E[:, :, 1, 1], I)
    A = iE01 @ (Sm - E00) @ iE10
    return np.linalg.inv(I + A @ E11) @ A
