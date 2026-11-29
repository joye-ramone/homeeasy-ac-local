# Known devices

Units known to work with this project (Home Easy app, local protocol on TCP 12416).

| Brand | Model | Status | Wi-Fi module | Hotspot | Hotspot password | Source |
|---|---|---|---|---|---|---|
| Cooper&Hunter | **Nordic R32** (wall split) | ✅ Tested: Wi-Fi setup, discovery, status, power, mode, fan, display. 3 units. Wi-Fi reset: hold **Wi-Fi** on the remote | MAC prefix `08:BC:20` (Hangzhou Royal Cloud Technology) | `SMART_xxxx` | `88888888` | This project |
| Cooper&Hunter | Nordic Premium CH-S09FTXN-PW | ✅ Reported working (control protocol) | not stated | not stated | not stated | [homeeasylib](https://github.com/ki0ki0/homeeasylib) |

✅ tested or reported working · ⚠️ partly working · ❌ does not work

## Not compatible

| Brand / type | Why | Use instead |
|---|---|---|
| Gree and Gree-module units (Gree+, EWPE Smart apps; answer on UDP 7000) | Different protocol | [gree-remote](https://github.com/tomikaa87/gree-remote), Home Assistant's Gree integration |

## How to tell if your unit is compatible

- The official app is **Home Easy** (Android `net.conditioner.web`).
- After a Wi-Fi reset (hold the **Wi-Fi** button on the remote until the unit beeps; on some other
  models **Mode + Wi-Fi** with the unit off) a hotspot called `SMART_xxxx` appears.
- On its hotspot the module is at `10.10.100.254` and has TCP 80 and TCP 12416 open.
- On your network it answers `python ac_control.py discover`.

## Add your unit

Open an issue or a pull request with:

- brand and exact model number (on the indoor unit's label)
- what works: `provision_ac.py`, `discover`, `status`, which `set` settings
- the hotspot name pattern and password, if different from `SMART_xxxx` / `88888888`
- the first three bytes of the Wi-Fi module MAC (for example `08:BC:20`). Leave out the rest.
- the output of `python ac_control.py discover` (the type code, e.g. `010202`) and
  `python ac_control.py status <ip> --raw`

Do not post your full MAC addresses, IP addresses or Wi-Fi names.
