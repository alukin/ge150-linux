"""Local Pocket Master transport through the Linux ALSA sequencer."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from time import monotonic

from ge150.pocket_master.protocol import MidiTransport, PocketMasterError, Snapshot, read_snapshot


@contextmanager
def open_usb() -> Iterator[MidiTransport]:
    """Use a short-lived sequencer port that can coexist with MIDI subscribers."""
    try:
        from alsa_midi import (
            ALSAError,
            PortCaps,
            SequencerClient,
            SysExEvent,
        )
    except (ImportError, OSError) as exc:
        message = "Pocket Master USB support requires alsa-midi and libasound"
        raise PocketMasterError(message) from exc

    try:
        with closing(SequencerClient("GE150 Editor")) as client:
            destinations = []
            for candidate in client.list_ports(input=True, output=True):
                if not candidate.name.startswith("Pocket Master MIDI"):
                    continue
                card = client.get_client_info(candidate.client_id).card_id
                try:
                    usb_id = Path(f"/proc/asound/card{card}/usbid").read_text().strip()
                except FileNotFoundError:
                    continue
                if usb_id.lower() == "84ef:0284":
                    destinations.append(candidate)
            if not destinations:
                raise PocketMasterError("No Pocket Master USB MIDI port found")
            if len(destinations) != 1:
                raise PocketMasterError("Connect one Pocket Master over USB")

            destination = destinations[0]
            port = client.create_port("Pocket Master Editor",
                                      PortCaps.READ | PortCaps.WRITE | PortCaps.NO_EXPORT)
            port.connect_from(destination)
            port.connect_to(destination)

            class SequencerTransport:
                def send(self, message: bytes) -> None:
                    try:
                        client.event_output(SysExEvent(message), port=port)
                        client.drain_output()
                    except ALSAError as exc:
                        raise PocketMasterError(f"Pocket Master MIDI send failed: {exc}") from exc

                def receive(self, timeout: float) -> bytes | None:
                    deadline = monotonic() + timeout
                    while (remaining := deadline - monotonic()) > 0:
                        try:
                            event = client.event_input(timeout=remaining)
                        except ALSAError as exc:
                            raise PocketMasterError(
                                f"Pocket Master MIDI receive failed: {exc}",
                            ) from exc
                        if event is None:
                            break
                        if isinstance(event, SysExEvent):
                            return bytes(event.data)
                    return None

            yield SequencerTransport()
    except (ALSAError, OSError) as exc:
        raise PocketMasterError(f"Pocket Master MIDI connection failed: {exc}") from exc


def read_usb_snapshot() -> Snapshot:
    with open_usb() as transport:
        return read_snapshot(transport)
