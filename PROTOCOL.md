# Home Easy AC protocol (Cooper&Hunter Nordic and similar)

Local, cloud-free control of AC units sold with the **Home Easy** app
(Android `net.conditioner.web`). Everything here comes from:

- the Home Easy app v1.3.7: its original source code, recovered from the APK's source map
  (`src/services/utils.js`, `store/action.js`, `store/mutations.js`, `page/*.vue`)
- [homeeasylib](https://github.com/ki0ki0/homeeasylib) and
  [homeeasy_ha_local](https://github.com/ki0ki0/homeeasy_ha_local) by ki0ki0
- tests against a real unit (Wi-Fi module MAC prefix `08:BC:20`, Hangzhou Royal Cloud Technology)

These units are **not** Gree-protocol units: gree-remote / UDP 7000 does not work on them.

Scripts in this folder:

| File | What it does |
|---|---|
| `provision_ac.py` | Finds `SMART_*` hotspots, connects to each, sends your Wi-Fi settings, then finds the units on your network |
| `ac_control.py` | `discover`, `status`, `set`: local control over your network |

### Setting up units (`provision_ac.py`, Windows)

1. Reset each unit's Wi-Fi: **hold the Wi-Fi button** on the remote until the unit beeps.
2. Run `python provision_ac.py`. It:
   - asks which Wi-Fi adapter to use for the AC hotspots (that adapter drops its current network
     while it works; pick a spare one, e.g. a USB dongle),
   - lists the `SMART_*` hotspots it can see, sorted by signal; you pick numbers or `all`,
   - for the first unit, shows the networks the AC can see; you pick your 2.4 GHz home network and
     type its password once (hidden, never stored),
   - for each unit: connects with a temporary Windows Wi-Fi profile (hotspot password `88888888`,
     manual connect), sends the settings, disconnects and deletes the profile,
   - offers to delete leftover `SMART_*` profiles (Windows auto-reconnects to those),
   - looks for the units on your home network for up to 2 minutes and prints their IPs.
3. Give each unit a fixed IP address in your router.

Listing nearby networks needs **Windows Location services** (Settings > Privacy & security >
Location, including "Let desktop apps access your location"). Without it the script asks you to type
the hotspot names, and everything else still works.

Options: `--interface "Wi-Fi 2"`, `--ssid SMART_xxxx` (repeatable, skips the scan),
`--hotspot-password`, `--home-ssid`, `--no-find`, `--manual` (PC already on the hotspot; the old flow).

---

## 1. Wi-Fi module basics

| Item | Value |
|---|---|
| Hotspot name | `SMART_xxxx`: last 4 hex digits of the module ID (e.g. `SMART_b2c3` for ID `08bc20a1b2c3`; the hotspot itself uses the next MAC, `...b2:c4`) |
| Hotspot password | **`88888888`** on the units here (manuals often say `12345678`) |
| Module address on its hotspot | `10.10.100.254`; clients get `10.10.100.x` |
| Wi-Fi band | 2.4 GHz only |
| Open ports | TCP 80 (setup API), TCP 12416 (control), UDP 12414 (discovery) |
| Reset Wi-Fi | **Hold the Wi-Fi button** on the remote until the unit beeps (verified on Nordic R32). Other Gree-style remotes may need **Mode + Wi-Fi** held together with the unit off |

## 2. Wi-Fi setup (hotspot mode, TCP 80)

Plain HTTP on the module, only reachable while you are connected to its hotspot.
`GET /` returns an empty reply; only these two paths are used.

### List visible networks

```
GET /getwifilist HTTP/1.1
Host: 10.10.100.254
```
Reply: `{"req": 0,"list": [{"ssid": "MyHome-2.4"},{"ssid": "..."}]}`

### Send Wi-Fi settings

```
POST /setwifi HTTP/1.1
Host: 10.10.100.254
Content-Type: application/x-www-form-urlencoded
Content-Length: <n>

urllenth=14&91.196.132.126&port=1883&mode=0&ssid=<SSID>&psw=<PASSWORD>
```

| Part | Meaning |
|---|---|
| `urllenth=<len>&<cloud>` | Length of the cloud host, then the host itself (no key). The app always sends `91.196.132.126` |
| `port` | Cloud MQTT port, app sends `1883` |
| `mode` | `0` = Local, `1` = Auto (cloud). The app's "Local" mode sends 0 |
| `ssid`, `psw` | Your network. **Sent raw, not URL-encoded**: avoid `&` and `=` in them |

Reply on success: `{"reg":0,"id":"08bc20a1b2c3"}` (`id` = module MAC). Any other `reg` = failure.
The module then leaves hotspot mode and joins your network within about a minute.

`provision_ac.py` does exactly this, asks for the password without echoing it, and confirms before sending.

## 3. Discovery (UDP 12414)

Request (broadcast to port 12414; the app sends from local port 2415, any port works):

```
AA AA 06 02 FF FF FF 00 59
```

Reply (15 bytes: length byte `[2]` = 0x0C, command `[3]` = 0x03, last byte = checksum of the others):

```
AA AA 0C 03 01 02 02 08 BC 20 A1 B2 C3 00 62
            |  |  |  '------ MAC ------'  '- checksum
            |  |  type
            |  vendor
            industry
```

The app stores `industry vendor type` as the device type string (`010202` here); the cloud uses it in topic names.

## 4. Status and control (TCP 12416)

Plain binary, no encryption, no pairing. Connect, send a query, read 21-byte frames.
The module also pushes a frame when something changes (for example from the IR remote).

### Frame layout (21 bytes)

| Byte | Meaning |
|---|---|
| 0-1 | `AA AA` header |
| 2 | Length = frame length - 3: `0x12` (18) for status/control frames |
| 3 | Command: `0xA0` query, `0x01` control, `0x00` in status replies |
| 4-5 | `0A 0A` |
| 6 | `00` (unused) |
| 7-16 | Data bytes, see below. The app calls `frame[4+N]` "data N", so byte 7 = data3 |
| 17-19 | `00` (unused) |
| 20 | Checksum: `sum(frame[0..19]) & 0xFF` |

Query (fixed): `AA AA 12 A0 0A 0A 00 00 00 00 00 00 00 00 00 00 00 00 00 00 1A`

Control: take the latest status frame, change the fields, set byte 3 to `0x01`, recompute the
checksum, send. The unit answers with a new status frame. The app always builds commands from the
last status frame (`lastCmd`), never from zeros.

### Data bits (bit 0 = most significant bit)

| Byte (data) | Bits | `ac_control.py` | App name | Values |
|---|---|---|---|---|
| 7 (d3) | 0 | `turbo` | cpmode | 0/1 |
| 7 (d3) | 1-3 | `fan` | windLevel | 0 auto, 1-5 speeds, 6 stepless |
| 7 (d3) | 4 | `power` | boot | 0 off, 1 on |
| 7 (d3) | 5-7 | `mode` | runMode | 0 auto, 1 cool, 2 dry, 3 fan ("wind"), 4 heat |
| 8 (d4) | 0 | - | - | unused |
| 8 (d4) | 1 | `quiet` | mute | 0/1 |
| 8 (d4) | 2 | `tempunit` | temtyp | 0 °C, 1 °F |
| 8 (d4) | 3-7 | `temp` | wdNumber | °C: code = temp - 16 (16-31 °C). °F: lookup table (61-88 °F), see `F2CODE` in `ac_control.py` |
| 9 (d5) | 0-3 | `hswing` | windLR | 0 stop, 1 swing, 2-6 fixed left to right, 12 left+right, 13 wide swing |
| 9 (d5) | 4-7 | `vswing` | windTB | 0 stop, 1 swing, 2-6 fixed top to bottom |
| 10 (d6) | 0 | `display` | lighting | indoor display / "Light" |
| 10 (d6) | 1 | `health` | healthy | "Health" (ioniser) |
| 10 (d6) | 2 | `timing` | timingMode | unknown; the app has a command for it but no screen |
| 10 (d6) | 3 | `auxheat` / `drying` | dryingmode | "Auxiliary heater" in heat mode, "Dry" (coil drying) in cool/dry mode: same bit |
| 10 (d6) | 4-5 | `wdmode` | wdNumberMode | unknown 2-bit field; command exists, no screen |
| 10 (d6) | 6 | `sleep` | sleep | "Sleeping" |
| 10 (d6) | 7 | `eco` | eco | "Energy save" |
| 11 (d7) | 0 | `offtimer` | shutEnabled | off timer active |
| 11 (d7) | 1-3 | `offtimer` | - | off time, minutes since midnight, top 3 bits |
| 11 (d7) | 4 | `ontimer` | bootEnabled | on timer active |
| 11 (d7) | 5-7 | `ontimer` | - | on time, top 3 bits |
| 12 (d8) | 0-7 | `ontimer` | - | on time, low 8 bits |
| 13 (d9) | 0-7 | `offtimer` | - | off time, low 8 bits |
| 14 (d10) | 0-7 | `stepless` | wujiNum | stepless fan value; app slider 0-100 (0 shown "L", 100 "H", default 60) |
| 15 (d11) | 0-7 | (status) | - | indoor temperature, whole °C |
| 16 (d12) | 0-7 | (status) | - | indoor temperature, tenths (app shows `d11 + "." + d12`; in °F mode `d11 * 1.8 + 32`) |

Timers are clock times (hour 0-23, minute 0-59, 11-bit minutes since midnight).
The app's "Save" sends a timer as disabled when its time is `00:00`.
homeeasylib reads the on-timer low byte from byte 13; the app uses byte 12 (used here).

Recorded example (unit off, heat, 28 °C, display on, room 23.5 °C):
```
AA AA 12 00 0A 0A 00 04 0C 00 80 00 00 00 00 17 05 00 00 00 26
```

## 5. Official app rules

The unit accepted plain field changes in testing. The app adds the rules below.
`ac_control.py` applies them only with `--app-rules`; each one is marked `APP RULE` in the code.

### Checks (app refuses the change)

| Rule | Source |
|---|---|
| Most settings need the unit on: mode, temp, tempunit, fan, stepless, turbo, quiet, swing, health, sleep, eco, auxheat. Display, drying and timers work while off | `checkDevCmd()` |
| No temperature in auto mode | `ConditionerPattern.vue` (no picker) |
| No fan / turbo / quiet / stepless changes in dry mode | `checkWindChangeCmd` |
| No fan / turbo / quiet / stepless changes in cool mode while eco is on | `checkWindChangeCmd` |
| No turbo in auto mode | `ConditionerWind.vue actionCmd5` |
| Sleep only in cool, dry, heat | `sleepEnabledChange` |
| Eco only in cool | `jienengEnabledChange` |
| Auxiliary heater only in heat | `fureEnabledChange` |
| Drying only while the unit is off, in cool or dry | `ganzaoEnabledChange` |
| Stepless 0-100 | wind slider `max: 100` |

### Side effects (app changes other fields too)

| Change | Also does | Source |
|---|---|---|
| Power on | aux heat/drying bit off; both timers disabled | `cmd01` |
| Power off | sleep off; both timers disabled | `cmd01` |
| Mode change | temperature = last one used in that mode, else auto 25 °C/77 °F, heat 28 °C/82 °F, others 27 °C/81 °F; sleep off; eco off | `cmd05` |
| Mode change into heat | aux heat on | `cmd05` |
| Mode dry | fan 1, turbo off, quiet off | `cmd05` |
| Fan level | turbo off, quiet off | `cmd03` |
| Turbo | quiet off, fan auto | `cmd02` |
| Quiet | turbo off, fan auto | `cmd06` |
| Stepless | only shown at fan level 6 | `ConditionerWind.vue` |
| Sleep on | eco off | `cmd16` |
| Eco on | sleep off, fan auto | `cmd17` |

Other app behaviour: mode buttons ignore a click on the current mode; the app remembers per mode the
last temperature, fan, stepless and swing values and restores them on a mode change (`cmd05`
arguments, stored in the app's local storage).

## 6. Cloud (for reference: block it)

- The app talks to the cloud over **MQTT** (host from the setup step, port 1883).
- Topics: `dev/cmd/<type>/<mac>` (to the unit) and `dev/status/<type>/<mac>` (from the unit).
- Payload: the same 21-byte frames, AES-encrypted with a key **derived only from the unit's MAC**.
  The app also ships fixed broker credentials. Anyone who knows or guesses a MAC can read and
  control that unit, as the homeeasy_ha_local author also reports.
- The integration's author found the module connects to `91.196.132.126` whatever host it is given.
  **Block `91.196.132.126` on your router.** Local control keeps working without it.
- The app's source also has an unused command `AC AC <len> B4 <endpoint bytes> 00 <checksum>`
  that appears to set the cloud endpoint. It is untested and not used by the app.

## 7. Unknowns / not verified

- `timing` and `wdmode` bits: purpose unknown, not exposed in the app.
- Whether `mode=0` in `/setwifi` stops the module contacting the cloud (assume it does not; block it).
- Behaviour of the newer Home Easy 3.x app and newer modules: not examined. If a unit does not
  answer on TCP 12416 / UDP 12414, it probably has a newer module.
- Tested on the real unit: status, discovery, `/getwifilist`, `/setwifi`, display, power, mode,
  fan level (plain mode). Timers, swing, stepless, eco/sleep/aux heat and Fahrenheit are covered
  only by offline tests so far.
