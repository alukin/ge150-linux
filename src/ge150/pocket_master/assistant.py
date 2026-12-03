"""Translate tone requests into previewable Pocket Master control settings."""

import json
from dataclasses import dataclass

from ge150.pocket_master.catalog import get_model, model_choices
from ge150.pocket_master.plan import Step, plan
from ge150.pocket_master.protocol import Snapshot, drop_distance, moved_order
from ge150.services.edit_plan import Operation, operation_schema, operations
from ge150.services.tone_ai import Backend, ToneAIError


@dataclass(frozen=True)
class Suggestion:
    explanation: str
    module: str
    parameter: int
    value: int
    model_change: tuple[str, int] | None = None
    move: tuple[str, int] | None = None
    steps: tuple[Step, ...] = ()


def suggest(backend: Backend, snapshot: Snapshot, request: str) -> Suggestion:
    controls = {}
    chain = []
    for block in snapshot.chain:
        model = get_model(block.name, block.model_id)
        chain.append((block.name, model.name if model else hex(block.model_id), block.enabled))
        if model:
            for param in model.parameters:
                if param.readable(block.parameters):
                    control_key = f"{block.name}/{param.label}"
                    controls[control_key] = (block.name, param, block.parameters[param.index])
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
        "type": "object", "additionalProperties": False, "required": ["explanation", "operations"],
        "properties": {"explanation": {"type": "string"}, "operations": operation_schema()},
    }
    context = {"chain": chain, "live_controls": {
        key: {"value": current, "range": [param.minimum, param.maximum, param.step]}
        for key, (_, param, current) in controls.items()
    }, "model_controls": {
        f"{block.name}/{choice.name}": {
            p.label: [p.minimum, p.maximum, p.step] for p in choice.parameters
        } for block in snapshot.chain for choice in model_choices(block.name).values()
    }}
    answer = backend.run(json.dumps(context) + "\n" + request, schema=schema, system=(
        "You are the Sonicake Pocket Master tone assistant. Reply in the user's language. "
        "Return ordered operations, or an empty list for advice. For model give the model "
        "name without its module prefix. For control use the exact label for the model at "
        "that step and a numeric value. enabled takes a boolean. before/after take another "
        "module name. NR FX1 FX2 DLY RVB can move around the fixed DRV AMP IR EQ group. "
        "Clone cannot move or toggle. Skip redundant moves. The user previews and confirms."
    ))
    explanation, key, value = (answer.get(field) for field in ("explanation", "control", "value"))
    if not isinstance(explanation, str) or not explanation.strip():
        raise ToneAIError("Missing tone explanation")
    if "operations" in answer:
        try:
            steps = plan(snapshot, operations(answer["operations"]))
        except ValueError as exc:
            raise ToneAIError(str(exc)) from exc
        return Suggestion(explanation, "", 0, 0, steps=tuple(steps))
    model_key, move_key = answer.get("model", ""), answer.get("move", "")
    if (not isinstance(model_key, str) or not isinstance(move_key, str)
            or (model_key and model_key not in models) or (move_key and move_key not in moves)
            or (key and (model_key or move_key))):
        raise ToneAIError("Unsupported Pocket Master model or chain move")
    if key == "":
        ops = []
        if model_key:
            module, name = model_key.split("/", 1)
            ops.append(Operation("model", module, name))
        if move_key:
            module, side, dest = move_key.split()
            ops.append(Operation("before" if dest == "Clone" else side, module, dest))
        return Suggestion(explanation, "", 0, 0, models.get(model_key), moves.get(move_key),
                          tuple(plan(snapshot, tuple(ops))))
    if not isinstance(key, str) or key not in controls or type(value) is not int:
        raise ToneAIError("Unknown Pocket Master control or value")
    module, param, _ = controls[key]
    if not param.minimum <= value <= param.maximum:
        raise ToneAIError("Pocket Master value outside the control range")
    return Suggestion(explanation, module, param.index, value, steps=tuple(plan(
        snapshot, (Operation("control", module, value, param.label),))))
