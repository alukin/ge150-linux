"""Pocket Master USB MIDI protocol and live editing.

Wire format and field identifiers were cross-checked against the Pocket Master
Interoperability Guide at https://github.com/klotznick/pocket-master-interoperability-guide.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from math import isclose
from struct import pack, unpack
from time import monotonic, sleep
from typing import Protocol

from ge150.pocket_master import prst
from ge150.pocket_master.catalog import get_model, model_choices
from ge150.pocket_master.prst import crc8 as _crc8

SETTINGS = b"\x12\x10"
DIRECTORY = b"\x12\x40"
CURRENT = b"\x12\x43"
LIVE = b"\x12\x41"
STORED = b"\x12\x4F"
PRESET_COUNT = 100
USER_PRESET_COUNT = 50
MODULE_NAMES = ("NR", "FX1", "DRV", "AMP", "IR", "EQ", "FX2", "DLY", "RVB", "Clone")
MAX_FRAGMENT_SIZE = 19
PARAMS_PER_MODULE = 8


class PocketMasterError(Exception):
    """A connection or protocol error specific to the Pocket Master."""


class ReadTimeout(PocketMasterError):
    """The pedal did not complete a read within the response window."""


class UnsavedPreset(PocketMasterError):
    """Switching would replace a live buffer that differs from the stored preset."""

    def __init__(self, live: bytes) -> None:
        super().__init__("The Pocket Master preset has unsaved changes")
        self.live = live


class MidiTransport(Protocol):
    def send(self, message: bytes) -> None: ...
    def receive(self, timeout: float) -> bytes | None: ...


@dataclass(frozen=True)
class PresetName:
    slot: int
    name: str

    @property
    def label(self) -> str:
        bank = "P" if self.slot < USER_PRESET_COUNT else "F"
        return f"{bank}{self.slot % USER_PRESET_COUNT + 1:02d}"


@dataclass(frozen=True)
class ModuleState:
    name: str
    enabled: bool
    model_id: int
    parameters: tuple[float, ...] = ()


@dataclass(frozen=True)
class Snapshot:
    firmware: str
    presets: tuple[PresetName, ...]
    active_slot: int
    chain: tuple[ModuleState, ...]


def require_pocket_master(transport: MidiTransport) -> None:
    """Check the hardware model because some Sonicake pedals share a Bluetooth name."""
    sections = dict(_tlv(_read(transport, LIVE)))
    identity = dict(_tlv(sections.get(0x00FF, b""))).get(0x0002)
    if identity != b"\x0AEMQ":
        raise PocketMasterError("The Bluetooth device did not identify as a Pocket Master")


def _encode(field: bytes, count: int = 1, index: int = 0) -> bytes:
    body = bytes((count, index, len(field))) + field
    record = bytes((_crc8(body),)) + body
    nibbles = bytes(nibble for byte in record for nibble in (byte >> 4, byte & 0x0F))
    return b"\xF0" + nibbles + b"\xF7"


def _decode(message: bytes) -> tuple[int, int, bytes]:
    nibbles = message[1:-1]
    if (message[:1] != b"\xF0" or message[-1:] != b"\xF7"
            or len(nibbles) < 8 or len(nibbles) % 2 or any(n > 0x0F for n in nibbles)):
        raise PocketMasterError("Invalid Pocket Master SysEx frame")
    record = bytes((a << 4) | b for a, b in zip(nibbles[::2], nibbles[1::2], strict=True))
    checksum, count, index, size = record[:4]
    body = record[4:]
    if (checksum != _crc8(record[1:]) or index >= count
            or size != len(body) or size == 0):
        raise PocketMasterError("Invalid Pocket Master SysEx checksum or fragment")
    return count, index, body


def _read(
    transport: MidiTransport, field: bytes, argument: bytes = b"", timeout: float = 2.0,
) -> bytes:
    transport.send(_encode(field + argument))
    end = monotonic() + timeout
    fragments: list[bytes] = []
    expected_count = 0
    while (remaining := end - monotonic()) > 0:
        message = transport.receive(remaining)
        if message is None:
            break
        count, index, body = _decode(message)
        if index == 0:
            if not body.startswith(field):
                continue  # ignore unsolicited status or change notifications
            if fragments:
                raise PocketMasterError("Duplicate Pocket Master reply")
            expected_count = count
        elif not fragments:
            continue
        if count != expected_count or index != len(fragments):
            raise PocketMasterError("Out-of-order Pocket Master reply")
        if fragments:
            size = len(fragments[0])
            if len(body) > size or (index < count - 1 and len(body) != size):
                raise PocketMasterError("Inconsistent Pocket Master reply fragment size")
        fragments.append(body)
        if len(fragments) == expected_count:
            return b"".join(fragments)[len(field):]
    raise ReadTimeout("Timed out reading the Pocket Master")


def _tlv(data: bytes) -> Iterator[tuple[int, bytes]]:
    while data:
        if len(data) < 4:
            raise PocketMasterError("Truncated Pocket Master record")
        tag, size = unpack("<HH", data[:4])
        if size > len(data) - 4:
            raise PocketMasterError("Truncated Pocket Master record value")
        yield tag, data[4:4 + size]
        data = data[4 + size:]


def _firmware(body: bytes) -> str:
    version = dict(_tlv(body)).get(0x0101, b"")
    if len(version) != 4:
        raise PocketMasterError("Missing Pocket Master firmware version")
    return ".".join(str(part) for part in version[:3])


def _directory(body: bytes) -> tuple[PresetName, ...]:
    entry_size = 20  # uint32 slot and 16 bytes for the UTF-8 name
    if len(body) != PRESET_COUNT * entry_size:
        raise PocketMasterError("Unexpected Pocket Master preset directory size")
    presets = []
    for slot in range(PRESET_COUNT):
        entry = body[slot * entry_size:(slot + 1) * entry_size]
        if int.from_bytes(entry[:4], "little") != slot:
            raise PocketMasterError("Unexpected slot in Pocket Master preset directory")
        name = entry[4:].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        presets.append(PresetName(slot, name))
    return tuple(presets)


def _active_slot(body: bytes) -> int:
    slot = int.from_bytes(body, "little")
    if len(body) != 2 or slot >= PRESET_COUNT:
        raise PocketMasterError("Invalid Pocket Master active preset")
    return slot


def _chain(body: bytes) -> tuple[ModuleState, ...]:
    settings = dict(_tlv(dict(_tlv(body)).get(0x0002, b"")))
    enabled = settings.get(0x3001, b"")
    order = settings.get(0x3002, b"")
    ids = settings.get(0x3003, b"")
    count = len(MODULE_NAMES)
    if len(enabled) != 4 or sorted(order) != list(range(count)) or len(ids) != count * 4:
        raise PocketMasterError("Unsupported Pocket Master effect chain format")
    mask = int.from_bytes(enabled, "little")
    model_ids = unpack(f"<{count}I", ids)
    params = settings.get(0x3004, b"")
    param_count = count * PARAMS_PER_MODULE
    values = unpack(f"<{param_count}f", params) if len(params) == param_count * 4 else ()
    return tuple(
        ModuleState(MODULE_NAMES[index], bool(mask & (1 << index)), model_ids[index],
                    values[index * PARAMS_PER_MODULE:(index + 1) * PARAMS_PER_MODULE])
        for index in order
    )


def _read_live(transport: MidiTransport) -> tuple[int, bytes]:
    for _ in range(2):
        slot = _active_slot(_read(transport, CURRENT))
        body = _read(transport, LIVE)
        if slot == _active_slot(_read(transport, CURRENT)):
            return slot, body
    raise PocketMasterError("The active Pocket Master preset changed during the read")


def read_snapshot(transport: MidiTransport) -> Snapshot:
    """Read the directory and live chain without switching or changing a preset."""
    firmware = _firmware(_read(transport, SETTINGS))
    presets = _directory(_read(transport, DIRECTORY))
    slot, body = _read_live(transport)
    return Snapshot(firmware, presets, slot, _chain(body))


def _confirm_change(
    transport: MidiTransport, matches: Callable[[int, tuple[ModuleState, ...]], bool],
    failure: str,
) -> Snapshot:
    firmware = _firmware(_read(transport, SETTINGS))
    presets = _directory(_read(transport, DIRECTORY))
    deadline = monotonic() + 0.75
    while True:
        slot, body = _read_live(transport)
        chain = _chain(body)
        if matches(slot, chain):
            return Snapshot(firmware, presets, slot, chain)
        if monotonic() >= deadline:
            raise PocketMasterError(failure)
        sleep(0.03)


def _send_change(transport: MidiTransport, message: bytes) -> None:
    # The pedal handles live writes asynchronously. Let it finish before reading state.
    transport.send(_encode(message))
    deadline = monotonic() + 0.35
    while (remaining := deadline - monotonic()) > 0:
        reply = transport.receive(remaining)
        if reply is None:
            return  # the subsequent readback will decide whether the write applied
        _, index, body = _decode(reply)
        if index == 0 and body.startswith(b"\x14\x08"):
            if body != b"\x14\x08\x00":
                raise PocketMasterError("The Pocket Master rejected the live change")
            return


def select_preset(
    transport: MidiTransport, target: int, expected_slot: int, discard: bytes | None = None,
) -> Snapshot:
    if not 0 <= target < PRESET_COUNT:
        raise PocketMasterError("Invalid Pocket Master preset slot")
    slot, live = _read_live(transport)
    if slot != expected_slot:
        raise PocketMasterError("The active Pocket Master preset changed. Refresh and try again.")
    if slot != target:
        stored = _read(transport, STORED, pack("<I", slot))
        if len(stored) != 20 + len(live) or stored[:4] != b"\xff" * 4:
            raise PocketMasterError("Unsupported Pocket Master stored preset format")
        if _read_live(transport) != (slot, live):
            raise PocketMasterError("The Pocket Master sound changed. Refresh and try again.")
        if live != stored[20:] and live != discard:
            raise UnsavedPreset(live)
        _send_change(transport, b"\x11\x43" + pack("<I", target))
    return _confirm_change(transport, lambda active_slot, _: active_slot == target,
                           "The Pocket Master did not confirm the selected preset")


def set_module_enabled(
    transport: MidiTransport, name: str, enabled: bool, expected_slot: int,
) -> Snapshot:
    if name not in MODULE_NAMES[:-1]:
        raise PocketMasterError("This Pocket Master module does not support MIDI bypass")
    slot, body = _read_live(transport)
    if slot != expected_slot:
        raise PocketMasterError("The active Pocket Master preset changed. Refresh and try again.")
    module = next(block for block in _chain(body) if block.name == name)
    if module.enabled != enabled:
        _send_change(transport, b"\x11\x49" + pack("<II", MODULE_NAMES.index(name), enabled))
    def matches(active_slot: int, chain: tuple[ModuleState, ...]) -> bool:
        return active_slot == slot and any(block.name == name and block.enabled == enabled
                                           for block in chain)

    return _confirm_change(transport, matches,
                           "The Pocket Master did not confirm the effect change")


def set_model(
    transport: MidiTransport, block: ModuleState, target: int, snapshot: Snapshot,
) -> Snapshot:
    if target not in model_choices(block.name):
        raise PocketMasterError("Unsupported Pocket Master effect model")
    active, live = _read_live(transport)
    if active != snapshot.active_slot or block not in _chain(live):
        raise PocketMasterError("The Pocket Master effect changed. Refresh and try again.")
    index = MODULE_NAMES.index(block.name)
    if block.model_id != target:
        # Scream uses the short form in the SonicMaster command table.
        fields = (index, target) if (block.name, target) == ("DRV", 0x03000000) else (
            index, index, target)
        _send_change(transport, b"\x11\x47" + pack("<" + "I" * len(fields), *fields))

    def mismatch(chain: tuple[ModuleState, ...]) -> str:
        actual = next(m.model_id for m in chain if m.name == block.name)
        if actual == target:
            return ""
        model = get_model(block.name, actual)
        return (f"{block.name}: requested {model_choices(block.name)[target].name}, "
                f"pedal reports {model.name if model else hex(actual)}")

    return _confirm_live(transport, snapshot, mismatch)


def _confirm_live(
    transport: MidiTransport, snapshot: Snapshot,
    mismatch: Callable[[tuple[ModuleState, ...]], str],
) -> Snapshot:
    # A DSP change can interrupt a read. Only repeat reads, never the write.
    deadline = monotonic() + 5
    while True:
        try:
            slot, body = _read_live(transport)
        except ReadTimeout:
            if monotonic() >= deadline:
                raise
        else:
            if slot != snapshot.active_slot:
                raise PocketMasterError("The active Pocket Master preset changed during the read")
            chain = _chain(body)
            reason = mismatch(chain)
            if not reason:
                return replace(snapshot, chain=chain)
            if monotonic() >= deadline:
                raise PocketMasterError(reason)
        sleep(0.08)


_FIXED = ("DRV", "AMP", "IR", "EQ")
_MOVABLE = ("NR", "FX1", "FX2", "DLY", "RVB")


def _units(order: tuple[str, ...]) -> list[str]:
    return [m for m in order if m not in (*_FIXED[1:], "Clone")]


def _expand(units: list[str]) -> tuple[str, ...]:
    return tuple(n for m in [*units, "Clone"] for n in (_FIXED if m == "DRV" else (m,)))


def drop_distance(chain: tuple[ModuleState, ...], name: str, target: str, after: bool) -> int:
    units = _units(tuple(m.name for m in chain))
    target = "DRV" if target in _FIXED else target
    if name not in _MOVABLE or name not in units or target == name:
        return 0
    start = units.index(name)
    units.remove(name)
    if target == "Clone":
        return len(units) - start
    return units.index(target) + int(after) - start if target in units else 0


def moved_order(chain: tuple[ModuleState, ...], name: str, direction: int) -> tuple[str, ...]:
    order = tuple(m.name for m in chain)
    units = _units(order)
    if name not in _MOVABLE or name not in units or direction == 0 or _expand(units) != order:
        return ()
    index = units.index(name)
    dest = index + direction
    if not 0 <= dest < len(units):
        return ()
    units.insert(dest, units.pop(index))
    return _expand(units)


def placement_order(chain: tuple[ModuleState, ...], name: str, target: str,
                    after: bool) -> tuple[str, ...]:
    """Resolve a placement against this chain, including an already satisfied request."""
    order = tuple(b.name for b in chain)
    if (name not in _MOVABLE or name not in order or target not in order or name == target
            or (target == "Clone" and after) or _expand(_units(order)) != order):
        return ()
    distance = drop_distance(chain, name, target, after)
    return moved_order(chain, name, distance) if distance else order


def move_module(
    transport: MidiTransport, snapshot: Snapshot, name: str, direction: int,
) -> Snapshot:
    order = moved_order(snapshot.chain, name, direction)
    slot, live = _read_live(transport)
    if (not order or slot != snapshot.active_slot
            or tuple(m.name for m in _chain(live)) != tuple(m.name for m in snapshot.chain)):
        raise PocketMasterError("The Pocket Master chain changed. Refresh and try again.")
    _send_change(transport, b"\x11\x44" + bytes(MODULE_NAMES.index(n) for n in order))
    return _confirm_change(transport, lambda active, chain: active == slot
                           and tuple(m.name for m in chain) == order,
                           "The Pocket Master did not confirm the chain order")


def set_parameter(
    transport: MidiTransport, name: str, model_id: int, index: int, value: float,
    snapshot: Snapshot,
) -> Snapshot:
    model = get_model(name, model_id)
    param = next((p for p in model.parameters if p.index == index), None) if model else None
    if model is None or param is None or not param.minimum <= value <= param.maximum:
        raise PocketMasterError("Unsupported Pocket Master parameter or value")
    slot, live = _read_live(transport)
    if slot != snapshot.active_slot:
        raise PocketMasterError("The active Pocket Master preset changed. Refresh and try again.")
    module = next(block for block in _chain(live) if block.name == name)
    if module.model_id != model_id or len(module.parameters) != PARAMS_PER_MODULE:
        raise PocketMasterError("The Pocket Master effect changed. Refresh and try again.")
    if not isclose(module.parameters[index], value, abs_tol=1e-4):
        _send_change(transport, b"\x11\x48" + pack("<IIf", MODULE_NAMES.index(name), index, value))

    def mismatch(chain: tuple[ModuleState, ...]) -> str:
        updated = next(block for block in chain if block.name == name)
        if updated.model_id != model_id or len(updated.parameters) != PARAMS_PER_MODULE:
            raise PocketMasterError("The Pocket Master effect changed during the read")
        actual = updated.parameters[index]
        if isclose(actual, value, abs_tol=1e-4):
            return ""
        return f"{name} {model.name} · {param.label}: requested {value:g}, pedal reports {actual:g}"

    return _confirm_live(transport, snapshot, mismatch)


def read_stored_preset(transport: MidiTransport, slot: int) -> bytes:
    if not 0 <= slot < PRESET_COUNT:
        raise PocketMasterError("Invalid Pocket Master preset slot")
    record = _read(transport, STORED, pack("<I", slot))
    try:
        prst.validate_record(record)
    except ValueError as exc:
        raise PocketMasterError(str(exc)) from exc
    return record


def _user_slot(slot: int) -> None:
    if not 0 <= slot < USER_PRESET_COUNT:
        raise PocketMasterError("Select a Pocket Master user slot (P01-P50)")


def _verify_stored_preset(transport: MidiTransport, slot: int, expected: bytes) -> None:
    deadline = monotonic() + 4.5
    while True:
        try:
            if read_stored_preset(transport, slot) == expected:
                return
        except ReadTimeout:
            # The pedal can still be busy committing the preset. Retry only the read.
            if monotonic() >= deadline:
                raise
        if monotonic() >= deadline:
            raise PocketMasterError("The Pocket Master stored preset did not match the request")
        sleep(0.05)


def save_current_preset(
    transport: MidiTransport, slot: int, name: bytes, backup: Callable[[bytes], None],
) -> Snapshot:
    """Save the active live buffer to its own user slot after a local backup."""
    _user_slot(slot)
    if not 1 <= len(name) <= 10 or b"\x00" in name:
        raise PocketMasterError("Preset name must contain 1-10 UTF-8 bytes")
    try:
        name.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PocketMasterError("Invalid UTF-8 preset name") from exc
    active, live = _read_live(transport)
    if active != slot:
        raise PocketMasterError("The active Pocket Master preset changed. Refresh and try again.")
    if len(live) != prst.RECORD_SIZE - prst.LIVE_OFFSET:
        raise PocketMasterError("Unsupported Pocket Master live preset format")
    previous = read_stored_preset(transport, slot)
    expected = prst.RECORD_PREFIX + name.ljust(prst.NAME_SIZE, b"\x00") + live
    if expected != previous:
        backup(previous)
        if read_stored_preset(transport, slot) != previous or _read_live(transport) != (slot, live):
            raise PocketMasterError("The Pocket Master preset changed before it could be saved")
        _send_change(transport, b"\x11\x4A" + pack("<I", slot) + name.ljust(10, b"\x00"))
        _verify_stored_preset(transport, slot, expected)
    return read_snapshot(transport)


def _send_restore(transport: MidiTransport, slot: int, data: bytes) -> None:
    message = b"\x11\x4F" + pack("<I", slot) + data[4:]
    chunks = [message[i:i + MAX_FRAGMENT_SIZE] for i in range(0, len(message), MAX_FRAGMENT_SIZE)]
    for index, chunk in enumerate(chunks):
        transport.send(_encode(chunk, len(chunks), index))
        sleep(0.01)

    deadline = monotonic() + 2.0
    while (remaining := deadline - monotonic()) > 0:
        incoming = transport.receive(remaining)
        if incoming is None:
            break
        _, index, body = _decode(incoming)
        if index == 0 and body.startswith(b"\x14\x08"):
            if body == b"\x14\x08\x01":
                return
            if body != b"\x14\x08\x00":
                raise PocketMasterError("The Pocket Master rejected the preset restore")
    raise PocketMasterError("The Pocket Master did not confirm completion of the preset restore")


def restore_preset(
    transport: MidiTransport, slot: int, data: bytes, backup: Callable[[bytes], None],
) -> Snapshot:
    _user_slot(slot)
    try:
        expected = prst.decode(data)
    except ValueError as exc:
        raise PocketMasterError(str(exc)) from exc
    if not all(block.parameters for block in _chain(expected[prst.LIVE_OFFSET:])):
        raise PocketMasterError("Unsupported Pocket Master preset parameter layout")
    previous = read_stored_preset(transport, slot)
    if previous != expected:
        active, live = _read_live(transport)
        if active == slot and live != previous[prst.LIVE_OFFSET:]:
            raise PocketMasterError("The destination preset has unsaved live changes")
        backup(previous)
        if (read_stored_preset(transport, slot) != previous
                or _read_live(transport) != (active, live)):
            raise PocketMasterError("The Pocket Master preset changed before it could be restored")
        _send_restore(transport, slot, data)
        _verify_stored_preset(transport, slot, expected)
    return read_snapshot(transport)
