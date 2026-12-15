# python-cosori-kettle

Local Bluetooth control for the **Cosori CS108-NK** smart gooseneck kettle, with no cloud and no VeSync app.
It is the library behind the [Cosori Kettle Local Home Assistant integration](https://github.com/andrewmitchell-automations/hass-cosori-kettle-local).

> Not affiliated with Cosori, Arovast or VeSync. The protocol was decoded from Bluetooth captures of the official app.
> Use it at your own risk.

## Install

```bash
uv add python-cosori-kettle
```

## Pairing

The kettle needs a 32-character key on every connection. You give it your own key once, in pairing mode:

1. Unplug the kettle's base, wait 10 seconds and plug it in again. The pairing window opens when the base gets power.
2. Run `uvx --from python-cosori-kettle cosori-kettle pair` (or call `CosoriKettle(device, generate_key()).pair()`)
   and keep the key it prints.

This replaces the VeSync app's key: the app cannot connect until you pair it again in the app, and then this key stops
working. The kettle has one key at a time.

## Use

```python
import asyncio
from bleak import BleakScanner
from cosori_kettle import BrewMode, CosoriKettle, MANUFACTURER_ID


async def main():
    device = await BleakScanner.find_device_by_filter(lambda d, adv: MANUFACTURER_ID in adv.manufacturer_data)
    kettle = CosoriKettle(device, key="<your 32-character key>")
    async with kettle.connection():
        await kettle.update()
        print(kettle.data.current_temp, kettle.data.state)
        await kettle.start(BrewMode.GREEN)  # 180 °F
        await kettle.start_mybrew(165)  # any 104-212 °F
        await kettle.set_hold(True, minutes=30)  # hold the brew that is running


asyncio.run(main())
```

The kettle accepts one Bluetooth connection at a time. Close the VeSync app before you connect.

## Command line

```bash
export COSORI_KETTLE_KEY=<your key>
export COSORI_KETTLE_ADDRESS=<the address that "pair" printed>  # sends the key only to this kettle
uvx --from python-cosori-kettle cosori-kettle status
uvx --from python-cosori-kettle cosori-kettle start mybrew --temp 172
uvx --from python-cosori-kettle cosori-kettle watch 120
```

## API

| Method | Does |
|---|---|
| `update()` | Request a full status |
| `start(mode)` | Start a preset: `GREEN` 180 °F, `OOLONG` 195 °F, `COFFEE` 205 °F, `BOIL` 212 °F |
| `set_mybrew_temp(f)` / `start_mybrew(f)` | Set, or set and start, a custom temperature |
| `stop()` | Stop heating |
| `set_hold(on, minutes)` | Hold Temp for the brew that is running |
| `set_always_hold(on, minutes)` | The "Always Hold Temp" setting and the default hold time |
| `set_maintain_hold(on)` | Keep holding when the kettle is back on the base within 60 s |
| `set_alert(on)` | Beep when the target temperature is reached |

`kettle.data` holds `state`, `current_temp`, `target_temp`, `mode`, `hold_active`, `off_base`, `mybrew_temp`
and `hold_seconds`. `register_callback()` is called on every change. The kettle pushes a status frame about
once a second while its state changes.

See [PROTOCOL.md](PROTOCOL.md) for the protocol.

## Development

```bash
uv venv && uv pip install -e '.[test]' && .venv/bin/pytest
```

## Thanks

The kettle protocol was first reverse engineered by [@barrymichels](https://github.com/barrymichels)
([CosoriKettleBLE](https://github.com/barrymichels/CosoriKettleBLE)) and extended in
[ha-cosori-kettle](https://github.com/rygwdn/ha-cosori-kettle) by Ryan Wooden ([@rygwdn](https://github.com/rygwdn))
(protocol versions, baby formula). This library was
decoded again from fresh captures, but their work confirmed it and filled gaps.

The structure of this library is modelled on [python-ember-mug](https://github.com/sopelj/python-ember-mug) by
Jesse Sopel ([@sopelj](https://github.com/sopelj)). Thank you for a clean example of a Bluetooth device library
built for Home Assistant.

## Releasing

The version comes from the git tag. To release:

1. Add the changes to `CHANGELOG.md` and commit.
2. `git tag v0.2.0 && git push origin v0.2.0`

The Release workflow runs the tests, builds, publishes to PyPI with trusted publishing, and creates a GitHub release.
