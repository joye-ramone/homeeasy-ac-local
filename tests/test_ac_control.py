"""Offline tests for ac_control.py, using a status frame recorded from a real unit."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ac_control as ac  # noqa: E402
from ac_control import Refused, decode  # noqa: E402

# unit off, heat, 28 C, display on, room 23.5 C
REC = bytes.fromhex('aa aa 12 00 0a 0a 00 04 0c 00 80 00 00 00 00 17 05 00 00 00 26')


def plain(frame, pairs):
    return ac.build_command(frame, pairs)


def app(frame, pairs):
    return ac.build_command(frame, pairs, app_rules=True)


def changed(a, b):
    return [i for i in range(20) if a[i] != b[i]]


class FrameBasics(unittest.TestCase):
    def test_decode_recorded(self):
        s = decode(REC)
        self.assertEqual((s['power'], s['mode'], s['set_temp'], s['room_temp'], s['display']),
                         ('off', 'heat', '28 C', '23.5 C', 'on'))
        self.assertEqual((s['ontimer'], s['offtimer']), ('off', 'off'))

    def test_checksum_and_command_byte(self):
        self.assertEqual(sum(REC[:20]) & 0xFF, REC[20])
        c = plain(REC, ['display=off'])
        self.assertEqual(c[3], 0x01)
        self.assertEqual(sum(c[:20]) & 0xFF, c[20])

    def test_status_request(self):
        self.assertEqual(sum(ac.STATUS_REQ[:20]) & 0xFF, ac.STATUS_REQ[20])

    def test_celsius_roundtrip(self):
        on = plain(REC, ['power=on'])
        for t in range(16, 32):
            self.assertEqual(ac.get_temp(plain(on, [f'temp={t}'])), t)

    def test_fahrenheit_roundtrip(self):
        for t in ac.F2CODE:
            self.assertEqual(ac.get_temp(plain(REC, ['tempunit=f', f'temp={t}'])), t)
        self.assertEqual(decode(plain(REC, ['tempunit=f', 'temp=75']))['set_temp'], '75 F')

    def test_timer_encoding(self):
        tm = plain(REC, ['ontimer=07:30', 'offtimer=23:45'])
        on_min, off_min = 7 * 60 + 30, 23 * 60 + 45
        self.assertEqual(tm[11], (1 << 7) | ((off_min >> 8) << 4) | (1 << 3) | (on_min >> 8))
        self.assertEqual((tm[12], tm[13]), (on_min & 0xFF, off_min & 0xFF))
        self.assertEqual((decode(tm)['ontimer'], decode(tm)['offtimer']), ('07:30', '23:45'))
        self.assertEqual(decode(plain(tm, ['offtimer=off']))['ontimer'], '07:30')


class PlainMode(unittest.TestCase):
    """Default: only the named fields change."""

    def test_only_named_bits_change(self):
        self.assertEqual(changed(REC, plain(REC, ['display=off'])), [3, 10])
        self.assertEqual(changed(REC, plain(REC, ['temp=22'])), [3, 8])
        self.assertEqual(changed(REC, plain(REC, ['power=on'])), [3, 7])

    def test_mode_keeps_temperature(self):
        c = plain(REC, ['mode=cool'])
        self.assertEqual((decode(c)['mode'], decode(c)['set_temp']), ('cool', '28 C'))

    def test_restoring_same_values_is_noop(self):
        self.assertEqual(changed(REC, plain(REC, ['power=off', 'mode=heat', 'temp=28'])), [3])

    def test_advanced_fields(self):
        c = plain(REC, ['timing=on', 'wdmode=2', 'stepless=200'])
        self.assertEqual((decode(c)['timing'], decode(c)['wdmode'], decode(c)['stepless']), ('on', 2, 200))

    def test_invalid_input(self):
        for pairs in (['foo=1'], ['wdmode=4'], ['temp=32'], ['temp=15'], ['fan=7'], ['hswing=9'],
                      ['ontimer=25:00'], ['ontimer=abc'], ['mode=turbo'], ['display=maybe'],
                      ['fan=1', 'fan=2'], ['power']):
            with self.subTest(pairs=pairs), self.assertRaises(Refused):
                plain(REC, pairs)


class AppRules(unittest.TestCase):
    def setUp(self):
        self.cool = app(REC, ['power=on', 'mode=cool'])

    def refused(self, frame, pairs):
        with self.assertRaises(Refused):
            app(frame, pairs)

    def test_needs_power(self):
        self.refused(REC, ['temp=24'])
        self.refused(REC, ['mode=cool'])
        self.assertEqual(decode(app(REC, ['display=off']))['display'], 'off')  # works while off

    def test_mode_defaults(self):
        self.assertEqual(decode(self.cool)['set_temp'], '27 C')
        self.assertEqual(decode(app(REC, ['power=on', 'temp=24', 'mode=cool']))['set_temp'], '24 C')
        a = app(self.cool, ['mode=auto'])
        self.assertEqual(decode(a)['set_temp'], '25 C')
        self.refused(a, ['temp=22'])
        self.refused(a, ['turbo=on'])

    def test_heat_and_dry(self):
        h = app(self.cool, ['mode=heat'])
        self.assertEqual((decode(h)['auxheat'], decode(h)['set_temp']), ('on', '28 C'))
        d = app(self.cool, ['mode=dry'])
        self.assertEqual(decode(d)['fan'], 1)
        self.refused(d, ['fan=3'])

    def test_power_side_effects(self):
        self.assertEqual(decode(app(REC, ['power=on']))['auxheat'], 'off')
        tm = plain(REC, ['ontimer=07:30'])
        self.assertEqual(decode(app(tm, ['power=on']))['ontimer'], 'off')
        sl = app(self.cool, ['sleep=on'])
        self.assertEqual(decode(app(sl, ['power=off']))['sleep'], 'off')

    def test_fan_turbo_quiet_exclusive(self):
        t = app(app(self.cool, ['fan=4']), ['turbo=on'])
        self.assertEqual(decode(t)['fan'], 'turbo')
        q = app(t, ['quiet=on'])
        self.assertEqual((decode(q)['fan'], ac.get(q, 'turbo')), ('quiet', 0))
        self.assertEqual(decode(app(q, ['fan=3']))['fan'], 3)
        st = app(self.cool, ['stepless=60'])
        self.assertEqual((decode(st)['fan'], decode(st)['stepless']), (6, 60))
        self.refused(self.cool, ['stepless=101'])

    def test_eco_and_sleep(self):
        e = app(self.cool, ['fan=4', 'eco=on'])
        self.assertEqual((decode(e)['eco'], decode(e)['fan']), ('on', 'auto'))
        self.refused(e, ['fan=2'])
        sl = app(e, ['sleep=on'])
        self.assertEqual((decode(sl)['sleep'], decode(sl)['eco']), ('on', 'off'))
        self.refused(app(self.cool, ['mode=heat']), ['eco=on'])
        self.refused(app(self.cool, ['mode=fan']), ['sleep=on'])

    def test_drying_and_auxheat(self):
        off = app(self.cool, ['power=off'])
        self.assertEqual(decode(app(off, ['drying=on']))['auxheat'], 'on')
        self.refused(self.cool, ['drying=on'])
        self.refused(self.cool, ['auxheat=on'])


if __name__ == '__main__':
    unittest.main()
