"""Ordered, typed tone operations shared by both pedal assistants."""

from dataclasses import dataclass
from math import isfinite
from typing import Any


@dataclass(frozen=True)
class Operation:
    kind: str
    module: str
    value: str | bool | float
    control: str = ""


_FIELDS: dict[str, dict[str, dict[str, Any]]] = {
    "model": {"value": {"type": "string"}},
    "enabled": {"value": {"type": "boolean"}},
    "control": {"control": {"type": "string"}, "value": {"type": ["number", "string"]}},
    "before": {"value": {"type": "string"}},
    "after": {"value": {"type": "string"}},
}


def operation_schema() -> dict[str, Any]:
    variants = []
    for kind, fields in _FIELDS.items():
        props = {"kind": {"type": "string", "enum": [kind]}, "module": {"type": "string"}, **fields}
        variants.append(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": props,
                "required": list(props),
            }
        )
    return {"type": "array", "items": {"anyOf": variants}}


def operations(items: Any) -> tuple[Operation, ...]:
    if not isinstance(items, list):
        raise ValueError("Expected an ordered list of operations")
    result = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid edit operation")
        kind = item.get("kind")
        if (
            not isinstance(kind, str)
            or kind not in _FIELDS
            or set(item) != {"kind", "module", *_FIELDS[kind]}
        ):
            raise ValueError(f"Invalid edit operation: {kind!r}")
        op = Operation(**item)
        if not isinstance(op.module, str) or not isinstance(op.control, str):
            raise ValueError("Invalid module or control")
        if kind == "enabled":
            valid = type(op.value) is bool
        elif kind == "control":
            valid = isinstance(op.value, str) or (
                type(op.value) in (float, int) and isfinite(op.value)
            )
        else:
            valid = isinstance(op.value, str)
        if not valid:
            raise ValueError(f"Invalid {kind} value for {op.module}")
        result.append(op)
    return tuple(result)


def interrupted(
    done: list[str], current: str, reached: bool | None, remaining: list[str], reason: Exception
) -> str:
    status = {
        True: "verified on pedal",
        False: "requested state absent",
        None: "readback unavailable",
    }[reached]
    return (
        f"Verified earlier: {', '.join(done) or 'none'}.\n{current}: {status}.\n"
        f"Unattempted: {', '.join(remaining) or 'none'}.\n{reason}"
    )
