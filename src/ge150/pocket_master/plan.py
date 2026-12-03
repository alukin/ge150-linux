"""Preview ordered Pocket Master edits and verify each live change."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from math import isclose

from ge150.pocket_master import protocol as p
from ge150.pocket_master.catalog import get_model, model_choices
from ge150.services.edit_plan import Operation, interrupted


@dataclass(frozen=True)
class Step:
    op: Operation
    block: p.ModuleState
    order: tuple[str, ...]
    index: int
    preview: str

    def matches(self, state: p.Snapshot) -> bool:
        block = next(b for b in state.chain if b.name == self.op.module)
        if self.op.kind == "model":
            return block.model_id == self.block.model_id
        if self.op.kind == "enabled":
            return block.enabled == self.block.enabled
        if self.op.kind == "control":
            return (
                block.model_id == self.block.model_id
                and self.index < len(block.parameters)
                and isclose(
                    block.parameters[self.index], self.block.parameters[self.index], abs_tol=1e-4
                )
            )
        return tuple(b.name for b in state.chain) == self.order


def plan(snapshot: p.Snapshot, ops: tuple[Operation, ...]) -> list[Step]:
    blocks = {b.name: b for b in snapshot.chain}
    chain = snapshot.chain
    swapped = set()
    steps = []
    for op in ops:
        b = blocks.get(op.module)
        if b is None:
            raise ValueError(f"Unknown Pocket Master module {op.module}")
        model = get_model(b.name, b.model_id)
        label = b.name
        index = -1
        order: tuple[str, ...] = ()
        if op.kind == "model":
            target = next((k for k, m in model_choices(b.name).items() if m.name == op.value), None)
            if target is None:
                raise ValueError(f"Unknown {label} model {op.value}")
            before, after = model.name if model else hex(b.model_id), op.value
            if target != b.model_id:
                swapped.add(b.name)
                blocks[b.name] = replace(b, model_id=target, parameters=())
        elif op.kind == "enabled":
            if b.name == "Clone":
                raise ValueError("Clone does not support bypass")
            if not isinstance(op.value, bool):
                raise ValueError("Expected a boolean bypass setting")
            enabled = op.value
            before, after = ("on" if b.enabled else "bypassed"), ("on" if enabled else "bypassed")
            blocks[b.name] = replace(b, enabled=enabled)
        elif op.kind == "control":
            param = (
                next((v for v in model.parameters if v.label == op.control), None)
                if model
                else None
            )
            if (
                not model
                or not param
                or (b.name not in swapped and not param.readable(b.parameters))
            ):
                raise ValueError(f"Unavailable control {label}/{op.control}")
            value = op.value
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not param.minimum <= value <= param.maximum
                or not isclose(
                    (value - param.minimum) / param.step,
                    round((value - param.minimum) / param.step),
                    abs_tol=1e-5,
                )
            ):
                raise ValueError(f"Invalid value for {label}/{op.control}")
            index = param.index
            values = list(b.parameters)
            values.extend([float("nan")] * (index + 1 - len(values)))
            before = f"{values[index]:g}" if param.readable(tuple(values)) else "new model default"
            after = f"{value:g}"
            label += f" {model.name} · {param.label}"
            values[index] = value
            blocks[b.name] = replace(b, parameters=tuple(values))
        else:
            if not isinstance(op.value, str):
                raise ValueError("Invalid move destination")
            order = p.placement_order(chain, b.name, op.value, op.kind == "after")
            if not order:
                raise ValueError(f"Unsupported move: {label} {op.kind} {op.value}")
            before = " ".join(v.name for v in chain)
            after = " ".join(order)
            chain = tuple(blocks[n] for n in order)
        steps.append(Step(op, blocks[b.name], order, index, f"{label}: {before} → {after}"))
    return steps


def apply(transport: p.MidiTransport, baseline: p.Snapshot, steps: Sequence[Step]) -> p.Snapshot:
    state = p.read_snapshot(transport)
    if state != baseline:
        raise p.PocketMasterError("Preset changed since preview")
    done: list[str] = []
    for i, step in enumerate(steps):
        op = step.op
        b = next(b for b in state.chain if b.name == op.module)
        try:
            if op.kind == "model":
                state = p.set_model(transport, b, step.block.model_id, state)
            elif op.kind == "enabled":
                state = p.set_module_enabled(
                    transport, b.name, step.block.enabled, state.active_slot
                )
            elif op.kind == "control":
                model = get_model(b.name, b.model_id)
                if (
                    b.model_id != step.block.model_id
                    or not model
                    or not any(
                        v.index == step.index and v.readable(b.parameters) for v in model.parameters
                    )
                ):
                    raise p.PocketMasterError(f"{op.control} unavailable in live readback")
                state = p.set_parameter(
                    transport,
                    b.name,
                    b.model_id,
                    step.index,
                    step.block.parameters[step.index],
                    state,
                )
            else:
                assert isinstance(op.value, str)
                distance = p.drop_distance(state.chain, b.name, op.value, op.kind == "after")
                if distance:
                    state = p.move_module(transport, state, b.name, distance)
            if not step.matches(state):
                raise p.PocketMasterError("Unexpected live readback")
        except p.PocketMasterError as exc:
            reached = None
            try:
                actual = p.read_snapshot(transport)
                if actual.active_slot == baseline.active_slot:
                    reached = step.matches(actual)
            except p.PocketMasterError:
                pass
            raise p.PocketMasterError(
                interrupted(done, step.preview, reached, [s.preview for s in steps[i + 1 :]], exc)
            ) from exc
        done.append(step.preview)
    # A later model selection can reset controls. Only the last requested value
    # for each control on the final model, bypass switch and order is binding.
    expected: dict[tuple[str, str, int], Step] = {}
    for step in steps:
        op = step.op
        if op.kind == "model":
            expected = {k: v for k, v in expected.items() if k[:2] != (op.module, "control")
                        or v.block.model_id == step.block.model_id}
        key = ("", "order", -1) if step.order else (op.module, op.kind, step.index)
        expected[key] = step
    missing = [step.preview for step in expected.values() if not step.matches(state)]
    if missing:
        verified = [step.preview for step in expected.values() if step.matches(state)]
        raise p.PocketMasterError("Final readback differs. Verified: "
                                  + ", ".join(verified) + ". Missing: " + ", ".join(missing))
    return state
