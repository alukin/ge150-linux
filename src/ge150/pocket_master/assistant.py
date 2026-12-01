"""Translate tone requests into previewable Pocket Master control settings."""

import json
from dataclasses import dataclass
from math import isfinite

from ge150.pocket_master.catalog import get_model
from ge150.pocket_master.protocol import Snapshot
from ge150.services.tone_ai import Backend, ToneAIError


@dataclass(frozen=True)
class Suggestion:
    explanation: str
    module: str
    parameter: int
    value: int


def suggest(backend: Backend, snapshot: Snapshot, request: str) -> Suggestion:
    controls = {}
    chain = []
    for block in snapshot.chain:
        model = get_model(block.name, block.model_id)
        chain.append((block.name, model.name if model else hex(block.model_id), block.enabled))
        if model:
            for param in model.parameters:
                if param.index < len(block.parameters) and isfinite(block.parameters[param.index]):
                    key = f"{block.name}/{param.label}"
                    controls[key] = (block.name, param, block.parameters[param.index])
    schema = {
        "type": "object", "additionalProperties": False,
        "required": ["explanation", "control", "value"],
        "properties": {
            "explanation": {"type": "string"},
            "control": {"type": "string", "enum": ["", *controls]},
            "value": {"type": "integer"},
        },
    }
    context = {"chain": chain, "controls": {
        key: {"current": current, "min": param.minimum, "max": param.maximum}
        for key, (_, param, current) in controls.items()
    }}
    answer = backend.run(json.dumps(context) + "\n" + request, schema=schema, system=(
        "You are the Sonicake Pocket Master tone assistant. Reply in the user's language. "
        "Answer questions about this live preset. For tone adjustments suggest one listed "
        "control and integer value, explain the effect and mention if its module is bypassed. "
        "For advice only or unsupported changes return an empty control and value 0. "
        "The user previews suggestions and applies changes manually."
    ))
    explanation, key, value = (answer.get(k) for k in ("explanation", "control", "value"))
    if not isinstance(explanation, str) or not explanation.strip():
        raise ToneAIError("Missing tone explanation")
    if key == "":
        return Suggestion(explanation, "", 0, 0)
    if not isinstance(key, str) or key not in controls or type(value) is not int:
        raise ToneAIError("Unknown Pocket Master control or value")
    module, param, _ = controls[key]
    if not param.minimum <= value <= param.maximum:
        raise ToneAIError("Pocket Master value outside the control range")
    return Suggestion(explanation, module, param.index, value)
