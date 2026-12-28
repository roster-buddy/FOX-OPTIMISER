from datetime import datetime
import json
import sqlite3
import unittest

import dynamic_plan as d
import vpp_comparison as v


class DynamicTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,12,27,12,28,tzinfo=d.UK)
        self.ts = self.now.timestamp()
        self.slot = int(self.ts//1800)*1800
        self.day = str(self.now.date())
        self.times = list(d.slots(self.now.date()))
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE latest(day TEXT, detail TEXT)')
        self.db.execute('CREATE TABLE demand_latest(day TEXT, detail TEXT)')
        self.solar = dict(day=self.day,issued=self.now.isoformat(),halfHours={str(t):0 for t in self.times})
        self.load = dict(day=self.day,status='complete',intervals=[dict(start=t,loadKwh=.15) for t in self.times])
        self.db.execute('INSERT INTO latest VALUES (?,?)',(self.day,json.dumps(self.solar)))
        self.db.execute('INSERT INTO demand_latest VALUES (?,?)',(self.day,json.dumps(self.load)))
        def sensor(value,unit):
            return dict(status='available',unit=unit,value=value,last_reported=self.now.isoformat())
        self.r = dict(soc=sensor(70,'%'),load=sensor(.3,'kW'),ev_power=sensor(0,'W'),
                      ev_status=sensor('unplugged',''),import_rate=sensor(.22,'GBP/kWh'))
        self.payload = dict(connected=True,readings=self.r)
        self.plan = dict(day=self.day,issued='2026-12-26T23:00:00+00:00',
                         importP=3.3,fixedP=12,blocked=[],bufferPct=10,agilePrices={},
                         household=dict(trajectory=[dict(start=self.times[11])]),
                         fixed=dict(status='modelled',targetPct=100,sales=[]))
    def preview(self):
        return d.refresh(self.db,self.payload,self.ts)

    def test_lower_soc_and_heavy_load_reduce_export(self):
        before = self.preview()['fixedRemainingExportKwh']
        self.r['load']['value']=2
        self.assertLess(self.preview()['fixedRemainingExportKwh'],before)
        self.r['soc']['value']=10
        self.assertEqual(self.preview()['fixedRemainingExportKwh'],0)

    def test_sun_and_reserve(self):
        rates = {str(self.slot):20}
        def sale(net):
            return d.schedule(3,dict(rows=[[self.slot,net,False,1]]),rates).get(self.slot,0)
        self.assertLess(sale(.8),sale(.2))
        self.assertAlmostEqual(sale(0),.95)
        self.assertFalse(d.schedule(10,dict(rows=[[self.slot,0,True,1]]),rates))

    def test_ev_rate_and_session_events(self):
        self.assertFalse(self.preview()['holdNow'])
        self.r['ev_power']['value']=7000
        self.assertTrue(self.preview()['holdNow'])
        self.r['ev_power']['value']=0
        self.r['import_rate']['value']=.033
        self.assertTrue(self.preview()['reviewCharging'])
        self.r['import_rate']['value']=.22
        event=dict(kind='happyHour',status='available',start=self.ts*1000,end=(self.ts+600)*1000)
        self.payload['octopusSessions']=dict(events=[event])
        self.assertFalse(self.preview()['holdNow'])
        event['status']='joined'
        self.assertTrue(self.preview()['holdNow'])

    def test_frozen_independent_and_causal(self):
        v.freeze(self.db,self.plan,datetime.fromisoformat(self.plan['issued']))
        self.preview()
        t,raw=self.db.execute('SELECT start,detail FROM dynamic_inputs').fetchone()
        self.assertLess(json.loads(raw)['asOf'],t)
        self.assertEqual(json.loads(self.db.execute('SELECT plan FROM strategy_history').fetchone()[0]),self.plan)
        rows=[dict(t=t,net=0,ev=False,price=.2,revenue=0,homeCost=0)]
        with self.assertRaises(v.Pending):
            v.replay(rows,8,8,self.plan,'fixed',0,{})
        with self.assertRaises(v.Pending):
            v.replay(rows,8,8,self.plan,'fixed',0,{t:dict(asOf=t+1)})
        outcome=v.replay(rows,8,8,self.plan,'fixed',0,{t:json.loads(raw)})
        self.assertIn('deltaBeforeCreditsGbp',outcome)

    def test_older_percentage_requires_recent_inverter_and_monitor(self):
        def ago(seconds):
            return datetime.fromtimestamp(self.ts-seconds,d.UK).isoformat()
        self.payload['fetched_at']=self.ts
        self.r['soc'].update(value=75,last_reported=ago(2160))
        self.r['inverter_bat_power']=dict(value=-.17,unit='kW',status='available',last_reported=ago(300))
        result=self.preview()
        self.assertTrue(result['assumedSoc'])
        self.assertEqual(result['socPct'],75)
        self.assertEqual(self.r['soc']['last_reported'],ago(2160))
        self.r['inverter_bat_power']['last_reported']=ago(421)
        self.assertEqual(self.preview()['status'],'SOC unavailable')
        self.r['inverter_bat_power']['last_reported']=ago(60)
        self.payload['fetched_at']=self.ts-121
        self.assertEqual(self.preview()['status'],'SOC unavailable')
        self.payload['fetched_at']=self.ts
        self.r['soc']['last_reported']=ago(3601)
        self.assertEqual(self.preview()['status'],'SOC unavailable')

    def test_stale_soc(self):
        self.r['soc']['last_reported']='2026-12-26T12:00:00Z'
        self.assertEqual(self.preview()['status'],'SOC unavailable')

    def test_lower_solar_and_captured_comparison(self):
        t = self.slot
        self.solar['halfHours'][str(t+1800)]=.15
        def energy():
            inputs = d.inputs(self.payload,self.ts,self.load,self.solar,t+1800,set(),10,3.3)
            rates = {str(stamp):12 for stamp, *_ in inputs['rows']}
            return sum(d.schedule(7,inputs,rates).values())
        better = energy()
        self.solar['halfHours'][str(t+1800)]=0
        self.assertLess(energy(),better)

    def test_replay_uses_modelled_charge(self):
        times=self.times[11:47]
        rows=[dict(t=t,net=0,ev=False,price=.2,revenue=0,homeCost=0) for t in times]
        inputs={t:dict(asOf=t-60,rows=[[s,0,False,1] for s in times if s>=t]) for t in times}
        static=v.replay(rows,6,6,self.plan,'fixed',0)
        dynamic=v.replay(rows,6,6,self.plan,'fixed',0,inputs)
        self.assertEqual(static['exportKwh'],0)
        self.assertAlmostEqual(dynamic['exportKwh'],5.5*.95)
        self.assertGreaterEqual(dynamic['at19Kwh'],2)
        self.assertAlmostEqual(dynamic['closingKwh'],.5)

    def test_unplugged_last_report_and_stale_charge_zero(self):
        def reading(value, age, unit='kW'):
            return dict(status='available',value=value,unit=unit,
                        last_reported=datetime.fromtimestamp(self.ts-age,d.UK).isoformat())
        self.r.update(ev_status=reading('unplugged',29539,None),ev_power=reading(0,29539),
                      ev_charge_mode=dict(status='unavailable'),load=reading(.315,395),
                      charge=reading(0,17232),discharge=reading(.301,395),
                      export=reading(.021,395),soc=reading(74,395,'%'))
        self.r['import']=reading(0,995)
        v.freeze(self.db,self.plan,datetime.fromisoformat(self.plan['issued']))
        r=self.preview()
        self.assertEqual(r['evLastUnpluggedAgeSeconds'],29539)
        self.assertTrue(r['holdNow'])
        self.assertFalse(r['ifStillUnpluggedHoldNow'])
        self.assertAlmostEqual(r['solarProxyKw'],.035)
        self.assertTrue(r['chargeZeroInferred'])
        raw=self.db.execute('SELECT detail FROM dynamic_inputs').fetchone()[0]
        self.assertTrue(json.loads(raw)['rows'][0][2])
        self.r['ev_power']['value']=2
        self.assertNotIn('ifStillUnpluggedHoldNow',self.preview())
        self.r['ev_power']=reading(0,29539)
        self.r['ev_status']['status']='unavailable'
        self.assertNotIn('ifStillUnpluggedHoldNow',self.preview())
        self.r['charge']['value']=1
        self.assertIsNone(self.preview()['solarProxyKw'])
        self.r['charge']['value']=0
        self.r['discharge']['value']=0
        self.assertIsNone(self.preview()['solarProxyKw'])

class OhmePreviewTests(unittest.TestCase):
    setUp = DynamicTests.setUp
    preview = DynamicTests.preview

    def test_elapsed_slot_does_not_block_rest_of_half_hour(self):
        self.r['ev_charge_slots'] = dict(value='12:00-12:28, 23:30-05:26')
        result = self.preview()
        self.assertFalse(result['ohmeSlotNow'])
        self.assertFalse(result['holdNow'])
        del self.r['ev_status']
        del self.r['ev_power']
        self.assertTrue(self.preview()['holdNow'])

    def test_upcoming_slot_stays_protected(self):
        self.r['ev_charge_slots'] = dict(value='12:00-12:02, 12:29-13:00')
        result = self.preview()
        self.assertFalse(result['ohmeSlotNow'])
        self.assertTrue(result['ohmeSlotUpcoming'])
        self.assertTrue(result['holdNow'])

    def test_overnight_boundary(self):
        from export_demo import blocked_times
        start = self.times[10]
        blocked = blocked_times(self.times, '23:30-05:26', now=start+26*60)
        self.assertNotIn(start, blocked)
        self.assertIn(self.times[-1], blocked)
        self.assertIn(start, blocked_times(self.times, '23:30-05:26', now=start+26*60-1))

    def test_unchanged_unplugged_is_preview_only(self):
        self.payload['fetched_at']=self.ts
        for key,age in [('ev_status',218),('ev_power',281)]:
            self.r[key]['last_reported']=datetime.fromtimestamp(self.ts-age*60,d.UK).isoformat()
        self.r['ev_charge_mode']=dict(status='unavailable')
        self.r['ev_charge_slots']=dict(status='unavailable')
        v.freeze(self.db,self.plan,datetime.fromisoformat(self.plan['issued']))
        result=self.preview()
        self.assertTrue(result['evAssumedUnplugged'])
        self.assertFalse(result['holdNow'] or result['evPrecaution'])
        self.assertEqual(d.classify(self.payload,self.ts)[0],'unknown')
        raw=self.db.execute('SELECT detail FROM dynamic_inputs').fetchone()[0]
        self.assertTrue(json.loads(raw)['rows'][0][2])
        self.r['ev_charge_slots']=dict(value='12:15-12:30',status='available')
        self.assertTrue(self.preview()['holdNow'])
        del self.r['ev_charge_slots']
        for key,field,value in [('ev_power','value',1),('ev_power','value',False),
                                ('ev_power','status','unavailable'),('ev_status','value','plugged_in'),
                                ('ev_status','last_reported',datetime.fromtimestamp(self.ts-90000,d.UK).isoformat())]:
            old=self.r[key][field]
            self.r[key][field]=value
            self.assertTrue(self.preview()['holdNow'])
            self.r[key][field]=old
        self.payload['fetched_at']=self.ts-121
        self.assertTrue(self.preview()['holdNow'])

    def test_protected_load(self):
        self.r['ev_charge_slots'] = dict(value='12:15-12:30')
        before = self.preview()
        self.r['load']['value'] = 7
        after = self.preview()
        self.assertTrue(after['ohmeSlotNow'] and after['holdNow'])
        self.assertEqual(before['homeKwh'],after['homeKwh'])
        self.assertNotIn(self.slot,after['fixedSales'])
