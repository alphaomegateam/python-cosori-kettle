"""Small command line tool for testing: ``cosori-kettle status|start|stop|watch``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

from bleak import BleakScanner

from .data import BrewMode
from .kettle import CosoriKettle, generate_key
from .protocol import MANUFACTURER_ID


async def _find(address: str | None, timeout: float, key: str) -> CosoriKettle:
    if address:
        device = await BleakScanner.find_device_by_address(address, timeout=timeout)
    else:
        device = await BleakScanner.find_device_by_filter(
            lambda d, adv: MANUFACTURER_ID in adv.manufacturer_data or (d.name or "").startswith("Cosori"),
            timeout=timeout,
        )
    if device is None:
        raise SystemExit("Kettle not found. Is the VeSync app closed?")
    print(f"Found {device.name} ({device.address})")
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
    parser.add_argument("--address", help="BLE address (a UUID on macOS)")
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
