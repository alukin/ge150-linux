"""Pocket Master protocol tests with a scripted MIDI peer."""

from collections import deque
from struct import pack

import pytest

from ge150.pocket_master import protocol


def frame(index: int, count: int, fragment: bytes) -> bytes:
    body = bytes((count, index, len(fragment))) + fragment
    record = bytes((protocol._crc8(body),)) + body
    return b"\xf0" + bytes(int(nibble, 16) for nibble in record.hex()) + b"\xf7"


def reply(field: bytes, data: bytes) -> list[bytes]:
    message = field + data
    fragments = [message[i:i + 19] for i in range(0, len(message), 19)]
    return [frame(index, len(fragments), fragment) for index, fragment in enumerate(fragments)]


def tlv(tag: int, value: bytes) -> bytes:
    return pack("<HH", tag, len(value)) + value


class ScriptedMidi:
    def __init__(self, exchanges: list[tuple[bytes, list[bytes]]]) -> None:
        self.exchanges = deque(exchanges)
        self.pending: deque[bytes] = deque()

    def send(self, message: bytes) -> None:
        assert not self.pending
        field, frames = self.exchanges.popleft()
        assert protocol._decode(message) == (1, 0, field)
        self.pending.extend(frames)

    def receive(self, timeout: float) -> bytes | None:
        assert timeout > 0
        return self.pending.popleft() if self.pending else None


def test_request_matches_a_hardware_capture() -> None:
    assert protocol._encode(protocol.SETTINGS) == bytes.fromhex(
        "F0 0B 09 00 01 00 00 00 02 01 02 01 00 F7",
    )


def test_snapshot_retries_if_preset_changes_during_read() -> None:
    directory = b"".join(
        pack("<I16s", slot, f"Tone {slot}".encode()) for slot in range(100)
    )
    order = bytes((0, 6, 1, 2, 3, 4, 5, 7, 8, 9))
    live = tlv(2, tlv(0x3001, pack("<I", 1 << 6))
               + tlv(0x3002, order) + tlv(0x3003, pack("<10I", *range(10))))
    current = protocol.CURRENT
    midi = ScriptedMidi([
        (protocol.SETTINGS, reply(protocol.SETTINGS, tlv(0x0101, bytes((2, 2, 1, 1))))),
        (protocol.DIRECTORY, reply(protocol.DIRECTORY, directory)),
        (current, reply(current, pack("<H", 49))),
        (protocol.LIVE, reply(protocol.LIVE, live)),
        (current, reply(current, pack("<H", 50))),
        (current, reply(current, pack("<H", 50))),
        (protocol.LIVE, reply(protocol.LIVE, live)),
        (current, reply(current, pack("<H", 50))),
    ])

    snapshot = protocol.read_snapshot(midi)

    assert len(snapshot.presets) == 100
    assert snapshot.presets[49].label == "P50"
    assert snapshot.presets[snapshot.active_slot] == protocol.PresetName(50, "Tone 50")
    assert snapshot.presets[50].label == "F01"
    assert snapshot.firmware == "2.2.1"
    assert snapshot.chain[1] == protocol.ModuleState("FX2", True, 6)
    assert snapshot.chain[2] == protocol.ModuleState("FX1", False, 1)
    assert not midi.exchanges


def test_incomplete_and_corrupt_multipart_replies_are_rejected() -> None:
    frames = reply(protocol.DIRECTORY, bytes(50))
    missing = ScriptedMidi([(protocol.DIRECTORY, [frames[0], frames[2]])])
    with pytest.raises(protocol.PocketMasterError, match="Out-of-order"):
        protocol._read(missing, protocol.DIRECTORY)
    altered = bytearray(frames[0])
    altered[1] ^= 1
    corrupted = ScriptedMidi([(protocol.DIRECTORY, [bytes(altered)])])
    with pytest.raises(protocol.PocketMasterError, match="checksum"):
        protocol._read(corrupted, protocol.DIRECTORY)


def live_record(threshold: float = 5, enabled: int = 0) -> bytes:
    models = (27, *range(1, 10))
    values = (threshold, *([0.0] * 79))
    return tlv(
        2, tlv(0x3001, pack("<I", enabled)) + tlv(0x3002, bytes(range(10)))
        + tlv(0x3003, pack("<10I", *models)) + tlv(0x3004, pack("<80f", *values)),
    )


def live_exchange(slot: int, record: bytes) -> list[tuple[bytes, list[bytes]]]:
    active = reply(protocol.CURRENT, pack("<H", slot))
    return [(protocol.CURRENT, active), (protocol.LIVE, reply(protocol.LIVE, record)),
            (protocol.CURRENT, active)]


def directory_exchange() -> list[tuple[bytes, list[bytes]]]:
    names = b"".join(pack("<I16s", slot, b"Test") for slot in range(100))
    version = tlv(0x0101, bytes((2, 2, 1, 1)))
    return [(protocol.SETTINGS, reply(protocol.SETTINGS, version)),
            (protocol.DIRECTORY, reply(protocol.DIRECTORY, names))]


def test_preset_switch_checks_dirty_buffer_and_requires_exact_consent() -> None:
    live, saved = live_record(6), live_record()
    stored_request = protocol.STORED + pack("<I", 0)
    check = [
        *live_exchange(0, live),
        (stored_request, reply(protocol.STORED, b"\xff" * 4 + bytes(16) + saved)),
        *live_exchange(0, live),
    ]
    guarded = ScriptedMidi(check)
    with pytest.raises(protocol.UnsavedPreset) as pending:
        protocol.select_preset(guarded, 1, 0, discard=live_record(7))
    assert pending.value.live == live
    assert not guarded.exchanges

    permitted = ScriptedMidi([
        *check, (b"\x11\x43" + pack("<I", 1), reply(b"\x14\x08", b"\x00")),
        *directory_exchange(), *live_exchange(1, saved),
    ])
    snapshot = protocol.select_preset(permitted, 1, 0, discard=pending.value.live)
    assert snapshot.active_slot == 1
    assert not permitted.exchanges


def test_parameter_edit_waits_for_acknowledgement_and_checks_readback() -> None:
    midi = ScriptedMidi([
        *live_exchange(0, live_record(5)),
        (b"\x11\x48" + pack("<IIf", 0, 0, 6), reply(b"\x14\x08", b"\x00")),
        *directory_exchange(), *live_exchange(0, live_record(6)),
    ])
    snapshot = protocol.set_parameter(midi, "NR", 27, 0, 6, 0)
    assert snapshot.chain[0].parameters[0] == 6
    assert not midi.exchanges


def test_bypass_uses_module_id_and_checks_readback() -> None:
    midi = ScriptedMidi([
        *live_exchange(0, live_record()),
        (b"\x11\x49" + pack("<II", 5, 1), reply(b"\x14\x08", b"\x00")),
        *directory_exchange(), *live_exchange(0, live_record(enabled=1 << 5)),
    ])
    snapshot = protocol.set_module_enabled(midi, "EQ", True, 0)
    assert snapshot.chain[5].enabled
    assert not midi.exchanges
