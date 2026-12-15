"""Protocol tests against frames captured from the VeSync app (login frames left out)."""

import pytest

from cosori_kettle.data import BrewMode, KettleData, KettleState, decode_status_event, decode_status_reply
from cosori_kettle.protocol import (
    PROTOCOL_V0,
    Command,
    FrameBuffer,
    FrameError,
    build_frame,
    parse_frame,
    protocol_version,
)

# (seq, command, args, frame the app sent)
APP_COMMANDS = [
    (0x01, Command.STATUS, b"", "a522010400b201404000"),
    (0x03, Command.START, bytes([1, 0, 0, 0, 0]), "a5220309009701f0a3000100000000"),
    (0x04, Command.START, bytes([3, 0, 0, 0, 0]), "a5220409009401f0a3000300000000"),
    (0x05, Command.STOP, b"", "a5220504009701f4a300"),
    (0x06, Command.HOLD, bytes([1, 0, 0x60, 0x09]), "a5220608002a01f2a30001006009"),
    (0x0B, Command.SET_MYBREW_TEMP, bytes([0x87]), "a5220b05000a01f3a30087"),
    (0x0C, Command.BABY_FORMULA, b"\x00", "a5220c05008e01f5a30000"),
    (0x0F, Command.START, bytes([5, 0, 0, 0, 0]), "a5220f09008701f0a3000500000000"),
    (0x10, Command.HOLD, bytes([0, 1, 0x2C, 0x01]), "a5221008005c01f2a30000012c01"),
    (0x11, Command.HOLD, bytes([0, 0, 0, 0]), "a5221108008901f2a30000000000"),
    (0x1B, Command.HOLD, bytes([1, 1, 0x2C, 0x01]), "a5221b08005001f2a30001012c01"),
    (0x1D, Command.MAINTAIN_HOLD, b"\x01", "a5221d05007b01f6a30001"),
    (0x1F, Command.ALERT, b"\x00", "a5221f0500610112a00000"),
    (0x20, Command.ALERT, b"\x01", "a5222005005f0112a00001"),
]

STATUS_REPLY = "a512161d0085014040000000a596a50000000000010000000000000000002c01000001"
EVENT_HEATING = "a522050c0053014140000103cd8100000000"
EVENT_HOLD = "a5222d0c003b014140000105a59601000000"
EVENT_OFF_BASE = "a5223b0c0033014140000000a59600010000"


@pytest.mark.parametrize(("seq", "command", "args", "expected"), APP_COMMANDS)
def test_build_matches_app(seq, command, args, expected):
    assert build_frame(seq, command, args).hex() == expected


@pytest.mark.parametrize("raw", [c[3] for c in APP_COMMANDS] + [STATUS_REPLY, EVENT_HEATING, EVENT_HOLD])
def test_parse_captured(raw):
    frame = parse_frame(bytes.fromhex(raw))
    assert frame.result == 0


def test_parse_rejects_bad_checksum():
    raw = bytearray.fromhex(EVENT_HEATING)
    raw[5] ^= 1
    with pytest.raises(FrameError):
        parse_frame(raw)


def test_buffer_split_and_joined():
    stream = bytes.fromhex("ff" + EVENT_HEATING + STATUS_REPLY)
    buf = FrameBuffer()
    frames = buf.feed(stream[:7]) + buf.feed(stream[7:30]) + buf.feed(stream[30:])
    assert [f.command for f in frames] == [Command.STATUS_EVENT, Command.STATUS]


def test_status_event():
    data = parse_frame(bytes.fromhex(EVENT_HEATING)).data
    assert decode_status_event(data) == {
        "heat_state": 1,
        "mode": 3,
        "target_temp": 205,
        "current_temp": 129,
        "hold_active": False,
        "off_base": False,
    }
    assert decode_status_event(parse_frame(bytes.fromhex(EVENT_HOLD)).data)["hold_active"] is True
    assert decode_status_event(parse_frame(bytes.fromhex(EVENT_OFF_BASE)).data)["off_base"] is True


def test_status_reply():
    values = decode_status_reply(parse_frame(bytes.fromhex(STATUS_REPLY)).data)
    assert values["target_temp"] == 165
    assert values["current_temp"] == 150
    assert values["mybrew_temp"] == 165
    assert values["off_base"] is True
    assert values["hold_seconds"] == 300


def test_kettle_state():
    data = KettleData()
    assert data.state is KettleState.UNKNOWN
    data.update(**decode_status_event(parse_frame(bytes.fromhex(EVENT_HEATING)).data))
    assert data.state is KettleState.HEATING
    assert data.brew_mode is BrewMode.COFFEE
    data.update(off_base=True, heat_state=0)
    assert data.state is KettleState.OFF_BASE
    data.update(off_base=False, heat_state=1, hold_active=True, current_temp=205)
    assert data.state is KettleState.HOLDING


@pytest.mark.parametrize(
    ("software", "version"),
    [("R0007V0012", 1), ("R0007V0013", 1), ("R0008V0001", 1), ("R0007V0011", 0), ("R0006V0020", 0), ("", 1), (None, 1)],
)
def test_protocol_version(software, version):
    assert protocol_version(software) == version


def test_v0_frame():
    frame = build_frame(3, Command.STOP, version=PROTOCOL_V0)
    assert frame[6] == 0x00
    assert frame[5] == sum(frame[:5]) & 0xFF
    assert parse_frame(frame).command == Command.STOP
