"""Sonicake Pocket Master .prst files."""

from struct import unpack

PRODUCT = b"Pocket Master".ljust(18, b"\x00")
RECORD_SIZE = 494
RECORD_PREFIX = b"\xff" * 4
NAME_SIZE = 16
LIVE_OFFSET = len(RECORD_PREFIX) + NAME_SIZE
SUPPORTED_VERSIONS = (0, 2)
HEADER_SIZE = len(PRODUCT) + 3
FILE_SIZE = HEADER_SIZE + RECORD_SIZE


def crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 0xFF
    return crc


def validate_record(record: bytes) -> None:
    if len(record) != RECORD_SIZE or not record.startswith(RECORD_PREFIX):
        raise ValueError("Invalid Pocket Master stored preset record")


def encode(record: bytes) -> bytes:
    validate_record(record)
    return PRODUCT + b"\x02\x00" + bytes((crc8(record),)) + record


def decode(data: bytes) -> bytes:
    if len(data) != FILE_SIZE or not data.startswith(PRODUCT):
        raise ValueError("This file is not a Sonicake Pocket Master preset")
    version, checksum = unpack("<HB", data[len(PRODUCT):HEADER_SIZE])
    if version not in SUPPORTED_VERSIONS:
        raise ValueError("Unsupported Pocket Master preset file version")
    record = data[HEADER_SIZE:]
    if crc8(record) != checksum:
        raise ValueError("Pocket Master preset file checksum mismatch")
    validate_record(record)
    return record
