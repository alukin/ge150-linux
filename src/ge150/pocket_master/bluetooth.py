"""Local GATT transport for the Pocket Master's Bluetooth MIDI service."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING

from ge150.pocket_master.protocol import MidiTransport, PocketMasterError, require_pocket_master

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice

_MIDI_SERVICE = "03b80e5a-ede8-4b33-a751-6ce34ec4c700"
_MIDI_IO = "7772e5db-3868-4112-a1a9-f2669d106bf3"
_NAMES = {"pocket master ble", "sonic master ble"}


def _midi_frame(notification: bytes) -> bytes | None:
    # The Pocket Master sends one complete vendor SysEx frame per notification.
    if (len(notification) >= 4 and notification[0] & 0x80
            and notification[1] & 0x80 and notification[2] == 0xF0):
        return notification[2:]
    return None


class BluetoothLink:
    """Reopen the selected pedal on demand without replaying interrupted operations."""

    def __init__(self) -> None:
        self._address: str | None = None

    @contextmanager
    def open(self) -> Iterator[MidiTransport]:
        try:
            from bleak import BleakClient, BleakScanner
            from bleak.exc import BleakError
        except ImportError as exc:
            raise PocketMasterError("Install ge150-linux[bluetooth] for wireless MIDI") from exc

        connection_errors = (BleakError, OSError, TimeoutError)

        async def connect(device: BLEDevice) -> tuple[BleakClient, asyncio.Queue[bytes | None]]:
            queue: asyncio.Queue[bytes | None] = asyncio.Queue()
            client = BleakClient(
                device, timeout=6, services=[_MIDI_SERVICE],
                disconnected_callback=lambda _: queue.put_nowait(None),
            )

            def notify(_: object, data: bytearray) -> None:
                message = _midi_frame(bytes(data))
                if message is not None:
                    queue.put_nowait(message)

            try:
                await asyncio.wait_for(client.connect(), 6)
                await asyncio.wait_for(client.read_gatt_char(_MIDI_IO), 2)
                await asyncio.wait_for(
                    client.start_notify(_MIDI_IO, notify, bluez={"use_start_notify": False}), 2,
                )
            except connection_errors:
                await disconnect(client)
                raise
            return client, queue

        async def disconnect(client: BleakClient) -> None:
            with suppress(*connection_errors):
                await asyncio.wait_for(client.disconnect(), 3)

        async def find_and_connect() -> tuple[BleakClient, asyncio.Queue[bytes | None]]:
            if self._address is not None:
                # After disconnect BlueZ can discard the old device object. Scan for
                # this address instead of trying to reconnect through that object.
                device = await BleakScanner.find_device_by_address(
                    self._address, timeout=4, service_uuids=[_MIDI_SERVICE],
                )
                if device is None:
                    raise PocketMasterError("The selected Pocket Master Bluetooth link is down")
                return await connect(device)
            devices = await BleakScanner.discover(
                timeout=3, return_adv=True, service_uuids=[_MIDI_SERVICE],
            )
            matches = [
                device for device, advertisement in devices.values()
                if (advertisement.local_name or device.name or "").casefold() in _NAMES
            ]
            if not matches:
                raise PocketMasterError(
                    "No Pocket Master BLE found. Enable Bluetooth on the pedal.",
                )
            if len(matches) != 1:
                raise PocketMasterError("More than one Pocket Master Bluetooth device is nearby")
            result = await connect(matches[0])
            self._address = matches[0].address
            return result

        with asyncio.Runner() as runner:
            try:
                client, queue = runner.run(find_and_connect())
            except connection_errors as exc:
                message = f"Pocket Master Bluetooth connection failed: {exc}"
                raise PocketMasterError(message) from exc

            class Transport:
                def send(self, message: bytes) -> None:
                    try:
                        runner.run(asyncio.wait_for(
                            client.write_gatt_char(_MIDI_IO, b"\x80\x80" + message, response=False),
                            2,
                        ))
                    except connection_errors as exc:
                        message = f"Pocket Master Bluetooth send failed: {exc}"
                        raise PocketMasterError(message) from exc

                def receive(self, timeout: float) -> bytes | None:
                    try:
                        message = runner.run(asyncio.wait_for(queue.get(), timeout))
                    except TimeoutError:
                        return None
                    if message is None:
                        raise PocketMasterError("Pocket Master Bluetooth disconnected")
                    return message

            try:
                transport = Transport()
                require_pocket_master(transport)
                yield transport
            finally:
                runner.run(disconnect(client))
