"""Small command line tool for testing: ``cosori-kettle status|start|stop|watch``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

from bleak import BleakScanner
from bleak.backends.scanner import AdvertisementData

from .data import BrewMode
from .kettle import CosoriKettle, generate_key
from .protocol import MANUFACTURER_ID


def _is_kettle(adv: AdvertisementData) -> bool:
    data = adv.manufacturer_data.get(MANUFACTURER_ID)
    return data is not None and data[:2] == b"\x01\xfe"


async def _find(address: str | None, timeout: float, key: str) -> CosoriKettle:
    """Find the kettle. The key is only sent to a pinned address or to the one kettle in range."""
    if address:
        device = await BleakScanner.find_device_by_address(address, timeout=timeout)
        if device is None:
            raise SystemExit(f"No device at {address}. Is the VeSync app closed?")
    else:
        found = await BleakScanner.discover(timeout=min(timeout, 10), return_adv=True)
        kettles = [device for device, adv in found.values() if _is_kettle(adv)]
        if not kettles:
            raise SystemExit("Kettle not found. Is the VeSync app closed?")
        if len(kettles) > 1:
            listing = "\n".join(f"  {d.address} {d.name or ''}" for d in kettles)
            raise SystemExit(f"More than one kettle found; choose one with --address:\n{listing}")
        device = kettles[0]
        print(f"Found {device.name} ({device.address}). Use --address {device.address} to pin it.")
    return CosoriKettle(device, key)


async def _main(args: argparse.Namespace) -> None:
    key = args.key or os.environ.get("COSORI_KETTLE_KEY")
    if args.command == "pair":
        key = key or generate_key()
        kettle = await _find(args.address, args.timeout, key)
        await kettle.pair()
        await kettle.disconnect()
        print(f"Paired. Key: {key}")
        return
    if not key:
        raise SystemExit("Give the login key with --key or COSORI_KETTLE_KEY")
    kettle = await _find(args.address, args.timeout, key)
    async with kettle.connection():
        if args.command == "start":
            mode = BrewMode[args.mode.upper()]
            if mode is BrewMode.MYBREW:
                await kettle.start_mybrew(args.temp)
            else:
                await kettle.start(mode)
        elif args.command == "stop":
            await kettle.stop()
        elif args.command == "hold":
            await kettle.set_hold(args.minutes > 0, max(args.minutes, 1))
        await kettle.update()
        print(kettle.data)
        if args.command == "watch":
            kettle.register_callback(
                lambda d: print(d.state, d.current_temp, "->", d.target_temp, "hold" if d.hold_active else "")
            )
            await asyncio.sleep(args.seconds)


def run() -> None:
    parser = argparse.ArgumentParser(prog="cosori-kettle")
    parser.add_argument(
        "--address",
        default=os.environ.get("COSORI_KETTLE_ADDRESS"),
        help="BLE address (a UUID on macOS), or set COSORI_KETTLE_ADDRESS",
    )
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--key", help="32-character login key (or set COSORI_KETTLE_KEY)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pair", help="bind a key (a new one unless --key is given); unplug and replug the base first")
    sub.add_parser("status")
    start = sub.add_parser("start")
    start.add_argument("mode", choices=[m.name.lower() for m in BrewMode if m is not BrewMode.NONE])
    start.add_argument("--temp", type=int, help="MyBrew temperature in F")
    sub.add_parser("stop")
    hold = sub.add_parser("hold")
    hold.add_argument("minutes", type=int, help="0 turns hold off")
    watch = sub.add_parser("watch")
    watch.add_argument("seconds", type=float, nargs="?", default=60)
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    asyncio.run(_main(args))
