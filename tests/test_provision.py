"""Offline tests for provision_ac.py helpers (netsh output is simulated)."""
import os
import sys
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import provision_ac as p  # noqa: E402

NS = '{http://www.microsoft.com/networking/WLAN/profile/v1}'

SCAN = """
Interface name : Wi-Fi 2
There are 3 networks currently visible.

SSID 1 : SMART_b2c3
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 08:bc:20:a1:b2:c4
         Signal             : 81%
         Radio type         : 802.11n
SSID 2 : MyHome-2.4
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 02:00:00:00:00:01
         Signal             : 99%
SSID 3 : SMART_d4e5
    Network type            : Infrastructure
    Authentication          : Open
    Encryption              : None
    BSSID 1                 : 08:bc:20:aa:d4:e6
         Signal             : 40%
    BSSID 2                 : 08:bc:20:aa:d4:e7
         Signal             : 55%
"""

DRIVERS = """
Interface name: Wi-Fi
    Driver                    : Intel(R) Wi-Fi 6E AX211 160MHz
    Radio types supported     : 802.11b 802.11g 802.11n 802.11a 802.11ac 802.11ax
Interface name: Wi-Fi 2
    Driver                    : TP-Link Wireless USB Adapter
    Radio types supported     : 802.11n 802.11g 802.11b
"""

PROFILES = """
Profiles on interface Wi-Fi 2:

User profiles
-------------
    All User Profile     : SMART_b2c3
    All User Profile     : MyHome-2.4
"""


class Netsh(unittest.TestCase):
    def test_scan_parsing(self):
        with mock.patch.object(p, 'netsh', return_value=(0, SCAN)):
            nets = p.scan_smart('Wi-Fi 2')
        self.assertEqual([n['ssid'] for n in nets], ['SMART_b2c3', 'SMART_d4e5'])
        self.assertEqual((nets[0]['auth'], nets[0]['enc'], nets[0]['signal']), ('WPA2-Personal', 'CCMP', 81))
        self.assertEqual((nets[1]['auth'], nets[1]['signal']), ('Open', 55))

    def test_location_blocked(self):
        msg = 'Network shell commands need location permission to access WLAN information.'
        with mock.patch.object(p, 'netsh', return_value=(1, msg)):
            self.assertIsNone(p.scan_smart('Wi-Fi 2'))

    def test_interfaces(self):
        with mock.patch.object(p, 'netsh', return_value=(0, DRIVERS)):
            self.assertEqual(p.wifi_interfaces(), [['Wi-Fi', 'Intel(R) Wi-Fi 6E AX211 160MHz'],
                                                   ['Wi-Fi 2', 'TP-Link Wireless USB Adapter']])

    def test_leftover_profiles(self):
        with mock.patch.object(p, 'netsh', return_value=(0, PROFILES)):
            self.assertEqual(p.leftover_profiles('Wi-Fi 2'), ['SMART_b2c3'])


class Profile(unittest.TestCase):
    def test_profile_xml(self):
        cases = [('WPA2-Personal', 'CCMP', ('WPA2PSK', 'AES')), ('', '', ('WPA2PSK', 'AES')),
                 ('WPA-Personal', 'TKIP', ('WPAPSK', 'TKIP')), ('WPA3-Personal', 'GCMP', ('WPA3SAE', 'AES')),
                 ('Open', 'None', ('open', 'none'))]
        for auth, enc, expected in cases:
            with self.subTest(auth=auth):
                x = ET.fromstring(p.profile_xml('SMART_<&>1', auth, enc, 'pa&ss<88>'))
                got = (x.find(f'.//{NS}authentication').text, x.find(f'.//{NS}encryption').text)
                self.assertEqual(got, expected)
                self.assertEqual(x.find(f'{NS}name').text, 'SMART_<&>1')
                self.assertEqual(x.find(f'{NS}connectionMode').text, 'manual')
                key = x.find(f'.//{NS}keyMaterial')
                if expected[0] == 'open':
                    self.assertIsNone(key)
                else:
                    self.assertEqual(key.text, 'pa&ss<88>')


class Misc(unittest.TestCase):
    def test_args(self):
        o = p.parse_args(['--ssid', 'SMART_1', '--ssid', 'SMART_2', '--interface', 'Wi-Fi 2',
                          '--no-find', '--hotspot-password', 'x', '--home-ssid', 'Home'])
        self.assertEqual((o['ssids'], o['interface'], o['find'], o['hotspot_password'], o['home_ssid']),
                         (['SMART_1', 'SMART_2'], 'Wi-Fi 2', False, 'x', 'Home'))
        self.assertEqual(p.parse_args([])['hotspot_password'], '88888888')

    def test_json_part(self):
        reply = 'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n{"reg":0,"id":"08bc20a1b2c3"}'
        self.assertEqual(p.json_part(reply), {'reg': 0, 'id': '08bc20a1b2c3'})
        self.assertIsNone(p.json_part(''))

    def test_report(self):
        with mock.patch('builtins.print'):
            self.assertEqual(p.report({'reg': 0, 'id': 'abc'}), 'abc')
            self.assertIsNone(p.report({'reg': 1}))
            self.assertIsNone(p.report(None))


if __name__ == '__main__':
    unittest.main()
