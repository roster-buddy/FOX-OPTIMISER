from collections import Counter
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import accounting
import financial_adapter as finance
import kraken_costs as kraken
import kraken_rewards
import statements
import credits


def node(start,home='0.100',ev='0',home_cost='0.333',ev_cost='0'):
    def stat(label,kind,value,pence):
        return dict(label=label,type=kind,value=value,
                    costInclTax=dict(costCurrency='GBP',estimatedAmount=pence))
    end=start+1800
    total=str(float(home)+float(ev))
    return dict(startAt=kraken.iso(start),endAt=kraken.iso(end),value=total,unit='kwh',
                metaData=dict(statistics=[
                 stat('Home Standard Rate','CONSUMPTION_COST','0','0'),
                 stat('Home Low Rate','CONSUMPTION_COST',home,home_cost),
                 stat('EV Low Rate','CONSUMPTION_COST',ev,ev_cost),
                 stat('EV Standard Rate','CONSUMPTION_COST','0','0'),
                 stat('Standing charge','STANDING_CHARGE_COST',None,'1.0255')]))


class KrakenTests(unittest.TestCase):
    def test_exact_provider_example_minor_units_and_categories(self):
        row=kraken.parse_node(node(finance.civil_start(date(2026,11,1))))
        self.assertAlmostEqual(row[2],.1)
        self.assertAlmostEqual(row[4],.00333) # 0.333p, not £0.333
        self.assertAlmostEqual(row[-1],.010255)
        for change in [
            lambda n:n['metaData']['statistics'][0].update(value='1'),
            lambda n:n['metaData']['statistics'][1].update(label='uncategorised'),
            lambda n:n['metaData']['statistics'][1]['costInclTax'].update(costCurrency='USD'),
            lambda n:n['metaData']['statistics'][1].pop('costInclTax'),
            lambda n:n['metaData']['statistics'].append(n['metaData']['statistics'][1]),
            lambda n:n.update(value='NaN'),
            lambda n:n.update(endAt=kraken.iso(row[0]+1801)),
        ]:
            n=node(row[0]);change(n)
            with self.assertRaises(ValueError):kraken.parse_node(n)

    def test_sparse_supplier_categories_reconcile_without_guessing_prices(self):
        s=finance.civil_start(date(2026,11,1))
        n=node(s,home='0.125',home_cost='2.75')
        stats=n['metaData']['statistics']
        # Supplier response shape: no Home Low category during standard rate.
        stats[0].update(value='0.125',costInclTax=dict(costCurrency='GBP',estimatedAmount='2.75'))
        stats.pop(1)
        row=kraken.parse_node(n)
        self.assertEqual(row[2],.125)
        self.assertEqual(row[3:5],(0.,0.))
        self.assertEqual(row[5:7],(.125,.0275))
        self.assertAlmostEqual(row[-1],.010255)
        # Unknown category, absent positive energy, explicit missing cost,
        # or missing all consumption statistics never become zero-priced.
        for change in [
            lambda n:n['metaData']['statistics'][0].update(value='0.124'),
            lambda n:n['metaData']['statistics'][0].update(label='Unknown Rate'),
            lambda n:n['metaData']['statistics'][0].update(costInclTax=None),
            lambda n:n['metaData']['statistics'].pop(0),
        ]:
            clone=json.loads(json.dumps(n))
            change(clone)
            with self.assertRaises(ValueError):
                kraken.parse_node(clone)
        zero=node(s,home='0',home_cost='0')
        zero['metaData']['statistics']=zero['metaData']['statistics'][-1:]
        with self.assertRaises(ValueError):
            kraken.parse_node(zero)

    def test_pagination_and_out_of_range(self):
        s=finance.civil_start(date(2026,11,1))
        def response(nodes,next_cursor=None):
            return dict(account=dict(properties=[dict(measurements=dict(
                edges=[dict(node=n) for n in nodes],
                pageInfo=dict(hasNextPage=bool(next_cursor),endCursor=next_cursor)))]))
        with patch.object(kraken,'request',side_effect=[response([node(s)],'page2'),response([node(s+1800),node(s+3600)])]) as p:
            self.assertEqual(len(kraken.fetch_range('dummy','dummy','dummy',s,s+3600)),2)
            self.assertEqual(p.call_args_list[1].args[1]['cursor'],'page2')
        sparse_error=node(s+1800)
        sparse_error['metaData']['statistics'].pop(1)
        diagnostics=Counter()
        with patch.object(kraken,'request',return_value=response([node(s),sparse_error])):
            self.assertEqual(len(kraken.fetch_range('dummy','dummy','dummy',s,s+3600,diagnostics)),1)
            self.assertEqual(diagnostics,{'energy split mismatch':1})
        with patch.object(kraken,'request',side_effect=[response([node(s)],'page2'),response([node(s,home='0.2')])]):
            with self.assertRaises(ValueError):kraken.fetch_range('dummy','dummy','dummy',s,s+3600)

    def test_import_preserves_verified_price_and_detects_corrections(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'db'
            s=finance.civil_start(date(2026,11,1))
            with sqlite3.connect(path) as db:
                accounting.initialize(db)
                db.execute('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',('import',s,s+1800,.1))
                db.execute('INSERT INTO meter_intervals VALUES (?,?,?,?,?)',('import',s,s+1800,.1,.0333))
                db.execute('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',('import',s+1800,s+3600,.2))
            rows={s:kraken.parse_node(node(s)),s+1800:kraken.parse_node(node(s+1800))}
            with patch.object(kraken,'request',return_value={'obtainKrakenToken':{'token':'test'}}),patch.object(kraken,'fetch_range',return_value=rows):
                self.assertEqual(kraken.run({'api_key':'private','account_id':'private'},path),1)
                self.assertEqual(kraken.run({'api_key':'private','account_id':'private'},path),1)
            with sqlite3.connect(path) as db:
                data=accounting.read(db)
                self.assertEqual(len(data['supplierEstimates']),1)
                self.assertFalse(data['supplierEstimates'][0]['confirmed'])
                self.assertAlmostEqual(data['tariffs']['import'][0]['pence'],3.33)
                db.execute("UPDATE raw_meter_intervals SET energy=.101 WHERE direction='import' AND start=?",(s,))
                self.assertEqual(accounting.read(db)['supplierEstimates'],[])

    def test_finance_estimated_categories_rewards_and_billed_comparison(self):
        day=date(2026,11,1)
        start=finance.boundary(day-timedelta(days=1))
        end=finance.civil_start(day+timedelta(days=1))
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            for s in range(start,end,1800):
                db.execute('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',('import',s,s+1800,.15))
                db.execute('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',('export',s,s+1800,.1))
                n=node(s,home='.1',ev='.05',home_cost='.333',ev_cost='.1665')
                if (s//1800)%2:
                    # Standard-rate intervals omit Home Low. Retain exact supplier
                    # cost/energy, not a hypothetical tariff substitution.
                    stats=n['metaData']['statistics']
                    stats[0].update(value='.1',costInclTax=dict(costCurrency='GBP',estimatedAmount='.333'))
                    stats.pop(1)
                db.execute('INSERT INTO kraken_import_estimates VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (*kraken.parse_node(n),0))
            db.execute('INSERT INTO historical_export_rates VALUES (?,?,?)',(start,end,.12))
            credits.save(db,[dict(id='fixture',day=day.isoformat(),kind='charge-pack',gbp=.81)])
            bill=dict(id='test-bill',startDay=day.isoformat(),endDay=(day+timedelta(days=1)).isoformat(),
                      importKwh=7.2,importGbp=.24,exportKwh=4.8,exportGbp=.58,standingGbp=.49)
            statements.save(db,[bill]);statements.save(db,[bill])
            r=finance.report(accounting.read(db),end)
            d=r['days'][-1]
            self.assertEqual(d['day'],day.isoformat())
            self.assertIsNone(d['pnlGbp']) # estimate does not populate verified ledger
            self.assertAlmostEqual(d['supplierEstimate']['homeKwh'],4.8)
            self.assertAlmostEqual(d['supplierEstimate']['evKwh'],2.4)
            self.assertAlmostEqual(d['supplierEstimate']['gbp'],.23976)
            self.assertAlmostEqual(d['netEnergyWithKnownCreditsGbp'],.576-.23976+.81)
            self.assertAlmostEqual(d['netWithStandingAndCreditsGbp'],.576-.23976+.81-.49224)
            self.assertTrue(r['statements'][0]['aggregateMatches'])
            self.assertIsNone(r['battery']['verifiedSavingsGbp'])
            self.assertAlmostEqual(r['lifetime']['creditsIncludedInNetWithStandingGbp'],.81)
            # Posted points affect net before and after statement issuance, once.
            kraken_rewards.save(db,[('points',day.isoformat(),'octopoints',218,'pending')])
            r=finance.report(accounting.read(db),end)
            self.assertIsNone(r['lifetime']['pendingAccountCreditGbp'])
            self.assertAlmostEqual(r['lifetime']['octopointsCreditGbp'],2.18)
            self.assertAlmostEqual(r['days'][-1]['netWithStandingAndCreditsGbp'],.576-.23976+.81+2.18-.49224)
            kraken_rewards.save(db,[('points',day.isoformat(),'octopoints',218,'issued')])
            r=finance.report(accounting.read(db),end)
            self.assertAlmostEqual(r['lifetime']['octopointsCreditGbp'],2.18)
            self.assertAlmostEqual(r['days'][-1]['netWithStandingAndCreditsGbp'],.576-.23976+.81+2.18-.49224)
            kraken_rewards.save(db,[('points',day.isoformat(),'octopoints',218,'excluded')])
            # A correction or missing export removes matched net, not the credit.
            db.execute("DELETE FROM raw_meter_intervals WHERE direction='export' AND start=?",(start,))
            r=finance.report(accounting.read(db),end)
            self.assertIsNone(r['days'][-1]['netWithStandingAndCreditsGbp'])
            self.assertAlmostEqual(r['lifetime']['chargePackCreditGbp'],.81)
            self.assertEqual(r['lifetime']['creditsIncludedInNetWithStandingGbp'],0)
            self.assertAlmostEqual(r['lifetime']['creditsOutsideNetWithStandingGbp'],.81)


    def test_finalised_rewards_are_not_double_counted_or_projected(self):
        def tx(ident,day,amount,**extra):
            return dict(__typename='Credit',id=ident,postedDate=day,title='Charge Pack reward',
                        amount=amount,isIssued=True,isReversed=False,isHeld=False,**extra)
        d='2026-11-01'
        entries=[tx('a',d,81),tx('b',d,81),tx('c','2026-11-02',-42)]
        reversed_tx=tx('d','2026-11-03',52)
        reversed_tx['isReversed']=True
        other=tx('e','2026-11-04',100)
        other['title']='Weekend Happy Hour'
        response=dict(account=dict(transactions=dict(edges=[dict(node=x) for x in
                      [*entries,reversed_tx,other]],pageInfo=dict(hasNextPage=False,endCursor=None))))
        with patch.object(kraken,'request',return_value=response):
            rows=kraken_rewards.read_transactions(kraken.request,'token','account','2026-10-05')
        self.assertEqual(len(rows),5)
        with sqlite3.connect(':memory:') as db:
            credits.save(db,[dict(id='manual-a',day=d,kind='charge-pack',gbp=.81),
                             dict(id='manual-b',day='2026-11-02',kind='charge-pack',gbp=.42)])
            kraken_rewards.save(db,rows);kraken_rewards.save(db,rows)
            result=accounting.read(db)
            self.assertAlmostEqual(sum(c['gbp'] for c in result['billCredits']),3.04)
            self.assertEqual(result['creditConflicts'],[])
            # Conflicting API evidence does not get added to the statement sum.
            kraken_rewards.save(db,[('c','2026-11-02',44,1)])
            result=accounting.read(db)
            self.assertAlmostEqual(sum(c['gbp'] for c in result['billCredits']),3.04)
            self.assertEqual(result['creditConflicts'][0]['day'],'2026-11-02')
            r=finance.report(result,finance.civil_start(date(2026,12,1)))
            self.assertAlmostEqual(r['lifetime']['chargePackCreditGbp'],2.04)
            self.assertEqual(r['lifetime']['weekendHappyHourCreditGbp'],1)
            self.assertIsNone(r['days'][-1]['chargePackCreditGbp'])

    def test_posted_credits_status_and_snapshot(self):
        def tx(ident,title,amount,**extra):
            r=dict(__typename='Credit',id=ident,postedDate='2026-12-03',title=title,
                   amount=amount,isIssued=False,isReversed=False,isHeld=False)
            r.update(extra)
            return r
        entries=[tx('pack1','Charge Pack reward',77),tx('pack2','Charge Pack reward',77),
                 tx('points','Points redeemed for account credit',218),
                 tx('held','Charge Pack reward',99,isHeld=True),
                 tx('reversed','Charge Pack reward',99,isReversed=True),
                 tx('gesture','Customer service gesture',3000),
                 tx('happy','Weekend Happy Hour',149)]
        def response(items):
            return dict(account=dict(transactions=dict(edges=[dict(node=x) for x in items],
                        pageInfo=dict(hasNextPage=False,endCursor=None))))
        def read(items):
            with patch.object(kraken,'request',return_value=response(items)):
                return kraken_rewards.read_transactions(kraken.request,'token','account','2026-10-05')
        with sqlite3.connect(':memory:') as db:
            rows=read(entries)
            self.assertEqual(len(rows),6)
            kraken_rewards.save(db,rows,snapshot=True)
            h=accounting.read(db)
            self.assertAlmostEqual(sum(c['gbp'] for c in h['billCredits']),5.21)
            self.assertEqual(h['pendingBillCredits'],[])
            # Match manually recorded statement evidence without counting it twice.
            credits.save(db,[dict(id='manual-pack',day='2026-12-03',kind='charge-pack',gbp=.77)])
            self.assertAlmostEqual(sum(c['gbp'] for c in accounting.read(db)['billCredits']),5.21)
            entries[0]['isIssued']=True
            entries[2]['isIssued']=True
            kraken_rewards.save(db,read(entries),snapshot=True)
            h=accounting.read(db)
            self.assertAlmostEqual(sum(c['gbp'] for c in h['billCredits']),5.21)
            self.assertEqual(h['pendingBillCredits'],[])
            entries[0]['isReversed']=True
            kraken_rewards.save(db,read([x for x in entries if x['id']!='pack2']),snapshot=True)
            h=accounting.read(db)
            self.assertEqual(h['pendingBillCredits'],[])
            self.assertEqual(h['billCredits'],[dict(day='2026-12-03',kind='octopoints',gbp=2.18),
                                               dict(day='2026-12-03',kind='weekend-happy-hour',gbp=1.49)])

    def test_auth_no_redirect_and_requests_only_to_fixed_origin(self):
        from io import BytesIO
        captured=[]
        class Opener:
            def open(self,req,timeout):
                captured.append((req.full_url,req.get_method(),json.loads(req.data),req.get_header('Authorization')))
                return BytesIO(b'{"data":{"example":true}}')
        with patch.object(kraken,'build_opener',return_value=Opener()):
            kraken.request(kraken.AUTH,{'key':'demo'})
            kraken.request(kraken.QUERY,{},'token')
        self.assertEqual([x[0] for x in captured],[kraken.URL]*2)
        self.assertEqual([x[1] for x in captured],['POST','POST'])
        self.assertEqual(captured[1][3],'Bearer token')
        self.assertTrue(captured[1][2]['query'].lstrip().startswith('query'))
        self.assertIsNone(kraken.NoRedirect().redirect_request())


if __name__=='__main__':
    unittest.main()
