"""English labels for the GUI (core tool messages stay as they are; the LLM answers in the user's language)."""
from __future__ import annotations

CAT_SHORT = {"pa": "PA", "lna": "LNA", "filter": "Filter", "phase_shifter": "Phase", "switch": "Switch",
             "attenuator": "Atten.", "divider": "Divider"}
CAT_EN = {"pa": "Power amplifier (PA)", "lna": "Low-noise amplifier (LNA)", "filter": "Filter", "phase_shifter": "Phase shifter",
          "switch": "RF switch", "attenuator": "Attenuator", "divider": "Power divider"}

ROUTINE_EN = {
    "cal_vna": "VNA calibration (ECal 2/4-port)", "cal_power_path": "Power-path loss calibration",
    "dc_bias": "Bias on & DC current", "amp_bias_tune": "Gate-bias tuning (target Idq)",
    "amp_sparams": "Small-signal S-parameters & stability", "amp_nf": "Noise figure (Y-factor)",
    "amp_noise_params": "Noise parameters (source-pull)", "amp_power_sweep": "CW power sweep (P1dB, Psat, PAE)",
    "amp_amam_ampm": "AM-AM / AM-PM", "amp_freq_sweep": "Gain & high-drive output vs frequency", "amp_harmonics": "Harmonics",
    "amp_imd3": "Two-tone IMD (IMD3, OIP3, IIP3)", "amp_evm_aclr": "Modulated (EVM, ACLR, OFDM)",
    "amp_loadpull": "Load-pull (Pout & PAE contours)", "set_temperature": "Set chamber temperature",
    "temp_sweep": "Temperature sweep (repeat another item)", "spectrum": "Spectrum capture", "sparams": "S-parameters (2-port view)",
    "filter_sparams": "Filter passband, return loss & rejection", "filter_group_delay": "Filter group delay",
    "ps_states": "Digital phase states (all states)", "ps_analog": "Analog phase curve (phase vs control V)",
    "sw_sparams": "Switch IL, isolation & return loss per path", "sw_switching_time": "Switching time (SA zero-span)",
    "ctrl_linearity": "Control-device linearity (P0.1dB, P1dB, IIP3)", "att_states": "Digital attenuation states (all states)",
    "att_vva": "VVA curve (attenuation vs control V)", "div_sparams": "Divider S-parameters (split loss, unbalance, isolation)"}

_KO: list = []  # all core strings are English now; kept for compatibility


def tr(s: str) -> str:
    for a, b in _KO:
        s = s.replace(a, b)
    return s


def sheet_md(v: dict) -> str:
    """Plan sheet (tools.sheet_view output) as English markdown."""
    L = [f"**Plan {v['plan_id']} — {tr(v['title'])} — {v['part']}**", ""]
    for s in v["steps"]:
        cond = ", ".join(tr(c) for c in s["key_conditions"]) or "—"
        L.append(f"{s['no']}. **{ROUTINE_EN.get(s['routine'], s['routine'])}** (`{s['routine']}`)  \n"
                 f"   conditions: {cond}  \n   bench: {tr(s['equipment']) or '—'}")
    if v["gaps"]:
        L += ["", f"*Proposed values (not given by you):* {', '.join(v['gaps'])}"]
    sc = v.get("spec_conditions") or {}
    if sc:
        L += ["", f"*Datasheet test conditions:* {sc}"]
    return "\n".join(L)
