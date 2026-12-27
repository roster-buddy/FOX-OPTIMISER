import base64
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import server


class Tests(unittest.TestCase):
    def test_independent_report_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            monitor = server.Monitor({}, Path(tmp))
            with patch.object(server.battery_demo, 'report', side_effect=ValueError('private')):
                history = monitor.financial_history()
                self.assertEqual(history['reportFailures'], ['Battery simulation'])
                self.assertIsNotNone(history['investmentRecovery'])
                self.assertIsNotNone(history['finance'])
                self.assertNotIn('private', json.dumps(history))
            with patch.object(server.investment_recovery, 'report', return_value={'value':float('nan')}):
                history = monitor.financial_history()
                self.assertEqual(history['reportFailures'], ['Battery recovery'])
                self.assertIsNone(history['investmentRecovery'])
                self.assertIsNotNone(history['finance'])
                json.dumps(history, allow_nan=False)
            self.assertEqual(monitor.financial_history()['reportFailures'], [])


    def test_ohme_status_and_mode_are_read_only_and_timestamped(self):
        stamp='2026-12-20T20:00:00Z'
        status=server.OHME_TEXT['ev_status']
        mode=server.OHME_TEXT['ev_charge_mode']
        result=server.normalize([{'entity_id':status,'state':'unplugged','last_reported':stamp},
                                 {'entity_id':mode,'state':'unavailable'}])
        self.assertEqual(result['ev_status']['value'],'unplugged')
        self.assertEqual(result['ev_status']['last_reported'],stamp)
        self.assertIsNone(result['ev_charge_mode']['value'])
        for value in ('Dynamic Charging','Max Charge'):
            self.assertEqual(server.normalize([{'entity_id':mode,'state':value}])['ev_charge_mode']['value'],value.lower())
        self.assertIsNone(server.normalize([{'entity_id':mode,'state':'unknown'}])['ev_charge_mode']['value'])

    def test_schedule_is_time_only_and_missing_is_not_zero(self):
        for state in ['23:30-01:00, 01:30-03:50', '03:30-03:38']:
            result = server.normalize([{'entity_id':server.OHME_SLOTS, 'state':state,
                                        'attributes':{'private':'never serve'},
                                        'last_reported':'2026-12-18T11:00:00Z'}])['ev_charge_slots']
            self.assertEqual(result['value'],state)
            self.assertEqual(result['quality'],'reported_times_without_dates')
            self.assertNotIn('private',json.dumps(result))
        for state in ['unknown','unavailable','','25:00-26:00','12:61-13:00','secret-text',None]:
            result = server.normalize([{'entity_id':server.OHME_SLOTS,'state':state}])['ev_charge_slots']
            self.assertIsNone(result['value'])
            self.assertEqual(result['status'],'unavailable')

    def test_persistence_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            monitor = server.Monitor({}, Path(tmp))
            readings = server.normalize([])
            with patch.object(server, 'fetch_states', return_value=readings): monitor.poll_once()
            monitor.pending.join()
            stamp = monitor.latest['fetched_at']
            with patch.object(server, 'fetch_states', side_effect=RuntimeError('PRIVATE-TOKEN')): monitor.poll_once()
            self.assertFalse(monitor.latest['connected'])
            self.assertEqual(stamp, monitor.latest['fetched_at'])
            self.assertNotIn('PRIVATE-TOKEN', json.dumps(monitor.latest))
            restarted = server.Monitor({}, Path(tmp))
            self.assertFalse(restarted.latest['connected'])
            with patch.object(server, 'fetch_states', return_value=readings): restarted.poll_once()
            restarted.pending.join()
            self.assertTrue(restarted.latest['connected'])
            with sqlite3.connect(Path(tmp)/'readings.sqlite3') as db:
                self.assertEqual(db.execute('SELECT count(*) FROM snapshots').fetchone()[0], 2)

    def test_session_observations_separate_from_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            monitor=server.Monitor({},Path(tmp))
            readings=server.normalize([{'entity_id':'sensor.octopus_energy_example_octoplus_weekend_happy_hour_tokens','state':'11'}])
            with patch.object(server,'fetch_states',return_value=readings): monitor.poll_once()
            self.assertTrue(monitor.latest['connected'])
            monitor.pending.join()
            self.assertEqual(monitor.latest['octopusSessions']['tokens'],11)
            self.assertNotIn('_accountScope',monitor.latest['octopusSessions'])
            with sqlite3.connect(Path(tmp)/'readings.sqlite3') as db:
                payload=json.loads(db.execute('SELECT payload FROM snapshots').fetchone()[0])
                self.assertNotIn('octopusSessions',payload)
                self.assertNotIn('_octopusSessions',payload['readings'])

    def test_battery_diagnostics_preserve_direction_and_limits(self):
        rows = server.normalize([
            {'entity_id': 'sensor.foxess_inverter_bat_power', 'state': '-4.581',
             'attributes': {'unit_of_measurement': 'kW'}},
            {'entity_id': 'sensor.foxess_max_bat_discharge_current', 'state': '12',
             'last_reported': '2026-12-22T23:20:14Z', 'attributes': {'unit_of_measurement': 'A'}},
            {'entity_id': 'sensor.foxess_bat_temperature', 'state': '23.6'},
        ])
        self.assertEqual(rows['inverter_bat_power']['value'], -4.581)
        limit = rows['max_bat_discharge_current']
        self.assertEqual((limit['value'], limit['unit']), (12, 'A'))
        self.assertEqual(limit['last_reported'], '2026-12-22T23:20:14Z')
        self.assertEqual(rows['bat_temperature']['value'], 23.6)
        self.assertIsNone(rows['bat_soh']['value'])

    def test_missing_and_nonfinite_are_not_zero(self):
        rows = server.normalize([
            {'entity_id': server.SENSORS['solar'], 'state': '0', 'attributes': {'unit_of_measurement': 'kW'}},
            {'entity_id': server.SENSORS['soc'], 'state': 'unknown'},
            {'entity_id': server.SENSORS['load'], 'state': 'NaN'},
            {'entity_id': 'sensor.private', 'state': 'secret'},
        ])
        self.assertEqual(rows['solar']['value'], 0)
        self.assertIsNone(rows['soc']['value'])
        self.assertIsNone(rows['load']['value'])
        self.assertIsNone(rows['export']['value'])
        self.assertNotIn('secret', json.dumps(rows))

    def test_fixed_get_and_no_redirect_token_forwarding(self):
        seen = []
        class HA(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                seen.append((self.command, self.path, self.headers.get('Authorization')))
                if len(seen) == 1:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'[]')
                else:
                    self.send_response(302)
                    self.send_header('Location', '/unexpected')
                    self.end_headers()
        ha = ThreadingHTTPServer(('127.0.0.1', 0), HA)
        threading.Thread(target=ha.serve_forever, daemon=True).start()
        try:
            config = {'ha_url': 'http://127.0.0.1:'+str(ha.server_port), 'token': 'test-only'}
            result = server.fetch_states(config)
            self.assertIsNone(result['soc']['value'])
            with self.assertRaises(HTTPError): server.fetch_states(config)
            self.assertEqual(seen, [('GET', '/api/states', 'Bearer test-only')]*2)
        finally:
            ha.shutdown(); ha.server_close()

    def test_auth_whitelist_and_no_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {'salt': 'ab'*16, 'token': 'private-ha-token', 'ha_url': 'http://127.0.0.1'}
            config['password_hash'] = server.password_hash('test-password', config['salt'])
            monitor = server.Monitor(config, Path(tmp))
            http = ThreadingHTTPServer(('127.0.0.1', 0), server.handler_for(monitor))
            threading.Thread(target=http.serve_forever, daemon=True).start()
            origin = 'http://127.0.0.1:'+str(http.server_port)
            headers = {'Authorization': 'Basic '+base64.b64encode(b'fox:test-password').decode()}
            try:
                request_file = Path(tmp) / 'update-request'
                request_file.touch()
                action = Request(origin+'/api/update', headers=headers, method='POST')
                with self.assertRaises(HTTPError) as denied:
                    urlopen(action)
                self.assertEqual(denied.exception.code, 403)
                action.add_header('X-Fox-Update', 'check')
                with urlopen(action) as result:
                    self.assertEqual(result.status, 202)
                for endpoint in ['/api/update','/api/live', '/api/accounting','/api/strategy','/strategy','/exports','/api/exports']:
                    with self.assertRaises(HTTPError) as error: urlopen(origin+endpoint)
                    self.assertEqual(error.exception.code, 401)
                with urlopen(Request(origin+'/api/exports',headers=headers)) as response:
                    self.assertEqual(json.load(response)['rows'],[])
                with urlopen(Request(origin+'/exports',headers=headers)) as response:
                    self.assertIn(b'Grid export monitor',response.read())
                with urlopen(Request(origin+'/strategy',headers=headers)) as response:
                    self.assertIn(b'Battery strategy',response.read())
                with urlopen(Request(origin+'/api/strategy',headers=headers)) as response:
                    self.assertEqual(json.load(response)['scores'],[])
                self.assertFalse((Path(tmp)/'solar_forecasts.sqlite3').exists())
                with urlopen(Request(origin+'/api/accounting', headers=headers)) as response:
                    history = json.loads(response.read())
                    self.assertEqual(history['providerDays'], [])
                    self.assertEqual(history['streams']['gridImport'], [])
                    self.assertIsNone(history['batteryDemo']['lifetime']['netGbp'])
                    self.assertIsNone(history['batteryDemo']['verifiedSavingsGbp'])
                    self.assertNotIn('foxcloudSampleDays',history)
                    self.assertEqual(history['householdLearning']['eligibleIntervals'],0)
                    self.assertIsNone(history['householdLearning']['forecast'])
                with urlopen(Request(origin+'/api/live', headers=headers)) as response:
                    body = response.read()
                    self.assertFalse(json.loads(body)['connected'])
                    self.assertNotIn(b'private-ha-token', body)
                for path in ['/config.json', '/local-monitor/server.py', '/.git/config', '/api/services', '/../README.md']:
                    with self.assertRaises(HTTPError) as error: urlopen(Request(origin+path, headers=headers))
                    self.assertEqual(error.exception.code, 404)
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(origin+'/api/live', headers=headers, method='POST', data=b'{}'))
                self.assertEqual(error.exception.code, 501)
                with urlopen(Request(origin+'/monitor-ui.js', headers=headers)) as response:
                    self.assertIn(b'HomeClaw measured readings', response.read())
                with urlopen(Request(origin+'/sw.js', headers=headers)) as response:
                    self.assertEqual(response.read(), b'')
                with urlopen(Request(origin+'/', headers=headers)) as response:
                    self.assertIn(b'<script src="/monitor-ui.js"></script></body>', response.read())
            finally:
                http.shutdown(); http.server_close()


if __name__ == '__main__':
    unittest.main()
