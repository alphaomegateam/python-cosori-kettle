"""Connection to a Cosori kettle."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from typing import TYPE_CHECKING

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection

from .data import (
    MAX_HOLD_MINUTES,
    MAX_TEMP_F,
    MIN_HOLD_MINUTES,
    MIN_TEMP_F,
    BrewMode,
    KettleData,
    decode_status_event,
    decode_status_reply,
)
from .protocol import (
    NOTIFY_UUID,
    PROTOCOL_V1,
    WRITE_CHUNK,
    WRITE_UUID,
    Command,
    Frame,
    FrameBuffer,
    build_frame,
    protocol_version,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice

_LOGGER = logging.getLogger(__name__)

REPLY_TIMEOUT = 5.0
HARDWARE_REVISION_UUID = "00002a27-0000-1000-8000-00805f9b34fb"
SOFTWARE_REVISION_UUID = "00002a28-0000-1000-8000-00805f9b34fb"


class CommandError(Exception):
    """The kettle rejected a command or did not reply."""


class InvalidKeyError(CommandError):
    """The kettle rejected the login key."""


class PairingError(CommandError):
    """The kettle refused the new key: it is not in pairing mode."""


def generate_key() -> str:
    """Make a new random login key (32 hex characters, like the VeSync app's)."""
    return secrets.token_hex(16)


class CosoriKettle:
    """Keep a connection to the kettle, send commands and track its state."""

    def __init__(self, ble_device: BLEDevice, key: str) -> None:
        """``key`` is the kettle's 32-character login key (see README)."""
        if len(key) != 32 or not key.isascii():
            raise ValueError("The key must be 32 ASCII characters")
        self.device = ble_device
        self.key = key
        self.data = KettleData()
        self._client: BleakClient | None = None
        self._connect_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._buffer = FrameBuffer()
        self._seq = 0
        self.protocol_version = PROTOCOL_V1
        self._pending: dict[int, asyncio.Future[Frame]] = {}
        self._callbacks: list[Callable[[KettleData], None]] = []
        self._expected_disconnect = False

    # -- connection -------------------------------------------------------

    def set_ble_device(self, ble_device: BLEDevice) -> None:
        """Use a newer BLEDevice (for example from a better proxy)."""
        self.device = ble_device

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def connect(self, *, pair: bool = False) -> None:
        """Connect, subscribe to status frames, read the device info and log in.

        With ``pair=True`` the key is first bound to the kettle. The kettle
        accepts that only in pairing mode (right after its base gets power),
        and the key replaces any key bound before, such as the VeSync app's.
        """
        if self.is_connected and not pair:
            return
        async with self._connect_lock:
            if self.is_connected and not pair:
                return
            if self.is_connected:
                await self.disconnect()
            _LOGGER.debug("Connecting to %s", self.device)
            client = await establish_connection(
                BleakClient,
                self.device,
                self.device.name or self.device.address,
                disconnected_callback=self._on_disconnect,
                ble_device_callback=lambda: self.device,
            )
            self._expected_disconnect = False
            self._buffer = FrameBuffer()
            try:
                await client.start_notify(NOTIFY_UUID, self._on_notify)
                await self._read_device_info(client)
            except BleakError:
                with contextlib.suppress(BleakError):
                    await client.disconnect()
                raise
            self._client = client
            try:
                if pair:
                    await self._bind()
                await self._login()
            except (BleakError, CommandError):
                await self.disconnect()
                raise

    async def _read_device_info(self, client: BleakClient) -> None:
        values = {}
        for key, uuid in (("hardware_version", HARDWARE_REVISION_UUID), ("software_version", SOFTWARE_REVISION_UUID)):
            try:
                values[key] = bytes(await client.read_gatt_char(uuid)).decode(errors="replace").strip("\x00")
            except BleakError as err:
                _LOGGER.debug("Could not read %s: %s", key, err)
        self._apply(values)
        self.protocol_version = protocol_version(self.data.software_version)

    async def _bind(self) -> None:
        reply = await self._send(Command.BIND, self.key.encode("ascii"), connect=False)
        if reply.data[:1] != b"\x00":
            raise PairingError("The kettle refused the key. Unplug its base, plug it in again and retry.")

    async def pair(self) -> None:
        """Bind :attr:`key` to the kettle and connect. See :meth:`connect`."""
        await self.connect(pair=True)

    async def _login(self) -> None:
        """The kettle drops the connection at any other command before this."""
        reply = await self._send(Command.LOGIN, self.key.encode("ascii"), connect=False)
        # The reply's result byte is always 00; the first data byte says if the key was accepted.
        if reply.data[:1] != b"\x00":
            raise InvalidKeyError("The kettle rejected the login key")

    async def disconnect(self) -> None:
        """Disconnect on purpose."""
        self._expected_disconnect = True
        client, self._client = self._client, None
        if client is not None and client.is_connected:
            with contextlib.suppress(BleakError):
                await client.stop_notify(NOTIFY_UUID)
            await client.disconnect()

    def _on_disconnect(self, _client: BleakClient) -> None:
        if not self._expected_disconnect:
            _LOGGER.debug("%s disconnected unexpectedly", self.device.address)
        self._client = None
        for future in self._pending.values():
            if not future.done():
                future.set_exception(BleakError("Disconnected"))
        self._pending.clear()

    @contextlib.asynccontextmanager
    async def connection(self) -> AsyncGenerator[CosoriKettle]:
        """Connect for the duration of a ``with`` block."""
        await self.connect()
        try:
            yield self
        finally:
            await self.disconnect()

    # -- callbacks --------------------------------------------------------

    def register_callback(self, callback: Callable[[KettleData], None]) -> Callable[[], None]:
        """Call ``callback`` whenever the state changes. Returns an unregister function."""
        self._callbacks.append(callback)

        def unregister() -> None:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

        return unregister

    def _apply(self, values: dict[str, object]) -> None:
        if self.data.update(**values):
            for callback in list(self._callbacks):
                callback(self.data)

    # -- frames -----------------------------------------------------------

    def _on_notify(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        for frame in self._buffer.feed(data):
            self.handle_frame(frame)

    def handle_frame(self, frame: Frame) -> None:
        """Process one frame from the kettle."""
        _LOGGER.debug("Frame: %s", frame)
        if frame.is_reply:
            if frame.command == Command.STATUS:
                try:
                    self._apply(decode_status_reply(frame.data))
                except ValueError as err:
                    _LOGGER.debug("%s", err)
            if (future := self._pending.pop(frame.seq, None)) and not future.done():
                future.set_result(frame)
            return
        if frame.command == Command.STATUS_EVENT:
            try:
                self._apply(decode_status_event(frame.data))
            except ValueError as err:
                _LOGGER.debug("%s", err)
        else:
            _LOGGER.debug("Unhandled event %04x: %s", frame.command, frame.data.hex())

    async def _send(self, command: Command, args: bytes = b"", *, connect: bool = True) -> Frame:
        """Send a command and wait for its reply."""
        if connect:
            await self.connect()
        if self._client is None:
            raise BleakError("Not connected")
        async with self._write_lock:
            seq = self._seq
            self._seq = (self._seq + 1) & 0xFF
            frame = build_frame(seq, command, args, version=self.protocol_version)
            future: asyncio.Future[Frame] = asyncio.get_running_loop().create_future()
            self._pending[seq] = future
            secret = command in (Command.LOGIN, Command.BIND)
            _LOGGER.debug("Send %s: %s", command.name, "<key>" if secret else frame.hex())
            try:
                for i in range(0, len(frame), WRITE_CHUNK):
                    await self._client.write_gatt_char(WRITE_UUID, frame[i : i + WRITE_CHUNK], response=True)
                reply = await asyncio.wait_for(future, REPLY_TIMEOUT)
            except TimeoutError as err:
                raise CommandError(f"No reply to {command.name}") from err
            finally:
                self._pending.pop(seq, None)
                if future.done() and not future.cancelled():
                    future.exception()  # mark as retrieved
        if reply.result != 0:
            raise CommandError(f"{command.name} failed with result {reply.result}")
        return reply

    # -- commands ---------------------------------------------------------

    async def update(self) -> KettleData:
        """Request a full status."""
        await self._send(Command.STATUS)
        return self.data

    async def start(self, mode: BrewMode) -> None:
        """Start heating with a preset, or with MyBrew."""
        if mode is BrewMode.NONE:
            raise ValueError("Use stop() to stop heating")
        await self._send(Command.START, bytes([mode, 0, 0, 0, 0]))

    async def set_mybrew_temp(self, temp_f: int) -> None:
        """Set the MyBrew temperature, in Fahrenheit."""
        temp_f = int(temp_f)
        if not MIN_TEMP_F <= temp_f <= MAX_TEMP_F:
            raise ValueError(f"Temperature must be {MIN_TEMP_F}-{MAX_TEMP_F} F")
        await self._send(Command.SET_MYBREW_TEMP, bytes([temp_f]))
        await self._send(Command.BABY_FORMULA, b"\x00")  # as the app does
        self._apply({"mybrew_temp": temp_f})

    async def start_mybrew(self, temp_f: int | None = None) -> None:
        """Heat to ``temp_f`` (or the current MyBrew temperature)."""
        if temp_f is not None:
            await self.set_mybrew_temp(temp_f)
        await self.start(BrewMode.MYBREW)

    async def stop(self) -> None:
        """Stop heating."""
        await self._send(Command.STOP)

    @staticmethod
    def _hold_args(target: int, enable: bool, minutes: int) -> bytes:
        if not MIN_HOLD_MINUTES <= minutes <= MAX_HOLD_MINUTES:
            raise ValueError(f"Hold time must be {MIN_HOLD_MINUTES}-{MAX_HOLD_MINUTES} minutes")
        seconds = minutes * 60 if enable else 0
        return bytes([target, int(enable)]) + seconds.to_bytes(2, "little")

    async def set_hold(self, enable: bool, minutes: int) -> None:
        """Turn Hold Temp on or off for the brew that is running now."""
        await self._send(Command.HOLD, self._hold_args(0, enable, minutes))
        self._apply({"hold_active": enable})

    async def set_always_hold(self, enable: bool, minutes: int) -> None:
        """Set the "Always Hold Temp" setting and the default hold time."""
        args = bytes([1, int(enable)]) + self._hold_args(1, True, minutes)[2:]
        await self._send(Command.HOLD, args)
        self._apply({"always_hold": enable, "hold_seconds": minutes * 60})

    async def set_maintain_hold(self, enable: bool) -> None:
        """Keep holding if the kettle is back on the base within 60 seconds."""
        await self._send(Command.MAINTAIN_HOLD, bytes([int(enable)]))
        self._apply({"maintain_hold": enable})

    async def set_alert(self, enable: bool) -> None:
        """Beep when the target temperature is reached."""
        await self._send(Command.ALERT, bytes([int(enable)]))
        self._apply({"alert": enable})
