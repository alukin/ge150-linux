"""Preview and verify ordered edits on the fixed-chain GE150."""

from dataclasses import dataclass
from math import isclose

from ge150.model.gear import MODULE_TAGS
from ge150.model.preset import ModuleBlock, Preset
from ge150.services import reader
from ge150.services.edit_plan import Operation, interrupted
from ge150.services.editor import Editor


@dataclass
class Step:
    block: ModuleBlock
    preview: str


def read_live(editor: Editor) -> Preset:
    current = reader.read_current(editor.session)
    return Preset(current.slot, "", list(current.words))


def plan(editor: Editor, baseline: Preset, ops: tuple[Operation, ...]) -> list[Step]:
    preset = baseline.copy()
    steps = []
    for op in ops:
        if op.module not in MODULE_TAGS:
            raise ValueError(f"Unknown GE150 module {op.module}")
        index = MODULE_TAGS.index(op.module)
        block = preset.module(index)
        info = editor.catalog[index]
        model = info.model_for_type(block.type)
        label = op.module
        if op.kind == "model":
            target = next(
                (
                    i
                    for i, m in enumerate(info.models)
                    if not m.hidden and op.value in (m.name, editor.model_display(index, i))
                ),
                None,
            )
            if target is None:
                raise ValueError(f"Unknown GE150 model {op.value}")
            before = editor.model_display(index, block.type)
            after = editor.model_display(index, target)
            block.type = target
        elif op.kind == "enabled":
            before = "on" if block.switch else "bypassed"
            block.switch = bool(op.value)
            after = "on" if block.switch else "bypassed"
        elif op.kind == "control":
            param = next((p for p in model.params if p.name == op.control), None) if model else None
            if model is None or param is None or param.kind == "raw":
                raise ValueError(f"Unavailable GE150 control {label}/{op.control}")
            raw = param.to_raw(op.value)
            if param.kind == "number" and not isclose(float(param.from_raw(raw)), float(op.value)):
                raise ValueError(f"Invalid step for {label}/{op.control}")
            if param.kind == "enum" and isinstance(op.value, float) and not op.value.is_integer():
                raise ValueError(f"Invalid option for {label}/{op.control}")
            before = param.format(block.words[param.word])
            block.words[param.word] = raw
            after = param.format(raw)
            label += f" {model.name} · {param.name}"
        else:
            raise ValueError("The GE150 has a fixed signal chain")
        preset.set_module(block)
        steps.append(Step(block, f"{label}: {before} → {after}"))
    return steps


def apply(editor: Editor, baseline: Preset, steps: list[Step]) -> list[str]:
    expected = baseline.copy()
    done: list[str] = []
    if read_live(editor) != baseline:
        raise ValueError("GE150 preset changed since preview")
    for i, step in enumerate(steps):
        block = step.block
        try:
            if expected.module(block.layout.index) != block:
                editor.write_module(block)
            expected.set_module(block)
            if read_live(editor) != expected:
                raise ValueError("GE150 live readback differs from the preview")
        except Exception as exc:
            reached = None
            try:
                actual = read_live(editor)
                if actual.slot == baseline.slot:
                    reached = actual.module(block.layout.index) == block
            except Exception:
                pass
            raise ValueError(
                interrupted(done, step.preview, reached, [s.preview for s in steps[i + 1 :]], exc)
            ) from exc
        done.append(step.preview)
    return done
