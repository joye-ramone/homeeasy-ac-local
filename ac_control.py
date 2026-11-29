"""Local control for Home Easy / Cooper&Hunter AC units (no app, no cloud).

Protocol details: see PROTOCOL.md next to this file.
Discovery on UDP 12414, status/control as 21-byte frames on TCP 12416.

  python ac_control.py discover [-b 192.168.1.255]
  python ac_control.py status <ip> [--raw]
  python ac_control.py set <ip> [--app-rules] key=value ...

By default `set` changes exactly the fields you name and nothing else.
With --app-rules it also applies the official app's checks and side effects
(every such rule is marked "APP RULE" in the code below).

Settings (applied in this order: power, tempunit, mode, then as given):
  power      on|off
  mode       auto|cool|dry|fan|heat
  temp       16-31 (C) or 61-88 (F, after tempunit=f)
  tempunit   c|f
  fan        auto|1-6                 (fan 6 = stepless; see stepless)
  stepless   0-100 (app slider: 0 shown as L, 100 as H); 0-255 accepted without --app-rules
  turbo      on|off
  quiet      on|off
  vswing     0 stop, 1 swing, 2 top, 3 top-centre, 4 centre, 5 bottom-centre, 6 bottom
  hswing     0 stop, 1 swing, 2 left, 3 left-centre, 4 centre, 5 right-centre, 6 right,
             12 left+right, 13 wide swing
  display    on|off                   (indoor unit display / "light")
  health     on|off                   (ioniser / "healthy")
  sleep      on|off
  eco        on|off                   (energy saving)
  auxheat    on|off                   (auxiliary electric heater; same bit as drying)
  drying     on|off                   (coil drying in cool/dry; same bit as auxheat)
  ontimer    HH:MM|off                (switch on at this time)
  offtimer   HH:MM|off                (switch off at this time)
  timing     on|off                   advanced: raw "timingMode" bit, not used by the app UI
  wdmode     0-3                      advanced: raw "wdNumberMode" bits, not used by the app UI
Standard library only.
"""
import socket
import sys
import time

MODES = ['auto', 'cool', 'dry', 'fan', 'heat']
STATUS_REQ = bytes([0xAA, 0xAA, 0x12, 0xA0, 0x0A, 0x0A] + [0] * 14 + [0x1A])
DISCOVER = b'\xAA\xAA\x06\x02\xFF\xFF\xFF\x00\x59'

# Fahrenheit <-> 5-bit temperature code, copied from the app (utils.js array_ / array_2).
F2CODE = {61: '00000', 62: '00001', 63: '10001', 64: '00010', 65: '10010', 66: '00011', 67: '10011',
          68: '00100', 69: '00101', 70: '10101', 71: '00110', 72: '10110', 73: '00111', 74: '10111',
          75: '01000', 76: '11000', 77: '01001', 78: '01010', 79: '11010', 80: '01011', 81: '11011',
          82: '01100', 83: '11100', 84: '01101', 85: '11101', 86: '01110', 87: '01111', 88: '11111'}
CODE2F = {'00000': 61, '10000': 61, '00001': 62, '10001': 63, '00010': 64, '10010': 65, '00011': 66,
          '10011': 67, '00100': 68, '10100': 68, '00101': 69, '10101': 70, '00110': 71, '10110': 72,
          '00111': 73, '10111': 74, '01000': 75, '11000': 76, '01001': 77, '11001': 77, '01010': 78,
          '11010': 79, '01011': 80, '11011': 81, '01100': 82, '11100': 83, '01101': 84, '11101': 85,
          '01110': 86, '11110': 86, '01111': 87, '11111': 88}

# name: (frame byte, first bit counted from the MSB, bit count).
# The app calls frame[4 + N] "data N"; its name for each field is in brackets.
FIELDS = {
    'turbo': (7, 0, 1),          # data3 [cpmode]
    'fan': (7, 1, 3),            # data3 [windLevel] 0 auto, 1-6
    'power': (7, 4, 1),          # data3 [boot]
    'mode': (7, 5, 3),           # data3 [runMode] 0 auto 1 cool 2 dry 3 fan 4 heat
    'quiet': (8, 1, 1),          # data4 [mute]
    'fahrenheit': (8, 2, 1),     # data4 [temtyp]
    'temp': (8, 3, 5),           # data4 [wdNumber code]
    'hswing': (9, 0, 4),         # data5 [windLR]
    'vswing': (9, 4, 4),         # data5 [windTB]
    'display': (10, 0, 1),       # data6 [lighting]
    'health': (10, 1, 1),        # data6 [healthy]
    'timing': (10, 2, 1),        # data6 [timingMode] (no UI in the app)
    'auxheat': (10, 3, 1),       # data6 [dryingmode] aux heat in heat mode, drying in cool/dry
    'wdmode': (10, 4, 2),        # data6 [wdNumberMode] (no UI in the app)
    'sleep': (10, 6, 1),         # data6 [sleep]
    'eco': (10, 7, 1),           # data6 [eco]
    'offtimer_on': (11, 0, 1),   # data7 [shutEnabled]
    'offtimer_hi': (11, 1, 3),   # data7 top 3 bits of off-time minutes
    'ontimer_on': (11, 4, 1),    # data7 [bootEnabled]
    'ontimer_hi': (11, 5, 3),    # data7 top 3 bits of on-time minutes
    'ontimer_lo': (12, 0, 8),    # data8 low 8 bits of on-time minutes
    'offtimer_lo': (13, 0, 8),   # data9 low 8 bits of off-time minutes
    'stepless': (14, 0, 8),      # data10 [wujiNum]
}
# frame[15], frame[16]: data11/12 indoor temperature, whole degrees C + tenths (read-only)


class Refused(Exception):
    pass


def get(f, name):
    i, start, n = FIELDS[name]
    return (f[i] >> (8 - start - n)) & ((1 << n) - 1)


def put(f, name, val):
    i, start, n = FIELDS[name]
    shift = 8 - start - n
    mask = ((1 << n) - 1) << shift
    f[i] = (f[i] & ~mask & 0xFF) | ((int(val) << shift) & mask)


def mode_name(f):
    m = get(f, 'mode')
    return MODES[m] if m < len(MODES) else str(m)


def get_temp(f):
    code = get(f, 'temp')
    if get(f, 'fahrenheit'):
        return CODE2F[format(code, '05b')]
    code = code - 16 if code >= 16 else code
    return code + 16 if code > 0 else 16


def put_temp(f, t):
    if get(f, 'fahrenheit'):
        if t not in F2CODE:
            raise Refused('temp must be 61-88 F')
        put(f, 'temp', int(F2CODE[t], 2))
    else:
        if not 16 <= t <= 31:
            raise Refused('temp must be 16-31 C')
        put(f, 'temp', t - 16)


def get_timer(f, which):
    minutes = (get(f, which + '_hi') << 8) | get(f, which + '_lo')
    return get(f, which + '_on'), f'{minutes // 60:02d}:{minutes % 60:02d}'


def put_timer(f, which, enabled, hhmm=None):
    if hhmm is not None:
        try:
            h, m = (int(x) for x in hhmm.split(':'))
        except ValueError:
            raise Refused('time must be HH:MM')
        if not (0 <= h < 24 and 0 <= m < 60):
            raise Refused('time must be HH:MM')
        minutes = h * 60 + m
        put(f, which + '_hi', minutes >> 8)
        put(f, which + '_lo', minutes & 0xFF)
    put(f, which + '_on', 1 if enabled else 0)


def decode(f):
    fahrenheit = get(f, 'fahrenheit')
    on_en, on_t = get_timer(f, 'ontimer')
    off_en, off_t = get_timer(f, 'offtimer')
    fan = get(f, 'fan')
    return {
        'power': 'on' if get(f, 'power') else 'off',
        'mode': mode_name(f),
        'set_temp': f'{get_temp(f)} {"F" if fahrenheit else "C"}',
        # app: F shows byte11 * 1.8 + 32 (tenths ignored), C shows byte11 + "." + byte12
        'room_temp': f'{f[15] * 1.8 + 32:.0f} F' if fahrenheit else f'{f[15]}.{f[16]} C',
        'fan': 'turbo' if get(f, 'turbo') else 'quiet' if get(f, 'quiet') else 'auto' if fan == 0 else fan,
        'stepless': f[14],
        **{k: 'on' if get(f, k) else 'off' for k in ('display', 'health', 'sleep', 'eco', 'auxheat', 'timing')},
        'wdmode': get(f, 'wdmode'),
        'vswing': get(f, 'vswing'), 'hswing': get(f, 'hswing'),
        'ontimer': on_t if on_en else 'off',
        'offtimer': off_t if off_en else 'off',
    }


def onoff(v):
    v = v.lower()
    if v in ('on', '1', 'true', 'yes'):
        return 1
    if v in ('off', '0', 'false', 'no'):
        return 0
    raise Refused(f'expected on/off, got {v!r}')


def app_fan_check(f):
    # APP RULE [check] ConditionerWind.vue checkWindChangeCmd:
    #   no fan/turbo/quiet/stepless changes in dry mode, or in cool mode while eco is on.
    if mode_name(f) == 'dry':
        raise Refused('app rule: fan settings cannot be changed in dry mode')
    if mode_name(f) == 'cool' and get(f, 'eco'):
        raise Refused('app rule: fan settings cannot be changed in cool mode with eco on')


ORDER = ['power', 'tempunit', 'mode']
# APP RULE [check] checkDevCmd(): these screens only work while the unit is on.
# display, drying and the timers work while off.
APP_NEEDS_POWER = {'mode', 'temp', 'tempunit', 'fan', 'stepless', 'turbo', 'quiet', 'vswing', 'hswing',
                   'health', 'sleep', 'eco', 'auxheat'}


def build_command(frame, pairs, app_rules=False):
    """Return a command frame with the given settings applied.

    app_rules=False: only the named fields change (plus header byte and checksum).
    app_rules=True:  also apply the official app's checks and side effects (APP RULE).
    """
    f = bytearray(frame)
    items = []
    for p in pairs:
        k, sep, v = p.partition('=')
        if not sep or not v:
            raise Refused(f'expected key=value, got {p!r}')
        items.append((k.lower(), v.strip()))
    keys = [k for k, _ in items]
    if len(set(keys)) != len(keys):
        raise Refused('each setting may be given only once')
    items.sort(key=lambda kv: ORDER.index(kv[0]) if kv[0] in ORDER else len(ORDER))
    explicit_temp = 'temp' in keys
    rules = app_rules

    for k, v in items:
        if rules and k in APP_NEEDS_POWER and not get(f, 'power'):
            raise Refused(f'app rule: {k} needs the unit switched on first (add power=on)')
        mode = mode_name(f)

        if k == 'power':
            val = onoff(v)
            put(f, 'power', val)
            if rules:
                # APP RULE [side effect] cmd01: power on clears aux heat/drying,
                # power off clears sleep, and every power command disables both timers.
                put(f, 'auxheat' if val else 'sleep', 0)
                put_timer(f, 'ontimer', False)
                put_timer(f, 'offtimer', False)

        elif k == 'tempunit':
            if v.lower() not in ('c', 'f'):
                raise Refused('tempunit must be c or f')
            put(f, 'fahrenheit', 1 if v.lower() == 'f' else 0)

        elif k == 'mode':
            if v.lower() not in MODES:
                raise Refused(f'mode must be one of {", ".join(MODES)}')
            new, old = v.lower(), mode
            put(f, 'mode', MODES.index(new))
            if rules:
                # APP RULE [side effect] cmd05 (mode change):
                if not explicit_temp:
                    # app restores the temperature it last used in that mode; with no memory it
                    # uses auto 25 C / 77 F, heat 28 C / 82 F, others 27 C / 81 F.
                    c_default = {'auto': 25, 'heat': 28}.get(new, 27)
                    f_default = {'auto': 77, 'heat': 82}.get(new, 81)
                    put_temp(f, f_default if get(f, 'fahrenheit') else c_default)
                if new == 'heat' and old != 'heat':
                    put(f, 'auxheat', 1)          # entering heat turns aux heat on
                if new == 'dry':
                    put(f, 'fan', 1)              # dry forces fan 1, turbo/quiet off
                    put(f, 'quiet', 0)
                    put(f, 'turbo', 0)
                put(f, 'sleep', 0)                # every mode change clears sleep and eco
                put(f, 'eco', 0)

        elif k == 'temp':
            if rules and mode == 'auto':
                # APP RULE [check] ConditionerPattern.vue: no temperature picker in auto mode.
                raise Refused('app rule: temperature cannot be set in auto mode')
            put_temp(f, int(v))

        elif k == 'fan':
            level = 0 if v.lower() == 'auto' else int(v)
            if not 0 <= level <= 6:
                raise Refused('fan must be auto or 1-6')
            if rules:
                app_fan_check(f)
            put(f, 'fan', level)
            if rules:
                put(f, 'quiet', 0)                # APP RULE [side effect] cmd03: clears quiet, turbo
                put(f, 'turbo', 0)

        elif k == 'stepless':
            n = int(v)
            limit = 100 if rules else 255         # APP RULE [check] wind slider max 100
            if not 0 <= n <= limit:
                raise Refused(f'stepless must be 0-{limit}')
            if rules:
                app_fan_check(f)
                # APP RULE [side effect] the stepless slider is only shown at fan level 6
                put(f, 'fan', 6)
                put(f, 'quiet', 0)
                put(f, 'turbo', 0)
            put(f, 'stepless', n)

        elif k == 'turbo':
            val = onoff(v)
            if rules:
                app_fan_check(f)
                if val and mode == 'auto':
                    # APP RULE [check] ConditionerWind.vue actionCmd5: no turbo in auto mode.
                    raise Refused('app rule: turbo is not available in auto mode')
            put(f, 'turbo', val)
            if rules:
                put(f, 'quiet', 0)                # APP RULE [side effect] cmd02: clears quiet, fan auto
                put(f, 'fan', 0)

        elif k == 'quiet':
            val = onoff(v)
            if rules:
                app_fan_check(f)
            put(f, 'quiet', val)
            if rules:
                put(f, 'turbo', 0)                # APP RULE [side effect] cmd06: clears turbo, fan auto
                put(f, 'fan', 0)

        elif k in ('vswing', 'hswing'):
            n = int(v)
            allowed = list(range(0, 7)) if k == 'vswing' else [0, 1, 2, 3, 4, 5, 6, 12, 13]
            if n not in allowed:
                raise Refused(f'{k} must be one of {allowed}')
            put(f, k, n)

        elif k in ('display', 'health', 'timing'):
            put(f, k, onoff(v))

        elif k == 'wdmode':
            n = int(v)
            if not 0 <= n <= 3:
                raise Refused('wdmode must be 0-3')
            put(f, 'wdmode', n)

        elif k == 'sleep':
            val = onoff(v)
            if rules and mode not in ('cool', 'dry', 'heat'):
                # APP RULE [check] ConditionerSetting.vue sleepEnabledChange
                raise Refused('app rule: sleep is only available in cool, dry and heat mode')
            put(f, 'sleep', val)
            if rules and val:
                put(f, 'eco', 0)                  # APP RULE [side effect] cmd16: sleep on clears eco

        elif k == 'eco':
            val = onoff(v)
            if rules and mode != 'cool':
                # APP RULE [check] ConditionerSetting.vue jienengEnabledChange
                raise Refused('app rule: eco is only available in cool mode')
            put(f, 'eco', val)
            if rules and val:
                put(f, 'sleep', 0)                # APP RULE [side effect] cmd17: eco on clears
                put(f, 'fan', 0)                  # sleep and sets fan auto

        elif k == 'auxheat':
            if rules and mode != 'heat':
                # APP RULE [check] ConditionerSetting.vue fureEnabledChange
                raise Refused('app rule: auxheat is only available in heat mode')
            put(f, 'auxheat', onoff(v))

        elif k == 'drying':
            if rules and (get(f, 'power') or mode not in ('cool', 'dry')):
                # APP RULE [check] ConditionerSetting.vue ganzaoEnabledChange
                raise Refused('app rule: drying can only be set while the unit is off, in cool or dry mode')
            put(f, 'auxheat', onoff(v))

        elif k in ('ontimer', 'offtimer'):
            if v.lower() == 'off':
                put_timer(f, k, False)
            else:
                put_timer(f, k, True, v)

        else:
            raise Refused(f'unknown setting {k!r}')

    f[3] = 0x01                     # command byte: 0x01 = control (0xA0 = query)
    f[20] = sum(f[:20]) & 0xFF      # checksum
    return bytes(f)


def read_frame(s, timeout=6):
    buf, end = b'', time.time() + timeout
    while time.time() < end:
        start = buf.find(b'\xAA\xAA')
        if start != -1 and len(buf) - start >= 21:
            return bytearray(buf[start:start + 21])
        try:
            chunk = s.recv(64)
        except socket.timeout:
            break
        if not chunk:
            break
        buf += chunk
    raise RuntimeError('no status frame from the AC')


def status(ip):
    with socket.create_connection((ip, 12416), timeout=5) as s:
        s.sendall(STATUS_REQ)
        return read_frame(s)


def set_values(ip, pairs, app_rules=False):
    with socket.create_connection((ip, 12416), timeout=5) as s:
        s.sendall(STATUS_REQ)
        cmd = build_command(read_frame(s), pairs, app_rules)
        s.sendall(cmd)
        try:
            return read_frame(s)
        except RuntimeError:
            return None


def discover(bcast='255.255.255.255'):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(('', 0))
    s.settimeout(1)
    found, end = {}, time.time() + 6
    while time.time() < end:
        s.sendto(DISCOVER, (bcast, 12414))
        try:
            d, (ip, _) = s.recvfrom(1024)
        except (socket.timeout, ConnectionResetError):
            continue
        if len(d) >= 13 and d[2] == 12 and d[3] == 0x03 and ip not in found:
            found[ip] = {'id': d[7:13].hex(), 'type': d[4:7].hex()}
    return found


def show(f):
    for k, v in decode(f).items():
        print(f'{k:10} {v}')


def main(a):
    flags = {x for x in a if x.startswith('--')}
    a = [x for x in a if not x.startswith('--')]
    try:
        if a[:1] == ['discover']:
            b = a[a.index('-b') + 1] if '-b' in a else '255.255.255.255'
            devs = discover(b)
            for ip, d in devs.items():
                print(f'{ip}  id {d["id"]}  type {d["type"]}')
            print(f'found {len(devs)}')
        elif len(a) == 2 and a[0] == 'status':
            f = status(a[1])
            if '--raw' in flags:
                print(f.hex(' '))
            show(f)
        elif len(a) >= 3 and a[0] == 'set':
            new = set_values(a[1], a[2:], app_rules='--app-rules' in flags)
            if new is None:
                print('sent (no confirmation frame received)')
            else:
                show(new)
        else:
            print(__doc__)
    except Refused as e:
        sys.exit(f'Not sent: {e}')


if __name__ == '__main__':
    main(sys.argv[1:])
