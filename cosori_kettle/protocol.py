"""Frame format of the Cosori kettle BLE protocol.

Every frame, in both directions, is::

    A5 | type | seq | length (LE16) | checksum | payload

* ``type`` is ``0x22`` for a command (app -> kettle) or an unsolicited event
  (kettle -> app), and ``0x12`` for the reply to a command (same ``seq``).
* ``length`` is the payload length.
* ``checksum`` is ``0xFF - (sum of every other byte & 0xFF)``.
* The payload starts with ``01 <cmd lo> <cmd hi> 00``; command arguments follow.

That is protocol V1 (firmware R0007V0012 and newer). Older firmware ("V0") starts
the payload with ``00`` and uses the sum of the five header bytes as the checksum.
V0 is implemented from the description in rygwdn/ha-cosori-kettle and is untested.

The protocol was decoded from HCI captures of the VeSync app; see ``PROTOCOL.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum

START = 0xA5
HEADER_LEN = 6

TYPE_COMMAND = 0x22
TYPE_REPLY = 0x12

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000fff2-0000-1000-8000-00805f9b34fb"

#: Bluetooth SIG company ID seen in the kettle's manufacturer data.
MANUFACTURER_ID = 0x06D0

#: The VeSync app writes in 20-byte chunks; the kettle reassembles them.
WRITE_CHUNK = 20


class Command(IntEnum):
    """Command codes (the two bytes after ``01``, read little-endian)."""

    STATUS = 0x4040  # request: full status
    STATUS_EVENT = 0x4041  # unsolicited: short status, sent while state changes
    START = 0xA3F0  # args: <mode> 00 00 00 00
    HOLD = 0xA3F2  # args: <target 00 brew / 01 setting> <enable> <seconds LE16>
    SET_MYBREW_TEMP = 0xA3F3  # args: <temp F>
    STOP = 0xA3F4
    BABY_FORMULA = 0xA3F5  # args: <0/1>; the app sends 00 after every SET_MYBREW_TEMP
    MAINTAIN_HOLD = 0xA3F6  # args: <0/1>
    ALERT = 0xA012  # args: <0/1>
    BIND = 0xD180  # args: ASCII key; accepted only in pairing mode
    LOGIN = 0xD181  # args: ASCII key; required before any other command


PROTOCOL_V0 = 0x00
PROTOCOL_V1 = 0x01


def checksum(frame: bytes | bytearray) -> int:
    """Return the checksum for a frame (the byte at index 5 is ignored).

    The protocol version is the first payload byte.
    """
    if len(frame) > HEADER_LEN and frame[HEADER_LEN] == PROTOCOL_V0:
        return sum(frame[:5]) & 0xFF
    total = sum(frame) - frame[5]
    return 0xFF - (total & 0xFF)


def protocol_version(software_version: str | None) -> int:
    """Pick the protocol version from the firmware string, for example ``R0007V0012``.

    R0007V0012 and newer use V1; older versions use V0; unknown strings get V1.
    """
    match = re.fullmatch(r"R(\d+)V(\d+)", (software_version or "").strip())
    if match is None:
        return PROTOCOL_V1
    return PROTOCOL_V1 if (int(match[1]), int(match[2])) >= (7, 12) else PROTOCOL_V0


def build_frame(
    seq: int,
    command: Command | int,
    args: bytes = b"",
    frame_type: int = TYPE_COMMAND,
    version: int = PROTOCOL_V1,
) -> bytes:
    """Build a complete frame for ``command`` with ``args``."""
    payload = bytes([version, command & 0xFF, (command >> 8) & 0xFF, 0x00]) + args
    frame = bytearray([START, frame_type, seq & 0xFF, len(payload) & 0xFF, len(payload) >> 8, 0x00]) + payload
    frame[5] = checksum(frame)
    return bytes(frame)


@dataclass(frozen=True, slots=True)
class Frame:
    """A decoded frame."""

    frame_type: int
    seq: int
    command: int
    result: int
    """The byte after the command code: 00 in commands and in successful replies."""
    data: bytes
    """Everything after the 4-byte payload header."""

    @property
    def is_reply(self) -> bool:
        return self.frame_type == TYPE_REPLY


class FrameError(ValueError):
    """A frame could not be decoded."""


def parse_frame(frame: bytes | bytearray) -> Frame:
    """Decode one complete frame."""
    if len(frame) < HEADER_LEN + 4 or frame[0] != START:
        raise FrameError(f"Not a frame: {bytes(frame).hex()}")
    length = frame[3] | frame[4] << 8
    if len(frame) != HEADER_LEN + length:
        raise FrameError(f"Length {length} does not match frame {bytes(frame).hex()}")
    if checksum(frame) != frame[5]:
        raise FrameError(f"Bad checksum in frame {bytes(frame).hex()}")
    payload = bytes(frame[HEADER_LEN:])
    return Frame(
        frame_type=frame[1],
        seq=frame[2],
        command=payload[1] | payload[2] << 8,
        result=payload[3],
        data=payload[4:],
    )


class FrameBuffer:
    """Reassemble frames from a stream of notifications.

    One notification usually holds one frame, but nothing in the protocol
    guarantees that, so split and joined frames are handled too.
    """

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes | bytearray) -> list[Frame]:
        """Add received bytes and return every complete, valid frame."""
        self._buf += data
        frames: list[Frame] = []
        while True:
            start = self._buf.find(START)
            if start < 0:
                self._buf.clear()
                return frames
            del self._buf[:start]
            if len(self._buf) < HEADER_LEN:
                return frames
            total = HEADER_LEN + (self._buf[3] | self._buf[4] << 8)
            if len(self._buf) < total:
                return frames
            raw = bytes(self._buf[:total])
            try:
                frames.append(parse_frame(raw))
            except FrameError:
                # Resynchronise on the next start byte.
                del self._buf[:1]
                continue
            del self._buf[:total]
