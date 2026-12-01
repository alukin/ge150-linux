"""Local Pocket Master backup archives and pre-write backups."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import strftime
from typing import BinaryIO
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from ge150.pocket_master import prst
from ge150.pocket_master.protocol import (
    USER_PRESET_COUNT,
    MidiTransport,
    PocketMasterError,
    PresetName,
    Snapshot,
    read_stored_preset,
    restore_preset,
    save_current_preset,
)


def _write_atomic(path: Path, write: Callable[[BinaryIO], object]) -> None:
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            write(file)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def backup_user_presets(transport: MidiTransport, path: Path) -> None:
    def write(file: BinaryIO) -> None:
        with ZipFile(file, "w") as archive:
            for slot in range(USER_PRESET_COUNT):
                record = read_stored_preset(transport, slot)
                name = PresetName(slot, "").label
                archive.writestr(f"{name}.prst", prst.encode(record))

    _write_atomic(path, write)


def read_backup(path: Path, slot: int) -> bytes:
    try:
        if path.suffix.lower() == ".zip":
            member = f"{PresetName(slot, '').label}.prst"
            with ZipFile(path) as archive, archive.open(member) as source:
                data = source.read(prst.FILE_SIZE + 1)
        else:
            with path.open("rb") as file:
                data = file.read(prst.FILE_SIZE + 1)
        prst.decode(data)
    except KeyError as exc:
        raise PocketMasterError(f"This backup does not contain {member}") from exc
    except (BadZipFile, OSError, ValueError) as exc:
        raise PocketMasterError(str(exc)) from exc
    return data


def _with_prewrite_backup(
    slot: int, operation: Callable[[Callable[[bytes], None]], Snapshot],
) -> tuple[Snapshot, Path | None]:
    path: Path | None = None

    def backup(record: bytes) -> None:
        nonlocal path
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        directory = base / "ge150" / "pocket-master" / "backups"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = strftime("%Y%m%d-%H%M%S")
        label = PresetName(slot, "").label
        destination = directory / f"{stamp}-{label}-{uuid4().hex[:8]}.prst"
        data = prst.encode(record)
        _write_atomic(destination, lambda file: file.write(data))
        path = destination

    try:
        result = operation(backup)
    except (PocketMasterError, OSError) as exc:
        if path is not None:
            raise PocketMasterError(f"{exc}. Previous preset backup: {path}") from exc
        raise PocketMasterError(str(exc)) from exc
    return result, path


def save_with_backup(
    transport: MidiTransport, slot: int, name: str,
) -> tuple[Snapshot, Path | None]:
    return _with_prewrite_backup(
        slot, lambda backup: save_current_preset(transport, slot, name.encode("utf-8"), backup),
    )


def restore_with_backup(
    transport: MidiTransport, slot: int, path: Path,
) -> tuple[Snapshot, Path | None]:
    data = read_backup(path, slot)
    return _with_prewrite_backup(
        slot, lambda backup: restore_preset(transport, slot, data, backup),
    )
