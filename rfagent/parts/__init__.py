"""Part profile (YAML) loader.

Each part = datasheet specs (specs, test conditions cond, source) + nominal simulator model (model) + unit spread (sigma)
+ list of assumed values (assumed). Datasheet values are kept separate from the hidden per-unit truth (seeded by serial number).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

DIR = Path(__file__).parent
CATEGORIES = {
    "pa": "Power amplifier (PA)", "lna": "Low-noise amplifier (LNA)", "filter": "Filter", "phase_shifter": "Phase shifter",
    "switch": "RF switch", "attenuator": "Attenuator", "divider": "Power divider",
}
DRAIN_PINS = ("VDD", "VD")


@dataclass
class Part:
    pn: str
    mfr: str
    category: str
    title: str
    status: str
    datasheet: str
    ds_rev: str
    band: tuple
    supplies: dict = field(default_factory=dict)
    control: dict = field(default_factory=dict)
    abs_max: dict = field(default_factory=dict)
    cond: dict = field(default_factory=dict)
    specs: dict = field(default_factory=dict)
    model: dict = field(default_factory=dict)
    assumed: list = field(default_factory=list)
    sigma: dict = field(default_factory=dict)
    power_w: float | None = None
    extra: dict = field(default_factory=dict)

    # ---------------------------------------------------------- lookup
    @property
    def n_ports(self) -> int:
        if self.category == "switch":
            return 1 + int(self.model["throws"])
        if self.category == "divider":
            return 1 + int(self.model["ways"])
        return 2

    @property
    def n_out(self) -> int:
        return self.n_ports - 1

    @property
    def active(self) -> bool:
        return self.category in ("pa", "lna")

    @property
    def gate_pin(self):
        for k, s in self.supplies.items():
            if s.get("gate"):
                return k
        return None

    @property
    def drain_pin(self):
        for k in self.supplies:
            if k in DRAIN_PINS:
                return k
        return next((k for k, s in self.supplies.items() if not s.get("gate") and s.get("nom", 0) > 0), None)

    def spec(self, key):
        return self.specs.get(key)

    def spec_value(self, key, which="typ", f=None):
        s = self.specs.get(key)
        if not s or which not in s:
            return None
        v = s[which]
        if isinstance(v, list):  # frequency-segment table
            if f is None:
                return v[0][2]
            for lo, hi, val in v:
                if lo <= f <= hi:
                    return val
            return v[-1][2] if f > v[-1][1] else v[0][2]
        return v

    def is_assumed(self, path: str) -> bool:
        return any(path == a or path.startswith(a + ".") for a in self.assumed)

    def spec_freq(self, key=None):
        s = self.specs.get(key) if key else None
        if s and "f" in s:
            return tuple(s["f"])
        return tuple(self.cond.get("f", self.band))

    def f_center(self):
        lo, hi = self.band
        return float((lo * hi) ** 0.5) if hi / lo > 3 else (lo + hi) / 2

    def key_specs(self) -> str:
        """One-line key specs for lists."""
        s = self.specs
        def t(k, unit, fmt="{:g}"):
            v = s.get(k, {})
            val = v.get("typ", v.get("min", v.get("max")))
            if isinstance(val, list):
                val = val[0][2]
            return f"{fmt.format(val)}{unit}" if val is not None else None
        c = self.category
        parts = []
        if c in ("pa", "lna"):
            parts = [t("gain_db", " dB gain"), t("nf_db", " dB NF"), t("psat_dbm", " dBm Psat"), t("op1db_dbm", " dBm P1dB"),
                     t("oip3_dbm", " dBm OIP3")]
            drain = self.supplies.get(self.drain_pin, {})
            parts.append(f"{drain.get('nom')} V/{drain.get('i_nom', 0) * 1e3:.0f} mA" + (" +gate" if self.gate_pin else ""))
        elif c == "filter":
            parts = [self.model["shape"].upper(), t("il_db", " dB IL"), self.model.get("tech")]
        elif c == "phase_shifter":
            parts = [f"{self.control.get('bits')}bit" if self.control.get("type") == "digital" else "analog 0–15 V",
                     t("rms_phase_err_deg", "° RMS"), t("il_db", " dB IL")]
        elif c == "switch":
            parts = ["SPDT" if self.model["throws"] == 2 else f"SP{self.model['throws']}T", "reflective" if self.model["reflective"] else "absorptive", t("il_db", " dB IL"), t("iso_db", " dB isolation")]
        elif c == "attenuator":
            ct = self.model["ctrl"]
            parts = [{"digital": f"{self.control.get('bits')}bit {self.control.get('lsb_db')} dB", "vva": "voltage-variable", "fixed": "fixed"}[ct],
                     t("range_db", " dB range") or t("atten_db", " dB"), t("il_db", " dB IL")]
        elif c == "divider":
            parts = [f"{self.model['ways']}-way {'resistive' if self.model['kind'] == 'resistive' else 'Wilkinson'}", t("il_db", " dB IL"),
                     t("iso_db", " dB isolation"), f"{self.power_w:g} W" if self.power_w else None]
        return " · ".join(p for p in parts if p)

    def band_str(self):
        lo, hi = self.band
        return f"{lo / 1e9:g}–{hi / 1e9:g} GHz"

    def to_dict(self, brief=False):
        d = {"pn": self.pn, "mfr": self.mfr, "category": self.category, "title": self.title, "band": self.band_str(),
             "key_specs": self.key_specs(), "status": self.status}
        if brief:
            return d
        d.update({"datasheet": self.datasheet, "ds_rev": self.ds_rev, "supplies": self.supplies, "control": self.control,
                  "abs_max": self.abs_max, "spec_conditions": self.cond, "specs": self.specs, "assumed": self.assumed,
                  "ports": self.n_ports, "power_w": self.power_w})
        return d


_FLOAT = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")


def _num(x):
    """PyYAML (YAML 1.1) reads '1.8e9' as a string; convert it to a number."""
    if isinstance(x, str) and _FLOAT.match(x.strip()):
        return float(x)
    if isinstance(x, list):
        return [_num(v) for v in x]
    if isinstance(x, dict):
        return {k: _num(v) for k, v in x.items()}
    return x


@lru_cache(maxsize=1)
def load_parts() -> dict:
    parts = {}
    for p in sorted(DIR.glob("*.yaml")):
        doc = _num(yaml.safe_load(p.read_text(encoding="utf-8")))
        cat = doc["category"]
        for r in doc["parts"]:
            known = {k: r.pop(k) for k in list(r) if k in Part.__dataclass_fields__ and k != "extra"}
            known["band"] = tuple(float(x) for x in known["band"])
            parts[known["pn"]] = Part(category=cat, extra=r, **known)
    return parts


def _norm(s):
    return s.upper().replace("+", "").replace("-", "").replace(" ", "")


def get_part(pn: str) -> Part:
    parts = load_parts()
    if pn in parts:
        return parts[pn]
    n = _norm(pn)
    for k, v in parts.items():
        if _norm(k) == n:
            return v
    hits = [v for k, v in parts.items() if n in _norm(k)]
    if len(hits) == 1:
        return hits[0]
    raise KeyError(f"unknown part '{pn}'. known: {sorted(parts)}")


def parts_by_category(cat: str | None = None) -> list[Part]:
    return [p for p in load_parts().values() if cat in (None, p.category)]


def serial_seed(pn: str, serial: str) -> int:
    return int(hashlib.sha256(f"{pn}|{serial}".encode()).hexdigest()[:8], 16)
