"""Parameter ranges for supported Pocket Master models.

Model identifiers and ranges were checked against SonicMaster's published effect
and command tables and the Pocket Master Interoperability Guide. Model IDs are the little-endian
IDs from effect selection messages.
"""

import json
from dataclasses import dataclass
from functools import cache
from importlib import resources


@dataclass(frozen=True)
class Parameter:
    index: int
    label: str
    minimum: float = 0
    maximum: float = 100
    step: float = 1

    def readable(self, values: tuple[float, ...]) -> bool:
        # Some stored Phaser presets return 50 for the documented boolean Sync field.
        return (self.index < len(values)
                and self.minimum - 1e-5 <= values[self.index] <= self.maximum + 1e-5)


@dataclass(frozen=True)
class Model:
    name: str
    parameters: tuple[Parameter, ...]


@cache
def _models() -> dict[str, dict[int, Model]]:
    data = resources.files("ge150.data").joinpath("pocket_models.json").read_text()
    return {
        module: {int(key, 16): Model(name, tuple(Parameter(*p) for p in params))
                 for key, (name, params) in entries.items()}
        for module, entries in json.loads(data).items()
    }


def get_model(module: str, model_id: int) -> Model | None:
    return _models().get(module, {}).get(model_id)


def model_choices(module: str) -> dict[int, Model]:
    """Factory effect selections; the Clone block has a separate operating mode."""
    return _models().get(module, {}) if module not in ("NR", "Clone") else {}
