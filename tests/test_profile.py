"""Offline tests for the profile (unit names) in ac_control.py."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ac_control as ac  # noqa: E402

REC = bytearray.fromhex('aa aa 12 00 0a 0a 00 04 0c 00 80 00 00 00 00 17 05 00 00 00 26')


def sample():
    return {'broadcast': '192.168.1.255', 'devices': {
        'bedroom': {'id': '08bc20a1b2c3', 'ip': '192.168.1.44', 'label': 'Bedroom'},
        'living': {'id': '08bc20d4e5f6', 'ip': '192.168.1.45', 'label': ''}}}


class Resolve(unittest.TestCase):
    def test_by_name_ip_id_all(self):
        p = sample()
        self.assertEqual(ac.resolve('Bedroom', p)[0]['ip'], '192.168.1.44')
        self.assertEqual(ac.resolve('192.168.1.45', p)[0]['name'], 'living')
        self.assertEqual(ac.resolve('08:BC:20:A1:B2:C3', p)[0]['name'], 'bedroom')
        self.assertEqual([u['name'] for u in ac.resolve('all', p)], ['bedroom', 'living'])

    def test_unknown_ip_and_id_pass_through(self):
        p = sample()
        self.assertEqual(ac.resolve('192.168.1.99', p), [{'name': None, 'ip': '192.168.1.99', 'id': None}])
        self.assertEqual(ac.resolve('08bc20ffffff', p), [{'name': None, 'ip': None, 'id': '08bc20ffffff'}])

    def test_unknown_name_and_empty_all(self):
        with self.assertRaises(ac.ProfileError):
            ac.resolve('kitchen', sample())
        with self.assertRaises(ac.ProfileError):
            ac.resolve('all', {'devices': {}})

    def test_check_name(self):
        self.assertEqual(ac.check_name('Kids-Room_2'), 'kids-room_2')
        for bad in ('all', '', 'has space', '08bc20a1b2c3', '-x', 'x' * 33):
            with self.subTest(bad=bad), self.assertRaises(ac.ProfileError):
                ac.check_name(bad)


class SaveFound(unittest.TestCase):
    def test_adds_new_and_updates_ip(self):
        p = sample()
        msgs = ac.save_found(p, {'192.168.1.50': {'id': '08bc20a1b2c3', 'type': ''},
                                 '192.168.1.51': {'id': '08bc20009999', 'type': ''}})
        self.assertEqual(p['devices']['bedroom']['ip'], '192.168.1.50')
        self.assertEqual(p['devices']['ac-9999'], {'id': '08bc20009999', 'ip': '192.168.1.51', 'label': ''})
        self.assertEqual(len(msgs), 2)
        self.assertEqual(ac.save_found(p, {'192.168.1.51': {'id': '08bc20009999', 'type': ''}}), [])

    def test_name_collision(self):
        p = {'devices': {'ac-9999': {'id': '08bc20aa9999', 'ip': '1.1.1.1'}}}
        ac.save_found(p, {'192.168.1.51': {'id': '08bc20bb9999', 'type': ''}})
        self.assertIn('ac-9999-2', p['devices'])


class FileAndHealing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'profile.json')

    def tearDown(self):
        for f in os.listdir(self.dir):
            os.unlink(os.path.join(self.dir, f))
        os.rmdir(self.dir)

    def test_load_missing_and_roundtrip(self):
        self.assertEqual(ac.load_profile(self.path), {'devices': {}})
        ac.save_profile(self.path, sample())
        self.assertEqual(ac.load_profile(self.path), sample())

    def test_invalid_json(self):
        with open(self.path, 'w') as fh:
            fh.write('{nope')
        with self.assertRaises(ac.ProfileError):
            ac.load_profile(self.path)

    def test_run_on_relocates_and_saves(self):
        p = sample()
        ac.save_profile(self.path, p)
        unit = ac.resolve('bedroom', p)[0]
        calls = []

        def fake_status(ip):
            calls.append(ip)
            if ip == '192.168.1.44':
                raise OSError('timed out')
            return REC

        with mock.patch.object(ac, 'discover', return_value={'192.168.1.60': {'id': '08bc20a1b2c3', 'type': ''}}), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ac.run_on(unit, p, self.path, '192.168.1.255', fake_status), REC)
        self.assertEqual(calls, ['192.168.1.44', '192.168.1.60'])
        self.assertEqual(ac.load_profile(self.path)['devices']['bedroom']['ip'], '192.168.1.60')

    def test_run_on_plain_ip_does_not_retry(self):
        unit = {'name': None, 'ip': '192.168.1.99', 'id': None}
        with self.assertRaises(OSError):
            ac.run_on(unit, {'devices': {}}, self.path, 'x', mock.Mock(side_effect=OSError('down')))

    def test_cli_name_and_forget(self):
        ac.save_profile(self.path, sample())
        with redirect_stdout(io.StringIO()):
            ac.main(['name', 'living', 'lounge', '--label=Living room', f'--profile={self.path}'])
        d = ac.load_profile(self.path)['devices']
        self.assertNotIn('living', d)
        self.assertEqual(d['lounge'], {'id': '08bc20d4e5f6', 'ip': '192.168.1.45', 'label': 'Living room'})
        with redirect_stdout(io.StringIO()):
            ac.main(['forget', 'lounge', f'--profile={self.path}'])
        self.assertNotIn('lounge', ac.load_profile(self.path)['devices'])
        with self.assertRaises(SystemExit):
            ac.main(['name', 'bedroom', 'all', f'--profile={self.path}'])

    def test_cli_set_all_validates_first(self):
        ac.save_profile(self.path, sample())
        with mock.patch.object(ac, 'set_values') as sv, self.assertRaises(SystemExit):
            ac.main(['set', 'all', 'temp=99', f'--profile={self.path}'])
        sv.assert_not_called()

    def test_profile_file_is_valid_example(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, 'profile.example.json'), encoding='utf-8') as fh:
            ex = json.load(fh)
        for n, d in ex['devices'].items():
            self.assertEqual(ac.check_name(n), n)
            self.assertTrue(ac.ID_RE.match(d['id']) and ac.IP_RE.match(d['ip']))


if __name__ == '__main__':
    unittest.main()
