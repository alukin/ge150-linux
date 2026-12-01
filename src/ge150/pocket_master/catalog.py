"""Parameter ranges for supported Pocket Master models.

Model identifiers and ranges were checked against SonicMaster's published effect
and command tables and the Pocket Master Interoperability Guide. Only parameters
with known integer bounds are exposed here.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Parameter:
    index: int
    label: str
    minimum: int = 0
    maximum: int = 100


@dataclass(frozen=True)
class Model:
    name: str
    parameters: tuple[Parameter, ...]


def _levels(*labels: str) -> tuple[Parameter, ...]:
    return tuple(Parameter(index, label) for index, label in enumerate(labels) if label)


def _eq(name: str, *bands: str) -> Model:
    params = tuple(Parameter(index, band, -50, 50) for index, band in enumerate(bands))
    return Model(name, (*params, Parameter(len(bands), "Level")))


_FX_MODELS = {
    0: Model("COMP 1", _levels("Sustain", "Level")),
    1: Model("COMP 2", _levels("Sustain", "Attack", "Level", "Clip")),
    0x0100000F: Model("Touch Wah", _levels("Sense", "Range", "Q", "Mix")),
    0x0000001A: Model("Boost", _levels("Gain")),
}
_MODELS = {
    "NR": {27: Model("Noise Gate", _levels("Threshold"))},
    "FX1": _FX_MODELS,
    "FX2": _FX_MODELS,
    "DRV": {
        0x03000000: Model("Scream", _levels("Gain", "Tone", "Level")),
        0x03000040: Model("Bass Drive", _levels("Gain", "Blend", "Level", "Bass", "Treble")),
    },
    "AMP": {
        0x07000003: Model("B-Man N", _levels("Gain", "Presence", "Level", "Bass", "Mid", "Treble")),
        0x07000004: Model("Dark Twin", _levels("Gain", "Level", "Bass", "Mid", "Treble")),
        0x07000073: Model("A BassVT", _levels("Gain", "Bass", "Mid", "", "Treble", "Level")),
        0x07000075: Model("Voks Bass", _levels("Level", "Bass", "Treble")),
        0x07000077: Model("Calif Bass", _levels("Gain", "", "Level", "Bass", "Mid", "Treble")),
    },
    "EQ": {
        0x01000035: _eq("GT EQ 1", "125 Hz", "400 Hz", "800 Hz", "1.6 kHz", "4 kHz"),
        0x01000036: _eq("GT EQ 2", "100 Hz", "500 Hz", "1 kHz", "3 kHz", "6 kHz"),
        0x0100003A: _eq("Bass EQ", "50 Hz", "120 Hz", "400 Hz", "800 Hz", "4.5 kHz"),
    },
}


def get_model(module: str, model_id: int) -> Model | None:
    return _MODELS.get(module, {}).get(model_id)
