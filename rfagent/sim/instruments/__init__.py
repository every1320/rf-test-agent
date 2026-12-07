"""Virtual instrument registry. Address: SIM::<name>::INSTR."""
from .misc import DUTController, ImpedanceTuner, NoiseSource, PowerMeter, PowerSupply, SwitchMatrix, TempChamber
from .sa import SignalAnalyzer
from .sg import SignalGenerator
from .vna import NetworkAnalyzer

INSTRUMENT_CLASSES = {"VNA": NetworkAnalyzer, "SG": SignalGenerator, "SA": SignalAnalyzer, "PSU": PowerSupply,
                      "NS": NoiseSource, "PM": PowerMeter, "CHAMBER": TempChamber, "TUNER": ImpedanceTuner,
                      "SW": SwitchMatrix, "DUTCTRL": DUTController}


def build_instruments(bench):
    out = {}
    for name, cls in INSTRUMENT_CLASSES.items():
        out[name] = cls(bench, name)
    out["NS2"] = NoiseSource(bench, "NS2", low_band=True)
    return out
