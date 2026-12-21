from datetime import datetime, timezone
import json
import sqlite3
import unittest
import octopus_sessions as s

STAMP='2026-12-20T10:00:00Z'
def sensor(suffix,attrs=None,state=STAMP,account='example'):
    return {'entity_id':'event.octopus_energy_'+account+'_octoplus_'+suffix,
            'state':state,'attributes':attrs or {},'last_updated':STAMP}
def row(start='2026-12-19T17:00:00Z',end='2026-12-19T18:00:00Z',**kw):
    return dict(start=start,end=end,id='private',code='private',**kw)

class Sessions(unittest.TestCase):
    def test_sources_and_provenance(self):
        p=s.normalize([sensor('power_down_events',{'joined_events':[row(rewarded_octopoints=24)],'available_events':[row()]}),
                       sensor('power_up_events',{'events':[row()],'available_events':[row(token_cost=2,availability='LOW')]}),
                       sensor('weekend_happy_hour_tokens',state='11')])
        self.assertEqual(p['tokens'],11)
        self.assertEqual([e['status'] for e in p['events']],['joined','available'])
        self.assertEqual(p['events'][0]['rewardedOctopoints'],24)
        self.assertEqual(p['events'][1]['tokenCost'],2)
        self.assertNotIn('private',json.dumps(p))
        self.assertEqual(p['events'][1]['kind'],'powerUpOrHappyHour')
    def test_generic_events_not_bookings_and_invalid_rows(self):
        p=s.normalize([sensor('power_up_events',{'events':[row(),row(start='bad'),row(end='2026-12-19T18:00:00'),row(end='2026-12-18T18:00:00Z')]})])
        self.assertEqual(len(p['events']),1)
        self.assertEqual(p['events'][0]['status'],'reported')
        self.assertIsNone(p['tokens'])
        self.assertIsNone(p['powerDownUpdatedAt'])
        self.assertEqual(s.normalize([sensor('weekend_happy_hour_tokens',state='0')])['tokens'],0)
        self.assertTrue(s.normalize([sensor('weekend_happy_hour_tokens',state='0'),sensor('power_up_events',account='other')])['multipleAccounts'])
    def test_history_stays_in_local_account_and_offers_expire(self):
        db=sqlite3.connect(':memory:');s.initialize(db)
        now=datetime(2026,12,20,tzinfo=timezone.utc).timestamp()
        p=s.normalize([sensor('power_down_events',{'joined_events':[row()],'available_events':[row(start='2026-12-18T17:00:00Z',end='2026-12-18T18:00:00Z'),row(start='2026-12-21T17:00:00Z',end='2026-12-21T18:00:00Z')]})])
        live=s.retain(db,p,now)
        self.assertEqual(len(live['events']),2)
        self.assertNotIn('_accountScope',live)
        self.assertEqual(db.execute('SELECT count(*) FROM octopus_session_history').fetchone()[0],1)
        next_p=s.normalize([sensor('power_down_events',{'joined_events':[]})])
        self.assertTrue(s.retain(db,next_p,now)['events'][0]['archived'])
        other=s.normalize([sensor('power_down_events',{'joined_events':[]},account='other')])
        self.assertEqual(s.retain(db,other,now)['events'],[])
