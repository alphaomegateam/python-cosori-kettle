"""Local Bluetooth control for the Cosori CS108-NK smart gooseneck kettle."""

from .data import BrewMode, KettleData, KettleState
from .kettle import CommandError, CosoriKettle, InvalidKeyError, PairingError, generate_key
from .protocol import MANUFACTURER_ID, SERVICE_UUID

try:
    from ._version import __version__
except ImportError:  # running from a source tree that was never built
    __version__ = "0.0.0"

__all__ = [
    "MANUFACTURER_ID",
    "SERVICE_UUID",
    "BrewMode",
    "CommandError",
    "CosoriKettle",
    "InvalidKeyError",
    "KettleData",
    "KettleState",
    "PairingError",
    "generate_key",
]
