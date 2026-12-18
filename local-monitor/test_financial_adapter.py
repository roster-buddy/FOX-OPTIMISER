from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import accounting
import credits
import energy_estimates
import financial_adapter as finance
import history
import server
from test_accounting import batch


def stamp(iso):
    return accounting.timestamp(iso)


def make_history(day, missing=None, missing_price=None, rate_in=.23, rate_out=.298):
    start=finance.boundary(day-timedelta(days=1))
    end=finance.boundary(day)
    result=dict(streams={'gridImport':[],'gridExport':[]},tariffs={'import':[],'export':[]})
    for slot in range(start,end,1800):
        for direction, key,rate in [('import','gridImport',rate_in),('export','gridExport',rate_out)]:
            if missing==(direction,slot):
                continue
            result['streams'][key].append(dict(start=slot*1000,end=(slot+1800)*1000,value=.1,measured=True,source='octopus'))
            if missing_price!=(direction,slot):
                result['tariffs'][direction].append(dict(start=slot*1000,end=(slot+1800)*1000,pence=rate*100,confirmed=True))
    return result


class FinanceTests(unittest.TestCase):
    def test_dst_and_zoneinfo_fallback(self):
        for tz in [finance.LONDON,None]:
            with patch.object(finance,'LONDON',tz):
                self.assertEqual(finance.boundary(date(2026,10,25))-finance.boundary(date(2026,10,24)),25*3600)
                self.assertEqual(finance.boundary(date(2027,3,28))-finance.boundary(date(2027,3,27)),23*3600)
                self.assertEqual(finance.london_date(stamp('2026-10-04T23:00:00Z')),date(2026,10,5))

    def test_gap_discount_negative_rates_and_12p_comparator(self):
        day=date(2026,11,28)
        start=finance.boundary(date(2026,11,27))
        end=finance.boundary(day)
        data=make_history(day,missing=('export',start))
        for row in data['tariffs']['import']:
            if row['start']==(start+1800*20)*1000:row['pence']=3.4965
        r=finance.report(data,end)['days'][-1]
        self.assertEqual(r['export']['intervals'],47)
        self.assertIsNone(r['export']['gbp'])
        self.assertIsNone(r['pnlGbp'])
        self.assertAlmostEqual(r['import']['gbp'],47*.1*.23+.1*.034965)
        data=make_history(day,rate_out=-.02)
        r=finance.report(data,end)['days'][-1]
        self.assertAlmostEqual(r['exportVs12pGbp'],4.8*(-.02-.12))
        self.assertAlmostEqual(r['pnlGbp'],4.8*(-.02-.23))
        self.assertEqual(finance.report(data,end)['lifetime']['pnlGbpDays'],1)

    def test_missing_prices_do_not_erase_measured_energy(self):
        day=date(2026,12,16)
        data=make_history(day,missing_price=('import',finance.boundary(date(2026,12,15))))
        r=finance.report(data,finance.boundary(day))['days'][-1]
        self.assertAlmostEqual(r['import']['kwh'],4.8)
        self.assertEqual(r['import']['pricedIntervals'],47)
        self.assertIsNone(r['import']['gbp'])
        self.assertIsNone(r['pnlGbp'])

    def test_credits_separate_and_idempotent(self):
        with sqlite3.connect(':memory:') as db:
            entry=dict(id='line-1',day='2026-12-16',kind='charge-pack',gbp=1.23)
            credits.save(db,[entry]);credits.save(db,[entry])
            with self.assertRaises(ValueError):credits.save(db,[dict(entry,day='2026-12-17')])
            info=accounting.read(db)
            self.assertEqual(info['billCredits'],[dict(day='2026-12-16',kind='charge-pack',gbp=1.23)])
            result=finance.report(info,finance.boundary(date(2026,12,16)))
            self.assertIsNone(result['lifetime']['pnlGbp'])
            self.assertAlmostEqual(result['credits']['gbp'],1.23)
            self.assertIsNone(result['battery']['verifiedSavingsGbp'])
            accounting.save(db,{},stamp('2028-12-16T00:00:00Z'))
            self.assertEqual(len(accounting.read(db)['billCredits']),1)

    def test_counter_resets_gaps_and_unknown_ev(self):
        def row(ts,value,ev=None):
            readings={k+'_energy':dict(unit='kWh',value=value) for k in energy_estimates.KEYS}
            readings['ev_energy_estimated']=dict(unit='kWh',value=ev)
            return ts,json.dumps(dict(connected=True,readings=readings))
        start=stamp('2026-12-16T10:00:00Z')
        rows=[row(start,1,5),row(start+60,2,5.2),row(start+120,0,0),
              row(start+800,5,2),row(start+860,6,None)]
        deltas=list(energy_estimates.reconcile(rows))
        self.assertEqual(len(deltas),2)
        self.assertTrue(all(not r['measured'] for r in deltas))
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE snapshots(time REAL,payload TEXT)')
            db.executemany('INSERT INTO snapshots VALUES (?,?)',rows)
            r=energy_estimates.overview(db,start)['days'][0]
            self.assertAlmostEqual(r['evEstimatedKwh'],.2)
            self.assertEqual(r['energy']['solar'],2)

    def test_recorder_get_is_limited_to_cost_sensors_and_redirects_not_followed(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.error import HTTPError
        from urllib.parse import urlsplit, parse_qs
        import threading
        seen=[]
        class HA(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                seen.append((self.command,self.path,self.headers.get('Authorization')))
                if len(seen)==1:
                    self.send_response(200);self.end_headers();self.wfile.write(b'[]')
                else:
                    self.send_response(302);self.send_header('Location','/api/services');self.end_headers()
        http=ThreadingHTTPServer(('127.0.0.1',0),HA)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            config={'ha_url':'http://127.0.0.1:'+str(http.server_port),'token':'test-only'}
            start=datetime(2026,12,16,tzinfo=timezone.utc)
            self.assertEqual(history.fetch(config,start,start+timedelta(days=1)),[])
            with self.assertRaises(HTTPError):history.fetch(config,start,start+timedelta(days=1))
            self.assertEqual(len(seen),2)
            for method,path,token in seen:
                self.assertEqual(method,'GET')
                self.assertTrue(urlsplit(path).path.startswith('/api/history/period/'))
                self.assertEqual(set(parse_qs(urlsplit(path).query)['filter_entity_id'][0].split(',')),
                                 {server.SENSORS[k] for k in history.KEYS})
                self.assertEqual(token,'Bearer test-only')
        finally:
            http.shutdown();http.server_close()

    def test_recorder_backfill_fills_only_and_preserves_snapshots(self):
        now=datetime(2026,12,18,tzinfo=timezone.utc)
        attributes=batch('2026-12-16',rate=.034965)
        entity=server.SENSORS['previous_import_cost']
        source=[[dict(entity_id=entity,last_updated='2026-12-17T00:05:00Z',attributes=attributes)]]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'db'
            with sqlite3.connect(path) as db:
                accounting.initialize(db)
                t=stamp('2026-12-16T00:00:00Z')
                db.execute('INSERT INTO meter_intervals VALUES (?,?,?,?,?)',('import',t,t+1800,.1,.23))
                db.execute('CREATE TABLE snapshots(time REAL,payload TEXT)')
                db.execute("INSERT INTO snapshots VALUES (1,'retained')")
            with patch.object(history,'fetch',return_value=source):
                self.assertEqual(history.recover({},path,now,days=2),1)
                self.assertEqual(history.recover({},path,now,days=2),1)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM meter_intervals').fetchone()[0],48)
                self.assertEqual(db.execute('SELECT rate FROM meter_intervals ORDER BY start LIMIT 1').fetchone()[0],.23)
                self.assertEqual(db.execute('SELECT payload FROM snapshots').fetchone()[0],'retained')
                accounting.save(db,{},stamp('2028-12-16T00:00:00Z'))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM meter_intervals').fetchone()[0],48)


if __name__=='__main__':
    unittest.main()
