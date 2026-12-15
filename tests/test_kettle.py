"""CosoriKettle tests with a fake BLE client that answers like the kettle."""

from unittest.mock import MagicMock

import pytest

from cosori_kettle import kettle as kettle_module
from cosori_kettle.data import BrewMode
from cosori_kettle.kettle import CommandError, CosoriKettle, InvalidKeyError, PairingError, generate_key
from cosori_kettle.protocol import TYPE_REPLY, build_frame, parse_frame

STATUS_DATA = bytes.fromhex("0000a596a50000000000000000000000000000002c01000001")


class FakeClient:
    """Reply to each complete command with an ack (and status data for STATUS)."""

    def __init__(self, result: int = 0) -> None:
        self.is_connected = True
        self.notify = None
        self.written = bytearray()
        self.sent = []
        self.result = result
        self.login_result = 0

    async def start_notify(self, _uuid, callback):
        self.notify = callback

    async def stop_notify(self, _uuid):
        pass

    async def read_gatt_char(self, uuid):
        return bytearray(b"1.0.00" if uuid.startswith("00002a27") else b"R0007V0012")

    async def disconnect(self):
        self.is_connected = False

    async def write_gatt_char(self, _uuid, data, response=True):
        assert len(data) <= 20
        self.written += data
        total = 6 + (self.written[3] | self.written[4] << 8)
        if len(self.written) < total:
            return
        frame = parse_frame(bytes(self.written))
        self.written.clear()
        self.sent.append(frame)
        login_data = bytes([self.login_result]) if frame.command in (0xD180, 0xD181) else b""
        reply = build_frame(frame.seq, frame.command, login_data, frame_type=TYPE_REPLY)
        reply = bytearray(reply)
        reply[9] = self.result
        if frame.command == 0x4040:
            reply = bytearray(build_frame(frame.seq, frame.command, STATUS_DATA, frame_type=TYPE_REPLY))
        reply[5] = 0
        from cosori_kettle.protocol import checksum

        reply[5] = checksum(reply)
        self.notify(None, reply)


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient()

    async def establish(*_args, **_kwargs):
        return client

    monkeypatch.setattr(kettle_module, "establish_connection", establish)
    return client


@pytest.fixture
def kettle(fake):
    device = MagicMock()
    device.address = "C2:4C:D7:3A:79:34"
    device.name = "Cosori Gooseneck Kettle"
    return CosoriKettle(device, "0" * 32)


async def test_update(kettle, fake):
    changes = []
    kettle.register_callback(changes.append)
    data = await kettle.update()
    assert data.current_temp == 150
    assert data.mybrew_temp == 165
    assert data.hold_seconds == 300
    assert data.software_version == "R0007V0012"
    assert changes


async def test_start_mybrew(kettle, fake):
    await kettle.start_mybrew(172)
    assert fake.sent[0].command == 0xD181
    assert [(f.command, f.data) for f in fake.sent[1:]] == [
        (0xA3F3, bytes([172])),
        (0xA3F5, b"\x00"),
        (0xA3F0, bytes([5, 0, 0, 0, 0])),
    ]
    assert kettle.data.mybrew_temp == 172


async def test_hold_and_settings(kettle, fake):
    await kettle.set_hold(True, 5)
    await kettle.set_hold(False, 5)
    await kettle.set_always_hold(False, 30)
    await kettle.set_maintain_hold(True)
    await kettle.set_alert(False)
    assert [f.data.hex() for f in fake.sent[1:]] == ["00012c01", "00000000", "01000807", "01", "00"]
    assert kettle.data.always_hold is False
    assert kettle.data.maintain_hold is True
    assert kettle.data.alert is False


async def test_sequence_numbers_increase(kettle, fake):
    await kettle.start(BrewMode.GREEN)
    await kettle.stop()
    assert [f.seq for f in fake.sent] == [0, 1, 2]  # login, start, stop


async def test_rejected_command(kettle, fake):
    fake.result = 1
    with pytest.raises(CommandError):
        await kettle.stop()


async def test_validation(kettle):
    with pytest.raises(ValueError):
        await kettle.set_mybrew_temp(250)
    with pytest.raises(ValueError):
        await kettle.set_hold(True, 0)
    with pytest.raises(ValueError):
        await kettle.start(BrewMode.NONE)


async def test_rejected_login_disconnects(kettle, fake):
    fake.result = 1
    with pytest.raises(CommandError):
        await kettle.update()
    assert not kettle.is_connected


def test_key_validation():
    with pytest.raises(ValueError):
        CosoriKettle(MagicMock(), "short")


async def test_wrong_key(kettle, fake):
    fake.login_result = 1
    with pytest.raises(InvalidKeyError):
        await kettle.update()
    assert not kettle.is_connected


async def test_pair(kettle, fake):
    await kettle.pair()
    assert [f.command for f in fake.sent] == [0xD180, 0xD181]
    assert fake.sent[0].data == kettle.key.encode()


async def test_pair_refused(kettle, fake):
    fake.login_result = 1
    with pytest.raises(PairingError):
        await kettle.pair()
    assert not kettle.is_connected


def test_generate_key():
    key = generate_key()
    assert len(key) == 32
    assert key != generate_key()
