"""Pocket Master USB MIDI reads and decoding.

Wire format and field identifiers were cross-checked against the Pocket Master
Interoperability Guide at https://github.com/klotznick/pocket-master-interoperability-guide.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from struct import unpack
from time import monotonic
from typing import Protocol

SETTINGS = b"\x12\x10"
DIRECTORY = b"\x12\x40"
CURRENT = b"\x12\x43"
LIVE = b"\x12\x41"
PRESET_COUNT = 100
USER_PRESET_COUNT = 50
MODULE_NAMES = ("NR", "FX1", "DRV", "AMP", "IR", "EQ", "FX2", "DLY", "RVB", "Clone")
MAX_FRAGMENT_SIZE = 19


class PocketMasterError(Exception):
    """A connection or protocol error specific to the Pocket Master."""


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


def _read(transport: MidiTransport, field: bytes, timeout: float = 2.0) -> bytes:
    transport.send(_encode(field))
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
    return tuple(ModuleState(MODULE_NAMES[index], bool(mask & (1 << index)), model_ids[index])
                 for index in order)


def read_snapshot(transport: MidiTransport) -> Snapshot:
    """Read the directory and live chain without switching or changing a preset."""
    firmware = _firmware(_read(transport, SETTINGS))
    presets = _directory(_read(transport, DIRECTORY))
    for _ in range(2):
        slot = _active_slot(_read(transport, CURRENT))
        chain = _chain(_read(transport, LIVE))
        if slot == _active_slot(_read(transport, CURRENT)):
            return Snapshot(firmware, presets, slot, chain)
    raise PocketMasterError("The active Pocket Master preset changed during the read")
