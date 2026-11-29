# homeeasy-ac-local

Control **Cooper&Hunter Nordic** (and other **Home Easy** app) air conditioners over your own
network: no app, no account, no cloud.

Two small Python scripts, standard library only:

- **`provision_ac.py`** puts units onto your home Wi-Fi: it finds their `SMART_*` hotspots,
  connects to each one, sends your Wi-Fi settings and finds the units on your network afterwards.
- **`ac_control.py`** reads and changes everything the official app can: power, mode, temperature,
  fan (including stepless and turbo/quiet), swing, display, health, sleep, eco, auxiliary heater,
  drying and on/off timers.

The full protocol is documented in **[PROTOCOL.md](PROTOCOL.md)**, known units in
**[DEVICES.md](DEVICES.md)**.

## Why this exists

These units come with a Wi-Fi module that only works with the **Home Easy** app
(Android `net.conditioner.web`). When the app stopped working, the units became impossible to
control over Wi-Fi.

They look like Gree units (they are Gree-style hardware and use a similar remote), so the obvious
first try is [gree-remote](https://github.com/tomikaa87/gree-remote). **It does not work**: the
module is not a Gree module and does not answer the Gree protocol on UDP 7000. Instead it speaks a
small binary protocol on TCP 12416, documented by
[homeeasylib](https://github.com/ki0ki0/homeeasylib).

What was missing was a way to get a unit onto Wi-Fi without the app. That step was recovered from
the Home Easy app itself (v1.3.7, whose original source is included in the APK as a source map):
it is a single HTTP request to the module while you are connected to its hotspot. Together with
the control protocol, that makes the units fully usable without the app or the cloud.

## Compatibility

| Brand | Model | Status |
|---|---|---|
| Cooper&Hunter | **Nordic R32** | ✅ Tested (3 units) |
| Cooper&Hunter | Nordic Premium CH-S09FTXN-PW | ✅ Reported by [homeeasylib](https://github.com/ki0ki0/homeeasylib) |

Full list, module details and how to add your unit: **[DEVICES.md](DEVICES.md)**.
Likely to work with other units sold for the Home Easy app.

Quick check: a compatible unit answers on **TCP 12416** and **UDP 12414**. If your unit answers on
UDP 7000 instead, it is a Gree unit: use gree-remote or Home Assistant's Gree integration.

## Requirements

- Python 3.8 or newer. No packages to install.
- For `provision_ac.py`'s automatic mode: Windows, and a Wi-Fi adapter that supports **2.4 GHz**
  (the units' hotspots are 2.4 GHz only). A spare USB Wi-Fi dongle is ideal, because the adapter
  you use drops its current network while it works.
  On other systems, connect to the hotspot yourself and use `--manual`.

## 1. Put the units on your Wi-Fi

1. **Reset each unit's Wi-Fi:** point the remote at the unit and **hold the Wi-Fi button** until
   the unit beeps (this is how it works on the Nordic R32). Within a minute or two a hotspot called
   `SMART_xxxx` appears. If holding Wi-Fi alone does nothing on your model, try holding **Mode** and
   **Wi-Fi** together with the unit off (the usual combination on other Gree-style remotes).
2. Run:
   ```
   python provision_ac.py
   ```
   - Pick the Wi-Fi adapter to use (for example your USB dongle).
   - Pick the hotspots: numbers, or `all`.
   - Pick your **2.4 GHz** home network from the list the first unit sees, and type its password.
     It is typed hidden and never stored.
   - The script connects to each hotspot (default password `88888888`, change it with
     `--hotspot-password`), sends the settings, disconnects and removes its temporary Wi-Fi profile.
   - At the end it lists the units it finds on your network:
     ```
     192.168.1.44  id 08bc20a1b2c3  (new)
     ```
3. In your router, give each unit a **fixed IP address** (match it by MAC; the id is the MAC).

**Windows "location permission" message:** since Windows 11 24H2, listing nearby Wi-Fi networks
needs Location services (Settings > Privacy & security > Location, including "Let desktop apps
access your location"). Without it the script asks you to type the `SMART_xxxx` names instead.

Your Wi-Fi name and password are sent to the unit as plain text (that is how the module works).
Avoid `&` and `=` in them: the module cannot handle those.

Options: `--interface "Wi-Fi 2"`, `--ssid SMART_xxxx` (repeatable), `--home-ssid NAME`,
`--hotspot-password PW`, `--no-find`, `--manual` (you are already connected to the hotspot).

## 2. Name the units

`profile.json` (next to the scripts) gives each unit a name. `provision_ac.py` adds new units to it
automatically as `ac-<last 4 of id>`; for units set up earlier, run `discover --save`.

```
python ac_control.py discover -b 192.168.1.255 --save      # add units, remember the broadcast address
python ac_control.py name ac-b2c3 bedroom --label="Bedroom"
python ac_control.py list                                   # all units with their current state
python ac_control.py forget bedroom
```

```json
{
  "broadcast": "192.168.1.255",
  "devices": {
    "bedroom": {"id": "08bc20a1b2c3", "ip": "192.168.1.44", "label": "Bedroom"}
  }
}
```

Anywhere a unit is expected you can use its **name**, its **IP**, its **id**, or **`all`**.
If a named unit no longer answers at its saved IP, it is found again by id and the profile is
updated. `profile.json` holds your units' ids and IPs and is in `.gitignore`;
[profile.example.json](profile.example.json) shows the format. Use `--profile=PATH` or the
`AC_PROFILE` environment variable to keep it elsewhere.

## 3. Control the units

```
python ac_control.py set all power=off                      # every unit in the profile
python ac_control.py set bedroom power=on mode=heat temp=22
python ac_control.py status all
python ac_control.py discover                     # find units (add -b 192.168.1.255 if needed)
python ac_control.py status 192.168.1.44          # current state, add --raw for the bytes
python ac_control.py set 192.168.1.44 power=on mode=cool temp=24 fan=auto
python ac_control.py set 192.168.1.44 offtimer=23:30
python ac_control.py set 192.168.1.44 power=off
```

| Setting | Values |
|---|---|
| `power` | `on`, `off` |
| `mode` | `auto`, `cool`, `dry`, `fan`, `heat` |
| `temp` | 16-31 (°C), or 61-88 after `tempunit=f` |
| `tempunit` | `c`, `f` |
| `fan` | `auto`, 1-6 (6 = stepless) |
| `stepless` | 0-100 (exact fan value) |
| `turbo`, `quiet` | `on`, `off` |
| `vswing` | 0 stop, 1 swing, 2-6 fixed top to bottom |
| `hswing` | 0 stop, 1 swing, 2-6 fixed left to right, 12 left+right, 13 wide |
| `display`, `health`, `sleep`, `eco` | `on`, `off` |
| `auxheat` (heat mode), `drying` (cool/dry) | `on`, `off` |
| `ontimer`, `offtimer` | `HH:MM` or `off` |

By default `set` changes exactly what you name. Add **`--app-rules`** to behave like the official
app: it refuses what the app refuses (for example temperature in auto mode, or most settings while
the unit is off) and applies the app's side effects (for example turbo switching quiet off, or a
mode change setting that mode's default temperature). Every such rule is marked `APP RULE` in
`ac_control.py` and listed in [PROTOCOL.md](PROTOCOL.md#5-official-app-rules).

## Security: block the cloud

The units also talk to the manufacturer's cloud. The cloud protects each unit only with a key
derived from its MAC address, so anyone who knows or guesses a MAC can read and control that unit
(the [homeeasy_ha_local](https://github.com/ki0ki0/homeeasy_ha_local) author reports the same).
Local control does not need the cloud at all:

**Block `91.196.132.126` in your router's firewall.**

## Home Assistant

[homeeasy_ha_local](https://github.com/ki0ki0/homeeasy_ha_local) (install through HACS, "Home Easy
HVAC Local") uses the same local protocol. Use `provision_ac.py` to get the units onto Wi-Fi, then
add each unit by IP in Home Assistant.

## Tests

```
python -m unittest discover tests
```

The tests run offline against frames recorded from a real unit.

## Credits

- [ki0ki0/homeeasylib](https://github.com/ki0ki0/homeeasylib) and
  [ki0ki0/homeeasy_ha_local](https://github.com/ki0ki0/homeeasy_ha_local): the control protocol
  and the cloud findings.
- [tomikaa87/gree-remote](https://github.com/tomikaa87/gree-remote): the Gree protocol, which
  ruled Gree out.
- The Home Easy app v1.3.7: the Wi-Fi setup request, the app's rules, timers, stepless fan and
  Fahrenheit table.

Not affiliated with Cooper&Hunter, Gree or the makers of the Home Easy app.
Use at your own risk.

## License

[MIT](LICENSE)
