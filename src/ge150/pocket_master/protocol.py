"""Pocket Master USB MIDI protocol and live editing.

Wire format and field identifiers were cross-checked against the Pocket Master
Interoperability Guide at https://github.com/klotznick/pocket-master-interoperability-guide.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from math import isclose
from struct import pack, unpack
from time import monotonic, sleep
from typing import Protocol

from ge150.pocket_master.catalog import get_model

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


def _crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 0xFF
    return crc


def _encode(field: bytes) -> bytes:
    body = bytes((1, 0, len(field))) + field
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
            or size != len(body) or not 1 <= size <= MAX_FRAGMENT_SIZE):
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
        if index < count - 1 and len(body) != MAX_FRAGMENT_SIZE:
            raise PocketMasterError("Short Pocket Master reply fragment")
        fragments.append(body)
        if len(fragments) == expected_count:
            return b"".join(fragments)[len(field):]
    raise PocketMasterError("Timed out reading the Pocket Master")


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
        message = transport.receive(remaining)
        if message is None:
            return  # the subsequent readback will decide whether the write applied
        _, index, body = _decode(message)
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


def set_parameter(
    transport: MidiTransport, name: str, model_id: int, index: int, value: int,
    expected_slot: int,
) -> Snapshot:
    model = get_model(name, model_id)
    param = next((p for p in model.parameters if p.index == index), None) if model else None
    if param is None or not param.minimum <= value <= param.maximum:
        raise PocketMasterError("Unsupported Pocket Master parameter or value")
    slot, live = _read_live(transport)
    if slot != expected_slot:
        raise PocketMasterError("The active Pocket Master preset changed. Refresh and try again.")
    module = next(block for block in _chain(live) if block.name == name)
    if module.model_id != model_id or len(module.parameters) != PARAMS_PER_MODULE:
        raise PocketMasterError("The Pocket Master effect changed. Refresh and try again.")
    if module.parameters[index] != value:
        _send_change(transport, b"\x11\x48" + pack("<IIf", MODULE_NAMES.index(name), index, value))
    def matches(active_slot: int, chain: tuple[ModuleState, ...]) -> bool:
        updated = next(block for block in chain if block.name == name)
        return (active_slot == slot and updated.model_id == model_id and bool(updated.parameters)
                and isclose(updated.parameters[index], value, abs_tol=1e-4))

    return _confirm_change(transport, matches,
                           "The Pocket Master did not confirm the parameter change")
