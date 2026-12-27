"""Local telemetry bridge. Only GET /api/states is sent to Home Assistant."""
import base64
import hashlib
import hmac
import json
import math
import queue
import os
import re
from pathlib import Path
import sqlite3
import threading
import time
import accounting
import financial_adapter
import energy_estimates
import foxcloud_report
import foxcloud_sample_report
import battery_demo
import investment_recovery
import household_learning
import octopus_sessions
import smart_window
from tariff_policy import observed_charging_slots
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get('FOX_MONITOR_DATA', '/data'))
IMPORT = 'sensor.octopus_energy_electricity_25l3675750_2700009509108_'
EXPORT = 'sensor.octopus_energy_electricity_25l3675750_2700016058190_export_'
SENSORS = {
    'solar': 'sensor.foxess_solar_power',
    'load': 'sensor.foxess_load_power',
    'soc': 'sensor.foxess_bat_soc',
    'battery_residual_energy': 'sensor.foxess_residual_energy',
    'bat_temperature': 'sensor.foxess_bat_temperature',
    'ambient_temperature': 'sensor.foxess_ambient_temperature',
    'bat_soh': 'sensor.foxess_bat_soh',
    'inverter_bat_power': 'sensor.foxess_inverter_bat_power',
    'max_bat_charge_current': 'sensor.foxess_max_bat_charge_current',
    'max_bat_discharge_current': 'sensor.foxess_max_bat_discharge_current',
    'bat_minsoc': 'sensor.foxess_bat_minsoc',
    'bat_minsocongrid': 'sensor.foxess_bat_minsocongrid',
    'battery_throughput': 'sensor.foxess_energy_throughput',
    'charge': 'sensor.foxess_bat_charge_power',
    'discharge': 'sensor.foxess_bat_discharge_power',
    'import': 'sensor.foxess_grid_consumption_power',
    'export': 'sensor.foxess_feedin_power',
    'solar_energy': 'sensor.foxess_solar',
    'load_energy': 'sensor.foxess_load',
    'charge_energy': 'sensor.foxess_bat_charge',
    'discharge_energy': 'sensor.foxess_bat_discharge',
    'import_energy': 'sensor.foxess_grid_consumption',
    'export_energy': 'sensor.foxess_feedin',
    'import_rate': IMPORT + 'current_rate',
    'export_rate': EXPORT + 'current_rate',
    'standing_charge': IMPORT + 'current_standing_charge',
    'meter_import_total': IMPORT + 'current_total_consumption',
    'meter_export_total': IMPORT + 'current_total_export',
    'previous_import_energy': IMPORT + 'previous_accumulative_consumption',
    'previous_import_cost': IMPORT + 'previous_accumulative_cost',
    'previous_export_energy': EXPORT + 'previous_accumulative_consumption',
    'previous_export_income': EXPORT + 'previous_accumulative_cost',
    'ev_power': 'sensor.ohme_home_pro_power',
    'ev_energy_estimated': 'sensor.ohme_home_pro_ohme_ev_energy_estimated',
}
OHME_SLOTS = 'sensor.ohme_home_pro_charge_slots'
OHME_TEXT = {'ev_status':'sensor.ohme_home_pro_status','ev_charge_mode':'select.ohme_home_pro_charge_mode'}
SLOT_TIME = r'(?:[01][0-9]|2[0-3]):[0-5][0-9]'
SLOT_LIST = re.compile(SLOT_TIME + '-' + SLOT_TIME + r'(?:,\s*' + SLOT_TIME + '-' + SLOT_TIME + r')*')


def normalize(states):
    by_id = {s['entity_id']: s for s in states if isinstance(s, dict) and 'entity_id' in s}
    readings = {}
    for name, entity in SENSORS.items():
        s = by_id.get(entity, {})
        raw = s.get('state')
        try:
            value = float(raw)
            if not math.isfinite(value):
                value = None
        except (TypeError, ValueError):
            value = None
        readings[name] = dict(entity_id=entity, value=value,
                              unit=s.get('attributes', {}).get('unit_of_measurement'),
                              last_updated=s.get('last_updated'),
                              last_reported=s.get('last_reported'),
                              status='available' if value is not None else str(raw or 'missing'))
        if name == 'ev_energy_estimated':
            readings[name]['quality'] = 'estimated_from_power'
        if name in ('previous_import_cost', 'previous_export_income'):
            readings[name]['accounting'] = accounting.extract(s.get('attributes', {}))
    # Read the state only; never operate the charge-mode selector.
    for name, entity in OHME_TEXT.items():
        item = by_id.get(entity,{})
        raw = item.get('state')
        value = raw.strip().lower() if isinstance(raw,str) else None
        if not value or value in ('unknown','unavailable') or not re.fullmatch(r'[a-z0-9 _-]{1,48}',value):
            value = None
        readings[name] = dict(entity_id=entity,value=value,unit=None,
                              last_updated=item.get('last_updated'),last_reported=item.get('last_reported'),
                              status='available' if value is not None else 'unavailable')
    schedule = by_id.get(OHME_SLOTS, {})
    raw = schedule.get('state')
    slots = raw.strip() if isinstance(raw, str) and len(raw) <= 1000 else None
    if not slots or not SLOT_LIST.fullmatch(slots):
        slots = None
    readings['ev_charge_slots'] = dict(entity_id=OHME_SLOTS, value=slots, unit=None,
                                      last_updated=schedule.get('last_updated'),
                                      last_reported=schedule.get('last_reported'),
                                      status='available' if slots is not None else 'unavailable',
                                      quality='reported_times_without_dates')
    readings["_octopusSessions"] = octopus_sessions.normalize(states)
    return readings


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_states(config):
    # Fixed endpoint; no service calls, setting changes, or generic proxy.
    req = Request(config['ha_url'] + '/api/states',
                  headers={'Authorization': 'Bearer ' + config['token']})
    with build_opener(NoRedirect).open(req, timeout=20) as response:
        payload = response.read(4_000_001)
    if len(payload) > 4_000_000:
        raise ValueError('Response too large')
    states = json.loads(payload)
    if not isinstance(states, list):
        raise ValueError('Invalid state response')
    return normalize(states)


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 200_000).hex()


class Monitor:
    def __init__(self, config, data):
        self.config, self.data = config, data
        self.lock = threading.Lock()
        self.diagnostic_lock = threading.Lock()
        self.pending = queue.Queue(maxsize=120)
        self.worker = threading.Thread(target=self.process_pending, daemon=True)
        self.worker.start()
        self.accounting_cache = None
        self.accounting_refresh_lock = threading.Lock()
        self.diagnostics = None
        self.household_learning = None
        self.diagnostics_time = 0
        self.latest = {'connected': False, 'fetched_at': None, 'readings': {}, 'error': 'Starting'}
        with sqlite3.connect(data / 'readings.sqlite3') as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS snapshots (time REAL PRIMARY KEY, payload TEXT NOT NULL)')
            accounting.initialize(db)
            octopus_sessions.initialize(db)

    def cached_financial_history(self):
        cached = self.accounting_cache
        if cached and time.monotonic()-cached[0]<60:
            return cached[1]
        if not self.accounting_refresh_lock.acquire(blocking=False):
            if cached:
                return {**cached[1], 'cachedReport': True}
            raise RuntimeError('Accounting warming up')
        try:
            history = self.financial_history()
            if not history.get('reportFailures'):
                self.accounting_cache = (time.monotonic(), history)
            elif cached:
                return {**cached[1], 'cachedReport': True, 'reportFailures': history['reportFailures']}
            return history
        except Exception:
            if cached:
                return {**cached[1], 'cachedReport': True}
            raise
        finally:
            self.accounting_refresh_lock.release()

    def financial_history(self):
        # Avoid repeatedly scanning thousands of historical JSON snapshots when
        # multiple dashboard clients refresh. Raw snapshots remain untouched.
        now=time.time()
        failures = []
        def optional(name, build):
            try:
                result = build()
                json.dumps(result, allow_nan=False)
                return result
            except Exception as error:
                failures.append(name)
                print('Accounting report unavailable', name, type(error).__name__, flush=True)
                return None

        with self.diagnostic_lock:
            with sqlite3.connect(self.data / 'readings.sqlite3') as db:
                db.execute('BEGIN')
                history=accounting.read(db)
                ohme_evidence=observed_charging_slots(db)
                history['batteryDemo']=optional('Battery simulation', lambda: battery_demo.report(db,history,ohme_evidence))
                history['investmentRecovery']=optional('Battery recovery', lambda: investment_recovery.report(db,history,now,ohme_evidence))
                if self.diagnostics is None or now-self.diagnostics_time>=300:
                    self.diagnostics=optional("Energy diagnostics", lambda: energy_estimates.overview(db,now-7*86400))
                    try:
                        absences=household_learning.load_absences(self.data / 'household_absences.json')
                        self.household_learning=optional("Household forecast", lambda: household_learning.report(db,history,now,ohme_evidence,absences))
                    except (OSError, ValueError, TypeError):
                        # Do not invalidate the independent financial ledger or
                        # silently train on holidays when the local file is invalid.
                        self.household_learning={'error':'Household absence file or learning data invalid; profile unavailable.'}
                    self.diagnostics_time=now
        history['finance']=optional('Daily costs', lambda: financial_adapter.report(history,now))
        history['foxcloud']=optional('Fox daily totals', lambda: foxcloud_report.report(history,now))
        history['foxcloudSamples']=optional('Fox samples', lambda: foxcloud_sample_report.report(history))
        # Only daily aggregate diagnostics leave the local database.
        history.pop('foxcloudSampleDays',None)
        history['counterDiagnostics']=self.diagnostics
        history['householdLearning']=self.household_learning
        history['reportFailures']=failures
        return history

    def poll(self):
        while True:
            started = time.monotonic()
            self.poll_once()
            time.sleep(max(1, 60 - (time.monotonic() - started)))

    def poll_once(self):
        try:
            readings = dict(fetch_states(self.config))
            sessions = readings.pop('_octopusSessions',octopus_sessions.normalize([]))
            now = time.time()
            live = {key: {k:v for k,v in reading.items() if k != 'accounting'} for key,reading in readings.items()}
            result = dict(connected=True, fetched_at=now, readings=live, error=None)
            # Publish telemetry before accounting or simulation can delay it.
            with self.lock:
                self.latest = {**result, 'dynamicPreview': {'status': 'unavailable', 'reason': 'Refreshing simulation'}}
            try:
                self.pending.put_nowait((readings, sessions, now, result))
            except queue.Full:
                print('Telemetry storage backlog full; snapshot not queued', flush=True)
        except Exception as exc:
            error = 'Authentication rejected' if isinstance(exc, HTTPError) and exc.code in (401, 403) else 'Home Assistant read failed'
            print('Telemetry read failed', type(exc).__name__, flush=True)
            with self.lock:
                self.latest = {**self.latest, 'connected': False, 'error': error}

    def process_pending(self):
        while True:
            readings, sessions, now, result = self.pending.get()
            try:
                self.process_snapshot(readings, sessions, now, result)
            except Exception as exc:
                print('Telemetry storage or accounting failed', type(exc).__name__, flush=True)
            finally:
                self.pending.task_done()

    def process_snapshot(self, readings, sessions, now, result):
        with sqlite3.connect(self.data / 'readings.sqlite3', timeout=30) as db:
            db.execute('INSERT INTO snapshots VALUES (?, ?)', (now, json.dumps(result)))
            db.execute('DELETE FROM snapshots WHERE time < ?', (now - 400 * 86400,))
            accounting.save(db, readings, now)
            # Store these separately, not in every minute's telemetry or
            # in the financial credit ledger.
            result['octopusSessions']=octopus_sessions.retain(db,sessions,now)
            result['smartChargeWindow']=smart_window.report(db,now)
        # Planning failure must never interrupt telemetry or supplier sync.
        try:
            from dynamic_plan import update
            result['dynamicPreview'] = update(self.data,result,now)
        except Exception as exc:
            result['dynamicPreview'] = dict(status='unavailable',reason=type(exc).__name__)
        with self.lock:
            if self.latest.get('fetched_at') == now and self.latest.get('connected'):
                self.latest = result


def handler_for(monitor):
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def send_payload(self, payload, content_type, status=200):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            try:
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                # A browser may cancel a request while navigating or refreshing.
                return

        def authorized(self):
            try:
                scheme, encoded = self.headers.get('Authorization', '').split(' ', 1)
                username, password = base64.b64decode(encoded, validate=True).decode().split(':', 1)
                return (scheme == 'Basic' and username == 'fox' and
                        hmac.compare_digest(password_hash(password, monitor.config['salt']), monitor.config['password_hash']))
            except (ValueError, UnicodeError):
                return False

        def do_POST(self):
            if self.path != '/api/update':
                return self.send_error(501)
            if not self.authorized() or self.headers.get('X-Fox-Update') != 'check':
                return self.send_error(403)
            request = monitor.data / 'update-request'
            if not request.is_file() or request.is_symlink():
                return self.send_error(409)
            try:
                request.touch()
                self.send_payload(b'{}', 'application/json', 202)
            except OSError:
                self.send_error(503)

        def do_GET(self):
            if not self.authorized():
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="Fox local monitor", charset="UTF-8"')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            path = urlsplit(self.path).path
            if path == '/api/update':
                try:
                    sha, stamp, message = (ROOT / '.fox-update-status').read_text().strip().split(' ', 2)
                    info = dict(version=sha[:7], checked=int(stamp), message=message)
                except (OSError, ValueError):
                    info = {}
                return self.send_payload(json.dumps(info).encode(), 'application/json')
            if path == '/exports':
                page = Path(__file__).with_name('export_watch.html')
                self.send_payload(page.read_bytes(), 'text/html; charset=utf-8')
                return
            if path == '/api/exports':
                import export_watch
                try:
                    data = export_watch.view(monitor.data,time.time())
                    self.send_payload(json.dumps(data,allow_nan=False).encode(), 'application/json')
                except (sqlite3.Error, ValueError):
                    self.send_payload(b'{}', 'application/json',503)
                return
            if path == '/strategy':
                page = Path(__file__).with_name('strategy.html')
                self.send_payload(page.read_bytes(), 'text/html; charset=utf-8')
                return
            if path == '/api/strategy':
                import strategy_view
                try:
                    data = strategy_view.view(monitor.data, time.time())
                    self.send_payload(json.dumps(data,allow_nan=False).encode(), 'application/json')
                except (sqlite3.Error, ValueError, TypeError, OSError):
                    self.send_payload(b'{}', 'application/json', 503)
                return
            if path == '/api/live':
                with monitor.lock:
                    payload = json.dumps(monitor.latest).encode()
                self.send_payload(payload, 'application/json')
                return
            if path == '/api/accounting':
                try:
                    payload = json.dumps(monitor.cached_financial_history(),allow_nan=False).encode()
                except Exception as error:
                    print('Accounting unavailable', type(error).__name__, flush=True)
                    self.send_payload(b'{"error":"Accounting unavailable"}', 'application/json', 503)
                    return
                self.send_payload(payload, 'application/json')
                return
            if path == '/sw.js':
                self.send_payload(b'', 'application/javascript')
                return
            # No directory listing, source/config files, credentials, or symlinks.
            name = 'index.html' if path == '/' else path.lstrip('/')
            if '/' in name or name.startswith('.') or Path(name).suffix not in {'.html', '.js', '.css', '.svg', '.webmanifest'}:
                self.send_error(404)
                return
            file = ROOT / name
            if file.is_symlink() or not file.is_file():
                self.send_error(404)
                return
            payload = file.read_bytes()
            if file.suffix == '.html':
                payload = payload.replace(b'</header>', b'</header><a href="/strategy" style="display:block;padding:12px 16px;background:#123f39;color:#d4ffe9;border-radius:12px;text-decoration:none;font-weight:600">Battery strategy &nbsp; &rarr;</a><a href="/exports" style="display:block;padding:14px 16px;margin:10px 0;background:#203854;color:#eef5ff;border-radius:12px;text-decoration:none;font-weight:600">Grid export monitor &nbsp; &rarr;</a>', 1)
                payload = payload.replace(b'</body>', b'<script src="/fox-updates.js"></script><script src="/monitor-ui.js"></script></body>' )
            self.send_payload(payload, self.guess_type(str(file)))

        def do_HEAD(self):
            self.send_error(405)

    return Handler


def main():
    os.umask(0o077)
    config = json.loads((DATA / 'config.json').read_text())
    monitor = Monitor(config, DATA)
    threading.Thread(target=monitor.poll, daemon=True).start()
    # This service is for a trusted home LAN; never port-forward it.
    ThreadingHTTPServer(('0.0.0.0', 8099), handler_for(monitor)).serve_forever()


if __name__ == '__main__':
    main()
