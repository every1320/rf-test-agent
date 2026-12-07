"""Safety guardrails: check for possible DUT or instrument damage against the part profile *before* any instrument command is sent.

Rules (no instruction can lift them)
 1. DUT input power <= recommended max = absolute max - 3 dB. Before path calibration, 0 dB loss is assumed (conservative).
 2. Receiver input (expected DUT output - pad - output path loss) <= SA +20 dBm, power meter +20 dBm, VNA +10 dBm.
    Pad ratings: 20 dB pad +40 dBm (10 W), 40 dB pad +47 dBm (50 W). The pad is chosen from the expected output.
 3. Bias: pin -> PSU channel from the profile, voltage range (within absolute max), current limit (within the pin limit).
    Depletion-mode devices with a gate: gate (pinch-off) -> drain -> gate nominal; reverse order when turning off.
    Bias is never changed while RF is on.
 4. Temperature: -40...+85 °C.  5. Tuner |Γ| <= 0.8; PA drive reduced by 3 dB at large mismatch.
 6. Switch hot switching: when changing paths with RF on, input stays below the hot-switching rating.
"""
from __future__ import annotations

from dataclasses import dataclass

RECEIVER_MAX = {"SA": 20.0, "PM": 20.0, "VNA": 10.0}
PADS = {1: (0.0, None), 2: (20.0, 40.0), 3: (40.0, 47.0)}
TEMP_RANGE = (-40.0, 85.0)
GAMMA_MAX = 0.8
PSU_CH_MAX = {1: (8.0, 5.0), 2: (30.0, 3.0), 3: (60.0, 3.0), 4: (15.0, 0.5)}


class SafetyError(Exception):
    """Guardrail block. The message contains the reason and the recommended action."""


def pin_recommended(part) -> float:
    a = part.abs_max.get("pin_dbm")
    if a is None and part.power_w:
        import math
        a = 10 * math.log10(part.power_w * 1e3)
    return (a if a is not None else 20.0) - 3.0


def gain_max_est(part) -> float:
    if part.category in ("pa", "lna"):
        return (part.spec_value("gain_db") or 20.0) + 3.0
    return 0.0


def pout_cap(part):
    if part.category in ("pa", "lna"):
        ps = part.spec_value("psat_dbm") or ((part.spec_value("op1db_dbm") or 20) + 3)
        return ps + 1.0
    return None


@dataclass
class Guard:
    enabled: bool = True

    def _fail(self, msg):
        if self.enabled:
            raise SafetyError(msg)

    # ------------------------------------------------------------ RF
    def expected_out(self, part, p_dut_in):
        p = p_dut_in + gain_max_est(part)
        cap = pout_cap(part)
        return min(p, cap) if cap is not None else p

    def rf_drive(self, part, p_dut_in: float, receiver: str | None, l_out: float | None, calibrated: bool, pad: int):
        note = "" if calibrated else " (path loss not calibrated -> 0 dB loss assumed; calibrating the path first adds margin equal to the real loss)"
        lim = pin_recommended(part)
        if p_dut_in > lim + 1e-9:
            self._fail(f"[DUT protection] {part.pn} expected input {p_dut_in:.1f} dBm > recommended max {lim:.1f} dBm (absolute max −3 dB){note}")
        p_out = self.expected_out(part, p_dut_in)
        pad_db, pad_rate = PADS[pad]
        if pad_rate is not None and p_out > pad_rate:
            self._fail(f"[instrument protection] pad {pad} expected input {p_out:.1f} dBm > rating {pad_rate:.0f} dBm — use the 40 dB/50 W pad (E=3)")
        if receiver:
            p_rx = p_out - (l_out if l_out is not None else pad_db)
            if p_rx > RECEIVER_MAX[receiver]:
                self._fail(f"[instrument protection] {receiver} expected input {p_rx:.1f} dBm > allowed {RECEIVER_MAX[receiver]:.1f} dBm"
                           f"{note if l_out is None else ''} — lower the drive or use a larger pad")

    @staticmethod
    def choose_pad(part, p_dut_in_max: float, receiver: str = "PM", margin: float = 3.0) -> int:
        """Smallest pad that fits the expected max output (receiver limit minus margin, pad rating)."""
        p_out = Guard().expected_out(part, p_dut_in_max)
        for pad in (1, 2, 3):
            att, rate = PADS[pad]
            if (rate is None or p_out <= rate - 1) and p_out - att <= RECEIVER_MAX[receiver] - margin:
                return pad
        raise SafetyError(f"[instrument protection] expected output {p_out:.1f} dBm exceeds even the 40 dB/50 W pad")

    # ------------------------------------------------------------ bias
    def bias(self, part, pin: str, v: float, ilim: float):
        s = part.supplies.get(pin)
        if s is None:
            self._fail(f"[bias] {part.pn} has no pin {pin} (available: {list(part.supplies)})")
            return
        vmin = s.get("min", 0.0 if s["nom"] >= 0 else s["nom"] * 1.5)
        vmax = s.get("max", s["nom"] * 1.1)
        if not (vmin - 1e-9 <= v <= vmax + 1e-9):
            self._fail(f"[bias] {part.pn} {pin} {v:.2f} V is outside the allowed range {vmin:g}…{vmax:g} V (datasheet absolute max)")
        if s["nom"] > 0 and v > 0.97 * vmax and v > s["nom"]:
            self._fail(f"[bias] {part.pn} {pin} {v:.2f} V is too close to the absolute max {vmax:g} V (3 % margin)")
        if ilim > s.get("i_lim", 1.0) * 1.05:
            self._fail(f"[bias] {pin} current limit {ilim:.3f} A > pin limit {s.get('i_lim')} A")
        vch, ich = PSU_CH_MAX[s["ch"]]
        if abs(v) > vch or ilim > ich:
            self._fail(f"[bias] exceeds PSU CH{s['ch']} range ({vch} V/{ich} A)")

    def gate_sequence(self, part, drain_on_request: bool, gate_v: float | None):
        g = part.gate_pin
        if g is None or not drain_on_request:
            return
        vp = part.supplies[g]["vp"]
        if gate_v is None or gate_v > 0.25 * vp:
            self._fail(f"[sequence] {part.pn} is a depletion-mode (negative-gate) device. Apply the gate ({g}) near pinch-off before turning on the drain")

    def sequence_bias_change(self, rf_on: bool, part):
        if rf_on and part is not None and part.supplies:
            self._fail("[sequence] Bias cannot change while RF is on. RF OFF -> change bias -> RF ON")

    # ------------------------------------------------------------ other
    def temperature(self, t: float):
        if not (TEMP_RANGE[0] <= t <= TEMP_RANGE[1]):
            self._fail(f"[temperature] {t:.1f} °C is outside the DUT operating range {TEMP_RANGE[0]}…{TEMP_RANGE[1]} °C")

    def tuner(self, part, mag: float, p_dut_in: float):
        if mag > GAMMA_MAX:
            self._fail(f"[tuner] |Γ| {mag:.2f} > {GAMMA_MAX} (tuner loss / oscillation risk)")
        if part.category == "pa" and mag > 0.5 and p_dut_in > pin_recommended(part) - 3:
            self._fail(f"[DUT protection] at large mismatch (|Γ|={mag:.2f}) reduce PA input to {pin_recommended(part) - 3:.1f} dBm or less")

    def hot_switch(self, part, rf_on: bool, p_dut_in: float | None):
        lim = part.abs_max.get("pin_hot_dbm")
        if rf_on and lim is not None and p_dut_in is not None and p_dut_in > lim - 3:
            self._fail(f"[DUT protection] hot-switching input {p_dut_in:.1f} dBm > recommended {lim - 3:.1f} dBm (hot-switching rating −3 dB)")

    def dac(self, part, ch: int, v: float):
        c = part.control or {}
        if c.get("type") == "analog" and c.get("dac") == ch:
            lo = part.abs_max.get("vctl_min", c["v_min"])
            if not (min(lo, c["v_min"]) - 1e-9 <= v <= c["v_max"] + 1e-9):
                self._fail(f"[control] DAC{ch} {v:.2f} V is outside the {part.pn} control range {c['v_min']}…{c['v_max']} V")
