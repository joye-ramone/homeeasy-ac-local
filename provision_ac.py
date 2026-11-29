"""Put Home Easy / Cooper&Hunter AC units onto your home Wi-Fi without the app.

Automatic mode (Windows, default):
  python provision_ac.py
    1. scans for SMART_* hotspots on a Wi-Fi adapter (or lets you type the names)
    2. you pick one, several or all units
    3. for each unit: connects to its hotspot, sends your Wi-Fi settings, disconnects
       and removes the temporary Wi-Fi profile
    4. finds the units on your home network, prints their IP addresses and adds
       them to ac_control.py's profile.json (as ac-<last 4 of id>; rename them later)

Manual mode (you already connected the PC to the AC hotspot yourself):
  python provision_ac.py --manual

Options:
  --interface "Wi-Fi 2"     Wi-Fi adapter to use for the AC hotspots (asked if several)
  --ssid SMART_xxxx         skip the scan and use this hotspot (repeatable)
  --hotspot-password PW     AC hotspot password (default 88888888)
  --home-ssid NAME          home network to put the units on (else picked from a list)
  --no-find                 do not look for the units on the home network afterwards

The Wi-Fi setup request is the same one the Home Easy app (v1.3.7) sends:
POST /setwifi to the AC's module on port 80, mode=0 ("Local"). See PROTOCOL.md.
Block 91.196.132.126 on your router afterwards.
Standard library only.
"""
import getpass
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from xml.sax.saxutils import escape

AC_IP = '10.10.100.254'
CLOUD = '91.196.132.126'
CLOUD_PORT = '1883'
MODE = '0'  # 0 = Local, 1 = Auto (cloud)
DEFAULT_HOTSPOT_PASSWORD = '88888888'
DISCOVER = b'\xAA\xAA\x06\x02\xFF\xFF\xFF\x00\x59'


# ---------------------------------------------------------------- AC module HTTP API

def http(raw: bytes, timeout=30) -> str:
    with socket.create_connection((AC_IP, 80), timeout=timeout) as s:
        s.sendall(raw)
        buf = b''
        try:
            while b'}' not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
        except socket.timeout:
            pass
    return buf.decode('utf-8', errors='replace')


def json_part(text: str):
    a, b = text.find('{'), text.rfind('}')
    return json.loads(text[a:b + 1]) if a != -1 and b != -1 else None


def ac_wifi_list():
    """Networks the AC can see. Raises OSError if the AC is not reachable."""
    req = (f'GET /getwifilist HTTP/1.1\r\nHost: {AC_IP}\r\n'
           'Accept: application/json, text/plain, */*\r\nUser-Agent: Mozilla/5.0\r\n\r\n').encode()
    data = json_part(http(req, timeout=20))
    seen = []
    for item in (data or {}).get('list', []):
        if item.get('ssid') and item['ssid'] not in seen:
            seen.append(item['ssid'])
    return seen


def ac_send_wifi(ssid, psw):
    body = f'urllenth={len(CLOUD)}&{CLOUD}&port={CLOUD_PORT}&mode={MODE}&ssid={ssid}&psw={psw}'.encode()
    req = (f'POST /setwifi HTTP/1.1\r\nHost: {AC_IP}\r\n'
           'Content-Type: application/x-www-form-urlencoded\r\n'
           'Accept: application/json, text/plain, */*\r\n'
           'Connection: keep-alive\r\n'
           f'Content-Length: {len(body)}\r\n'
           'User-Agent: Mozilla/5.0\r\n\r\n').encode() + body
    try:
        return json_part(http(req))
    except OSError as e:
        print(f'  connection ended: {e}')
        return None


def ac_reachable(timeout=1.0):
    try:
        with socket.create_connection((AC_IP, 80), timeout=timeout):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- home network choice

def choose_home_network(nets, preset=None):
    if preset:
        ssid = preset
    else:
        print('\nNetworks the AC can see (2.4 GHz only):')
        for i, n in enumerate(nets, 1):
            print(f'  {i}. {n}')
        choice = input('Home network for the AC (number or name): ').strip()
        ssid = nets[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(nets) else choice
    if not ssid:
        sys.exit('No network chosen.')
    psw = getpass.getpass(f'Password for "{ssid}" (hidden): ')
    bad = [c for c in '&=' if c in ssid + psw]
    if bad:
        print(f'Warning: the name or password contains {" ".join(bad)}. The AC firmware sends these '
              'unescaped and probably cannot handle them.')
        if input('Continue anyway? [y/N] ').strip().lower() != 'y':
            sys.exit('Cancelled.')
    if not 8 <= len(psw.encode()) <= 63:
        print('Note: WPA passwords are normally 8-63 characters.')
    return ssid, psw


def report(reply):
    if reply and reply.get('reg') == 0:
        print(f'  Accepted. Device id: {reply.get("id")}')
        return reply.get('id') or ''
    if reply:
        print(f'  The AC answered but did not confirm: {reply}')
    else:
        print('  No confirmation received. The AC may still have accepted it; '
              'check whether its hotspot disappears.')
    return None


# ---------------------------------------------------------------- Windows Wi-Fi (netsh)

LOCATION_HINT = ('Windows needs Location services to list nearby Wi-Fi networks.\n'
                 'Turn on: Settings > Privacy & security > Location > "Location services" and\n'
                 '"Let desktop apps access your location" (open it with: start ms-settings:privacy-location).\n'
                 'Or type the hotspot names yourself (they are shown in the Windows Wi-Fi list).')


def netsh(*args):
    r = subprocess.run(['netsh', 'wlan', *args], capture_output=True, text=True,
                       encoding='oem', errors='replace')
    return r.returncode, r.stdout + r.stderr


def wifi_interfaces():
    _, out = netsh('show', 'drivers')
    names, current = [], None
    for line in out.splitlines():
        if line.strip().lower().startswith('interface name'):
            current = line.split(':', 1)[1].strip()
            names.append([current, ''])
        elif current and line.strip().startswith('Driver ') and ':' in line and not names[-1][1]:
            names[-1][1] = line.split(':', 1)[1].strip()
    return names


def pick_interface(preset):
    ifaces = wifi_interfaces()
    if preset:
        return preset
    if not ifaces:
        sys.exit('No Wi-Fi adapter found.')
    if len(ifaces) == 1:
        return ifaces[0][0]
    print('Wi-Fi adapters:')
    for i, (name, drv) in enumerate(ifaces, 1):
        print(f'  {i}. {name}  ({drv})')
    print('Pick the one to use for the AC hotspots. It will be disconnected from its current network.')
    c = input('Adapter number: ').strip()
    if not (c.isdigit() and 0 < int(c) <= len(ifaces)):
        sys.exit('No adapter chosen.')
    return ifaces[int(c) - 1][0]


def scan_smart(iface):
    """Returns list of dicts (ssid, auth, enc, signal), or None if Windows blocks scanning."""
    code, out = netsh('show', 'networks', f'interface={iface}', 'mode=bssid')
    if 'location permission' in out.lower():
        return None
    nets, cur = [], None
    for line in out.splitlines():
        s = line.strip()
        key, _, val = s.partition(':')
        key, val = key.strip(), val.strip()
        if key.startswith('SSID ') and not key.startswith('SSID name'):
            cur = {'ssid': val, 'auth': '', 'enc': '', 'signal': 0}
            nets.append(cur)
        elif cur is not None and key == 'Authentication':
            cur['auth'] = val
        elif cur is not None and key == 'Encryption':
            cur['enc'] = val
        elif cur is not None and key == 'Signal':
            try:
                cur['signal'] = max(cur['signal'], int(val.rstrip('%')))
            except ValueError:
                pass
    return [n for n in nets if n['ssid'].upper().startswith('SMART_')]


def profile_xml(ssid, auth, enc, password):
    a = auth.lower()
    if 'open' in a:
        security = '<authEncryption><authentication>open</authentication><encryption>none</encryption>' \
                   '<useOneX>false</useOneX></authEncryption>'
    else:
        if 'wpa3' in a:
            authentication = 'WPA3SAE'
        elif 'wpa2' in a or not a:
            authentication = 'WPA2PSK'
        else:
            authentication = 'WPAPSK'
        encryption = 'TKIP' if 'tkip' in enc.lower() else 'AES'
        security = (f'<authEncryption><authentication>{authentication}</authentication>'
                    f'<encryption>{encryption}</encryption><useOneX>false</useOneX></authEncryption>'
                    f'<sharedKey><keyType>passPhrase</keyType><protected>false</protected>'
                    f'<keyMaterial>{escape(password)}</keyMaterial></sharedKey>')
    return ('<?xml version="1.0"?>\n'
            '<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
            f'<name>{escape(ssid)}</name><SSIDConfig><SSID><name>{escape(ssid)}</name></SSID></SSIDConfig>'
            '<connectionType>ESS</connectionType><connectionMode>manual</connectionMode>'
            f'<MSM><security>{security}</security></MSM></WLANProfile>')


def connect_hotspot(iface, net, password, wait=45):
    fd, path = tempfile.mkstemp(suffix='.xml')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(profile_xml(net['ssid'], net.get('auth', ''), net.get('enc', ''), password))
        code, out = netsh('add', 'profile', f'filename={path}', f'interface={iface}', 'user=current')
        if code != 0:
            print(f'  could not add the Wi-Fi profile: {out.strip()}')
            return False
    finally:
        os.unlink(path)
    code, out = netsh('connect', f'name={net["ssid"]}', f'ssid={net["ssid"]}', f'interface={iface}')
    if code != 0:
        print(f'  connect failed: {out.strip()}')
        return False
    end = time.time() + wait
    while time.time() < end:
        if ac_reachable():
            return True
        time.sleep(2)
    print(f'  connected to {net["ssid"]}, but the AC at {AC_IP} did not answer within {wait} s '
          '(wrong hotspot password?)')
    return False


def cleanup_hotspot(iface, ssid):
    netsh('disconnect', f'interface={iface}')
    netsh('delete', 'profile', f'name={ssid}', f'interface={iface}')


def leftover_profiles(iface):
    _, out = netsh('show', 'profiles', f'interface={iface}')
    names = []
    for line in out.splitlines():
        if ':' in line and 'profile' in line.lower():
            n = line.split(':', 1)[1].strip()
            if n.upper().startswith('SMART_'):
                names.append(n)
    return names


# ---------------------------------------------------------------- finding units on the home LAN

def local_broadcasts():
    addrs = {'255.255.255.255'}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(('127.', '169.254.', '10.10.100.')):
                addrs.add(ip.rsplit('.', 1)[0] + '.255')   # assumes /24 home networks
    except OSError:
        pass
    return sorted(addrs)


def find_units(ids, wait=120):
    want = {i.lower() for i in ids if i}
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(('', 0))
    s.settimeout(1)
    targets = local_broadcasts()
    if not want:
        wait = min(wait, 20)   # no ids to wait for: just list what answers
    end, next_send = time.time() + wait, 0
    while time.time() < end and not (want and want <= set(found.values())):
        if time.time() >= next_send:
            for t in targets:
                try:
                    s.sendto(DISCOVER, (t, 12414))
                except OSError:
                    pass
            next_send = time.time() + 3
        try:
            d, (ip, _) = s.recvfrom(1024)
        except (socket.timeout, ConnectionResetError):
            continue
        if len(d) >= 13 and d[2] == 12 and d[3] == 0x03 and not ip.startswith('10.10.100.'):
            dev_id = d[7:13].hex()
            if ip not in found:
                found[ip] = dev_id
                print(f'  {ip}  id {dev_id}{"  (new)" if dev_id in want else ""}')
    return found


# ---------------------------------------------------------------- flows

def manual(opts):
    try:
        nets = ac_wifi_list()
    except OSError as e:
        sys.exit(f'Could not reach the AC at {AC_IP}: {e}\nIs this PC connected to the AC hotspot?')
    ssid, psw = choose_home_network(nets, opts['home_ssid'])
    if input(f'Send Wi-Fi settings for "{ssid}" to the AC now? [y/N] ').strip().lower() != 'y':
        sys.exit('Cancelled.')
    print('Sending... (the AC may take up to 30 s to answer)')
    dev_id = report(ac_send_wifi(ssid, psw))
    if dev_id is not None:
        print('The AC will now leave its hotspot and join your Wi-Fi within about a minute.')


def automatic(opts):
    iface = pick_interface(opts['interface'])
    print(f'Using Wi-Fi adapter: {iface}')

    if opts['ssids']:
        hotspots = [{'ssid': s, 'auth': '', 'enc': '', 'signal': 0} for s in opts['ssids']]
    else:
        while True:
            hotspots = scan_smart(iface)
            if hotspots is None:
                print(LOCATION_HINT)
                typed = input('Hotspot names, separated by spaces (empty = quit): ').split()
                if not typed:
                    sys.exit('Nothing to do.')
                hotspots = [{'ssid': s, 'auth': '', 'enc': '', 'signal': 0} for s in typed]
                break
            if hotspots:
                break
            if input('No SMART_* hotspots visible. Press Enter to scan again, or q to quit: ') \
                    .strip().lower() == 'q':
                sys.exit('Nothing to do.')

        hotspots.sort(key=lambda n: -n['signal'])
        print('\nAC hotspots found:')
        for i, n in enumerate(hotspots, 1):
            sig = f'{n["signal"]:3d}%' if n['signal'] else '   ?'
            print(f'  {i}. {n["ssid"]:<16} signal {sig}  {n["auth"]}')
        sel = input('Which units? Numbers separated by spaces, or "all": ').strip().lower()
        if sel != 'all':
            idx = [int(x) for x in sel.split() if x.isdigit() and 0 < int(x) <= len(hotspots)]
            if not idx:
                sys.exit('Nothing selected.')
            hotspots = [hotspots[i - 1] for i in idx]

    home = None
    done_ids = []
    for n, net in enumerate(hotspots, 1):
        print(f'\n[{n}/{len(hotspots)}] {net["ssid"]}: connecting...')
        if not connect_hotspot(iface, net, opts['hotspot_password']):
            cleanup_hotspot(iface, net['ssid'])
            print('  skipped.')
            continue
        try:
            if home is None:
                home = choose_home_network(ac_wifi_list(), opts['home_ssid'])
                print(f'Units will join "{home[0]}".')
                if input('Start sending? [y/N] ').strip().lower() != 'y':
                    cleanup_hotspot(iface, net['ssid'])
                    sys.exit('Cancelled.')
            print('  sending Wi-Fi settings (up to 30 s)...')
            dev_id = report(ac_send_wifi(*home))
            if dev_id is not None:
                done_ids.append(dev_id)
        finally:
            cleanup_hotspot(iface, net['ssid'])

    left = leftover_profiles(iface)
    if left:
        print(f'\nSaved Windows Wi-Fi profiles for AC hotspots on {iface}: {", ".join(left)}')
        print('Windows may reconnect to these automatically when a unit is reset.')
        if input('Remove them? [y/N] ').strip().lower() == 'y':
            for name in left:
                netsh('delete', 'profile', f'name={name}', f'interface={iface}')
            print('Removed.')

    if not done_ids:
        sys.exit('\nNo unit confirmed the new settings.')
    print(f'\n{len(done_ids)} unit(s) accepted the settings.')
    if opts['find']:
        print('Looking for them on your home network (up to 2 minutes)...')
        found = find_units(done_ids)
        missing = [i for i in done_ids if i and i not in found.values()]
        if missing:
            print(f'Not found yet: {", ".join(missing)}. Try later: python ac_control.py discover --save')
        save_to_profile(found)
        print('Tip: give each unit a fixed IP address in your router.')


def save_to_profile(found):
    """Add the units found on the home network to ac_control's profile.json."""
    if not found:
        return
    try:
        import ac_control
        path = ac_control.profile_path()
        p = ac_control.load_profile(path)
        msgs = ac_control.save_found(p, {ip: {'id': i, 'type': ''} for ip, i in found.items()})
        ac_control.save_profile(path, p)
    except Exception as e:  # never fail provisioning because of the profile
        print(f'Could not update the profile: {e}')
        return
    for m in msgs:
        print(f'  profile: {m}')
    print(f'Name them with: python ac_control.py name <current-name> <new-name>   ({path})')


def parse_args(argv):
    opts = {'manual': False, 'interface': None, 'ssids': [], 'hotspot_password': DEFAULT_HOTSPOT_PASSWORD,
            'home_ssid': None, 'find': True}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ('-h', '--help'):
            print(__doc__)
            sys.exit(0)
        elif a == '--manual':
            opts['manual'] = True
        elif a == '--no-find':
            opts['find'] = False
        elif a in ('--interface', '--ssid', '--hotspot-password', '--home-ssid') and i + 1 < len(argv):
            i += 1
            if a == '--ssid':
                opts['ssids'].append(argv[i])
            else:
                opts[a[2:].replace('-', '_')] = argv[i]
        else:
            sys.exit(f'Unknown option {a!r}. See --help.')
        i += 1
    return opts


def main():
    opts = parse_args(sys.argv[1:])
    if opts['manual'] or os.name != 'nt':
        manual(opts)
    else:
        automatic(opts)


if __name__ == '__main__':
    main()
