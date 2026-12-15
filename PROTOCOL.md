# Cosori CS108-NK BLE protocol

Decoded from HCI captures of the VeSync iOS app. Hardware revision `1.0.00`, software `R0007V0012`.
Items marked *inferred* were not seen directly.

## GATT

| UUID | Use |
|---|---|
| `FFF0` | Service |
| `FFF2` | Write (with response): commands |
| `FFF1` | Notify: replies and events |
| `F000FFC0-0451-4000-B000-000000000000` | TI OAD firmware update. Do not write to it. |

Advertisement: name `Cosori Gooseneck Kettle`, manufacturer data with company ID `0x06D0`. The payload
contains the MAC address. It does not change with the kettle state.

No BLE pairing or bonding is used. Instead the kettle checks a 32-character ASCII key:

- **Bind (`80 D1 <key>`)** stores the key. The kettle accepts it only in pairing mode, which starts when the base
  gets power (unplug it and plug it in again). Outside that window the reply data is `01` (refused). A new bind
  replaces the old key, so binding your own key locks out the VeSync app until it pairs again.
- **Login (`81 D1 <key>`)** must come first on every connection. Reply data `00` = accepted, `01` = rejected.
  Any other command before a successful login makes the kettle drop the connection at once.
- Holding CANCEL for 15 s clears the key; the kettle then rejects every login until the next bind.

The VeSync app generates the key and keeps it in the account; it is the same key after re-pairing.

## Frame

```
A5 | type | seq | len (LE16) | checksum | payload
```

- `type`: `22` command or event, `12` reply. A reply has the `seq` of its command.
- `checksum = 0xFF - (sum of all other bytes & 0xFF)`
- payload: `01 <cmd lo> <cmd hi> 00 <args>`. In a reply, the `00` is the result (0 = OK).
- The app writes in 20-byte chunks. The kettle joins them.

## Firmware versions

Everything here is measured on firmware `R0007V0012` ("V1"). According to
[rygwdn/ha-cosori-kettle](https://github.com/rygwdn/ha-cosori-kettle), older firmware ("V0") starts the payload with
`00` instead of `01`, and its checksum is the sum of the five header bytes. The library picks the version from the
Software Revision characteristic. V0 is untested.

That project also uses `F1 A3` for a delayed start, which this library does not implement yet.

## Commands

| Cmd (wire bytes) | Name | Args |
|---|---|---|
| `40 40` | Status | none; the reply carries the full status |
| `F0 A3` | Start | `<mode> 00 00 00 00` |
| `F4 A3` | Stop | none |
| `F3 A3` | Set MyBrew temperature | `<°F>` |
| `F5 A3` | Baby formula setting (name from rygwdn/ha-cosori-kettle); the app sends `00` after every `F3 A3` | `<0/1>` |
| `F2 A3` | Hold | `<target> <enable> <seconds LE16>`; target `00` = the running brew, `01` = the Always Hold setting and default hold time |
| `F6 A3` | Maintain Hold Temp | `<0/1>` |
| `12 A0` | Alert beep | `<0/1>` |
| `80 D1` | Bind key | ASCII key; pairing mode only |
| `81 D1` | Login | ASCII key; required first |

Modes: `1` green 180 °F, `2` oolong 195 °F (*inferred*), `3` coffee 205 °F, `4` boil 212 °F, `5` MyBrew.

## Status event (`41 40`, from the kettle)

```
state | mode | setpoint °F | current °F | hold | off_base | 00 00
```

`state`: `00` idle, `01` heating. Only these two values were seen; a holding kettle reported `01`.
When the kettle is lifted, `off_base` becomes `01` and `state` becomes `00`. The brew does not continue when the
kettle is put back.

## Status reply (`40 40`)

25 data bytes. Known: `[0]` state, `[1]` mode, `[2]` setpoint, `[3]` current, `[4]` MyBrew temperature,
`[10]` off base, `[20..21]` default hold time in seconds (LE16). Unknown: where Always Hold, Maintain Hold and
Alert are reported, and the hold flag. `[24]` is `01` in every capture (maybe Alert, *inferred*).
