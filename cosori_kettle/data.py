"""Kettle state and status decoding."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from enum import IntEnum, StrEnum

MIN_TEMP_F = 104
MAX_TEMP_F = 212
MIN_HOLD_MINUTES = 1
MAX_HOLD_MINUTES = 60
DEFAULT_HOLD_MINUTES = 30


class BrewMode(IntEnum):
    """The ``mode`` byte of the START command and the status frames."""

    NONE = 0
    GREEN = 1  # 180 F
    OOLONG = 2  # 195 F (not seen in a capture; inferred from the preset order)
    COFFEE = 3  # 205 F
    BOIL = 4  # 212 F, the "Boil/Black" preset
    MYBREW = 5  # the custom temperature set with SET_MYBREW_TEMP


PRESET_TEMPS_F: dict[BrewMode, int] = {
    BrewMode.GREEN: 180,
    BrewMode.OOLONG: 195,
    BrewMode.COFFEE: 205,
    BrewMode.BOIL: 212,
}


class KettleState(StrEnum):
    """What the kettle is doing."""

    IDLE = "idle"
    HEATING = "heating"
    HOLDING = "holding"
    OFF_BASE = "off_base"
    UNKNOWN = "unknown"


class HeatState(IntEnum):
    """The first byte of a status block. Only 0 and 1 have been seen."""

    IDLE = 0
    HEATING = 1


@dataclass
class KettleData:
    """Everything known about the kettle.

    Fields from status frames are ``None`` until the first status arrives.
    ``always_hold``, ``maintain_hold`` and ``alert`` are not in any status
    frame we have decoded, so they hold the last value written.
    """

    heat_state: int | None = None
    mode: int | None = None
    target_temp: int | None = None
    current_temp: int | None = None
    hold_active: bool | None = None
    off_base: bool | None = None
    mybrew_temp: int | None = None
    hold_seconds: int | None = None
    always_hold: bool | None = None
    maintain_hold: bool | None = None
    alert: bool | None = None
    hardware_version: str | None = None
    software_version: str | None = None
    raw_status: bytes = field(default=b"", repr=False)

    @property
    def heating(self) -> bool:
        return self.heat_state is not None and self.heat_state != HeatState.IDLE

    @property
    def brew_mode(self) -> BrewMode | None:
        if self.mode is None:
            return None
        try:
            return BrewMode(self.mode)
        except ValueError:
            return None

    @property
    def state(self) -> KettleState:
        if self.heat_state is None:
            return KettleState.UNKNOWN
        if self.off_base:
            return KettleState.OFF_BASE
        if not self.heating:
            return KettleState.IDLE
        # The kettle reports no separate "holding" state; infer it from the temperature.
        if (
            self.hold_active
            and self.current_temp is not None
            and self.target_temp is not None
            and self.current_temp >= self.target_temp - 2
        ):
            return KettleState.HOLDING
        return KettleState.HEATING

    def update(self, **values: object) -> dict[str, tuple[object, object]]:
        """Set fields and return the ones that changed as ``{name: (old, new)}``."""
        names = {f.name for f in fields(self)}
        changes: dict[str, tuple[object, object]] = {}
        for name, new in values.items():
            if name not in names:
                raise AttributeError(name)
            old = getattr(self, name)
            if old != new:
                setattr(self, name, new)
                if name != "raw_status":
                    changes[name] = (old, new)
        return changes


def decode_status_event(data: bytes) -> dict[str, object]:
    """Decode the data of a STATUS_EVENT (``41 40``) frame.

    Layout: ``state | mode | setpoint F | current F | hold | off_base | 00 00``.
    """
    if len(data) < 6:
        raise ValueError(f"Status event too short: {data.hex()}")
    return {
        "heat_state": data[0],
        "mode": data[1],
        "target_temp": data[2],
        "current_temp": data[3],
        "hold_active": bool(data[4]),
        "off_base": bool(data[5]),
    }


def decode_status_reply(data: bytes) -> dict[str, object]:
    """Decode the data of a STATUS (``40 40``) reply.

    Known bytes: 0 state, 1 mode, 2 setpoint F, 3 current F, 4 MyBrew F,
    10 off base, 20-21 hold time in seconds (LE16). The others are unknown.
    The position of the hold-active flag in this frame is not known.
    """
    if len(data) < 22:
        raise ValueError(f"Status reply too short: {data.hex()}")
    return {
        "heat_state": data[0],
        "mode": data[1],
        "target_temp": data[2],
        "current_temp": data[3],
        "mybrew_temp": data[4],
        "off_base": bool(data[10]),
        "hold_seconds": data[20] | data[21] << 8,
        "raw_status": bytes(data),
    }
