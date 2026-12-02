"""Pocket Master protocol tests with a scripted MIDI peer."""

from collections import deque
from collections.abc import Sequence
from pathlib import Path
from struct import pack
from zipfile import ZipFile

import pytest

from ge150.pocket_master import backups, protocol, prst
from ge150.pocket_master.bluetooth import _midi_frame


def frame(index: int, count: int, fragment: bytes) -> bytes:
    body = bytes((count, index, len(fragment))) + fragment
    record = bytes((protocol._crc8(body),)) + body
    return b"\xf0" + bytes(int(nibble, 16) for nibble in record.hex()) + b"\xf7"


def reply(field: bytes, data: bytes, chunk_size: int = 19) -> list[bytes]:
    message = field + data
    fragments = [message[i:i + chunk_size] for i in range(0, len(message), chunk_size)]
    return [frame(index, len(fragments), fragment) for index, fragment in enumerate(fragments)]


def tlv(tag: int, value: bytes) -> bytes:
    return pack("<HH", tag, len(value)) + value


class ScriptedMidi:
    def __init__(self, exchanges: Sequence[tuple[bytes | tuple[int, int, bytes], list[bytes]]],
                 ) -> None:
        self.exchanges = deque(exchanges)
        self.pending: deque[bytes] = deque()

    def send(self, message: bytes) -> None:
        assert not self.pending
        field, frames = self.exchanges.popleft()
        assert protocol._decode(message) == ((1, 0, field) if isinstance(field, bytes) else field)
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


def test_bluetooth_framing_and_model_identity() -> None:
    record = tlv(0x00FF, tlv(0x0002, b"\x0AEMQ")) + tlv(0x02, bytes(140))
    frames = reply(protocol.LIVE, record, chunk_size=100)
    assert _midi_frame(b"") is None
    assert _midi_frame(b"\x80\x80" + frames[0]) == frames[0]
    protocol.require_pocket_master(ScriptedMidi([(protocol.LIVE, frames)]))
    wrong = reply(protocol.LIVE, tlv(0x00FF, tlv(0x0002, b"\x1EEMQ")))
    with pytest.raises(protocol.PocketMasterError, match="did not identify"):
        protocol.require_pocket_master(ScriptedMidi([(protocol.LIVE, wrong)]))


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
        (protocol.CURRENT, []), *live_exchange(0, live_record(6)),
    ])
    initial = protocol.Snapshot("2.2", (), 0, protocol._chain(live_record(5)))
    snapshot = protocol.set_parameter(midi, "NR", 27, 0, 6, initial)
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


def stored_record(live: bytes, name: bytes = b"Tone") -> bytes:
    if len(live) != 474:
        live += tlv(3, bytes(474 - len(live) - 4))
    return prst.RECORD_PREFIX + name.ljust(prst.NAME_SIZE, b"\x00") + live


def stored_exchange(slot: int, record: bytes) -> tuple[bytes, list[bytes]]:
    return protocol.STORED + pack("<I", slot), reply(protocol.STORED, record)


def test_prst_round_trip_and_corrupt_input() -> None:
    record = stored_record(live_record())
    data = prst.encode(record)
    assert len(data) == 515 and prst.decode(data) == record
    with pytest.raises(ValueError, match="checksum"):
        prst.decode(data[:-1] + bytes((data[-1] ^ 1,)))


def test_backup_archive_replaces_output_only_after_complete_read(tmp_path: Path) -> None:
    output = tmp_path / "presets.zip"
    output.write_bytes(b"existing backup")
    record = stored_record(live_record())
    broken = ScriptedMidi([stored_exchange(0, record), (protocol.STORED + pack("<I", 1), [])])
    with pytest.raises(protocol.PocketMasterError, match="Timed out"):
        backups.backup_user_presets(broken, output)
    assert output.read_bytes() == b"existing backup"
    assert list(tmp_path.iterdir()) == [output]

    complete = ScriptedMidi([stored_exchange(slot, record) for slot in range(50)])
    backups.backup_user_presets(complete, output)
    assert prst.decode(backups.read_backup(output, 49)) == record
    with ZipFile(output) as archive:
        assert len(archive.namelist()) == 50


def test_save_does_not_send_write_if_local_backup_fails() -> None:
    old = stored_record(live_record())
    new = stored_record(live_record(6), b"New")
    midi = ScriptedMidi([*live_exchange(0, new[20:]), stored_exchange(0, old)])

    def fail(_: bytes) -> None:
        raise OSError("backup directory read-only")

    with pytest.raises(OSError, match="read-only"):
        protocol.save_current_preset(midi, 0, b"New", fail)
    assert not midi.exchanges


def test_save_verifies_active_destination_and_complete_readback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    old = stored_record(live_record())
    new = stored_record(live_record(6), b"New")
    live = new[prst.LIVE_OFFSET:]
    valid = ScriptedMidi([
        *live_exchange(0, live), stored_exchange(0, old),
        stored_exchange(0, old), *live_exchange(0, live),
        (b"\x11\x4a" + pack("<I10s", 0, b"New"), reply(b"\x14\x08", b"\x00")),
        (protocol.STORED + pack("<I", 0), []),
        stored_exchange(0, new),
        *directory_exchange(), *live_exchange(0, live),
    ])
    snapshot, path = backups.save_with_backup(valid, 0, "New")
    assert snapshot.active_slot == 0 and not valid.exchanges
    assert path is not None and prst.decode(path.read_bytes()) == old
    assert path.parent == tmp_path / "ge150" / "pocket-master" / "backups"

    for factory_slot in (50, 99):
        with pytest.raises(protocol.PocketMasterError, match="user slot"):
            protocol.save_current_preset(ScriptedMidi([]), factory_slot, b"New", lambda _: None)


def test_restore_sends_documented_frames_and_requires_terminal_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(protocol, "sleep", lambda _: None)
    old = stored_record(live_record())
    new = stored_record(live_record(6))
    data = prst.encode(new)
    wire = b"\x11\x4f" + pack("<I", 0) + data[4:]
    chunks = [wire[i:i + 19] for i in range(0, len(wire), 19)]
    before = [
        stored_exchange(0, old), *live_exchange(1, old[20:]),
        stored_exchange(0, old), *live_exchange(1, old[20:]),
    ]
    frames = [((28, index, part), []) for index, part in enumerate(chunks[:-1])]
    previous = []
    successful = ScriptedMidi([
        *before, *frames,
        ((28, 27, chunks[-1]), [*reply(b"\x14\x08", b"\x00"), *reply(b"\x14\x08", b"\x01")]),
        stored_exchange(0, new), *directory_exchange(), *live_exchange(1, old[20:]),
    ])
    result = protocol.restore_preset(successful, 0, data, previous.append)
    assert result.active_slot == 1 and previous == [old]
    assert not successful.exchanges

    stopped = ScriptedMidi([
        *before, *frames, ((28, 27, chunks[-1]), reply(b"\x14\x08", b"\x00")),
    ])
    with pytest.raises(protocol.PocketMasterError, match="did not confirm completion"):
        protocol.restore_preset(stopped, 0, data, previous.append)
    assert not stopped.exchanges


def test_fx2_flanger_and_mouse_reorder_match_captured_commands() -> None:
    flanger = next(i for i, m in protocol.model_choices("FX2").items() if m.name == "Flanger")
    before = live_record()
    models = (27, *range(1, 10))
    after = before.replace(tlv(0x3003, pack("<10I", *models)),
                           tlv(0x3003, pack("<10I", *models[:6], flanger, *models[7:])))
    capture = bytes.fromhex(
        "f0040500010000000e01010407000600000000000000060000000000000101000000000004f7")
    midi = ScriptedMidi([*live_exchange(0, before), (protocol._decode(capture)[2], []),
                         (protocol.CURRENT, []), *live_exchange(0, after)])
    initial = protocol.Snapshot("2.2.1", (), 0, protocol._chain(before))
    result = protocol.set_model(midi, initial.chain[6], flanger, initial)
    assert result.chain[6].model_id == flanger
    distance = protocol.drop_distance(result.chain, "FX2", "AMP", False)
    order = bytes([0, 1, 6, 2, 3, 4, 5, 7, 8, 9])
    reordered = after.replace(tlv(0x3002, bytes(range(10))), tlv(0x3002, order))
    capture = bytes.fromhex("f00f0900010000000c010104040000000100060002000300040005000700080009f7")
    midi = ScriptedMidi([*live_exchange(0, after), (protocol._decode(capture)[2], []),
                         *directory_exchange(), *live_exchange(0, reordered)])
    result = protocol.move_module(midi, result, "FX2", distance)
    assert tuple(m.name for m in result.chain) == tuple(protocol.MODULE_NAMES[i] for i in order)
    assert protocol.moved_order(result.chain, "AMP", -1) == ()
