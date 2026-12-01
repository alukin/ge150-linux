"""Translate tone requests into previewable Pocket Master control settings."""

import json
from dataclasses import dataclass

from ge150.pocket_master.catalog import get_model, model_choices
from ge150.pocket_master.protocol import Snapshot, drop_distance, moved_order
from ge150.services.tone_ai import Backend, ToneAIError


@dataclass(frozen=True)
class Suggestion:
    explanation: str
    module: str
    parameter: int
    value: int
    model_change: tuple[str, int] | None = None
    move: tuple[str, int] | None = None


def suggest(backend: Backend, snapshot: Snapshot, request: str) -> Suggestion:
    controls = {}
    chain = []
    for block in snapshot.chain:
        model = get_model(block.name, block.model_id)
        chain.append((block.name, model.name if model else hex(block.model_id), block.enabled))
        if model:
            for param in model.parameters:
                if param.readable(block.parameters):
                    key = f"{block.name}/{param.label}"
                    controls[key] = (block.name, param, block.parameters[param.index])
    models = {f"{block.name}/{model.name}": (block.name, number)
              for block in snapshot.chain for number, model in model_choices(block.name).items()}
    moves = {}
    for source in snapshot.chain:
        for target in snapshot.chain:
            for after in (False, True):
                distance = drop_distance(snapshot.chain, source.name, target.name, after)
                if moved_order(snapshot.chain, source.name, distance):
                    side = "after" if after else "before"
                    moves[f"{source.name} {side} {target.name}"] = (source.name, distance)
    schema = {
        "type": "object", "additionalProperties": False,
        "required": ["explanation", "control", "value", "model", "move"],
        "properties": {
            "explanation": {"type": "string"},
            "control": {"type": "string", "enum": ["", *controls]},
            "value": {"type": "integer"},
            "model": {"type": "string", "enum": ["", *models]},
            "move": {"type": "string", "enum": ["", *moves]},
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
        "Use model to replace an effect and move to reposition a block before or after another. "
        "Use both together if requested. DRV AMP IR EQ move as a fixed group. For model or move "
        "leave control empty. Use empty strings for unused choices. "
        "For advice only or unsupported changes return an empty control and value 0. "
        "The user confirms suggested changes before they are applied live."
    ))
    explanation, key, value = (answer.get(k) for k in ("explanation", "control", "value"))
    if not isinstance(explanation, str) or not explanation.strip():
        raise ToneAIError("Missing tone explanation")
    model_key, move_key = answer.get("model", ""), answer.get("move", "")
    if (not isinstance(model_key, str) or not isinstance(move_key, str)
            or (model_key and model_key not in models) or (move_key and move_key not in moves)
            or (key and (model_key or move_key))):
        raise ToneAIError("Unsupported Pocket Master model or chain move")
    if key == "":
        return Suggestion(explanation, "", 0, 0, models.get(model_key), moves.get(move_key))
    if not isinstance(key, str) or key not in controls or type(value) is not int:
        raise ToneAIError("Unknown Pocket Master control or value")
    module, param, _ = controls[key]
    if not param.minimum <= value <= param.maximum:
        raise ToneAIError("Pocket Master value outside the control range")
    return Suggestion(explanation, module, param.index, value)
