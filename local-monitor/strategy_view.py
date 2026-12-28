"""Small read-only view of the separate simulation store."""
from datetime import datetime, timedelta
import json
import sqlite3
from zoneinfo import ZoneInfo


def view(directory, now):
    day = datetime.fromtimestamp(now, ZoneInfo('Europe/London')).date()
    tomorrow = str(day+timedelta(days=1))
    result = dict(today=str(day), tomorrow=tomorrow, stages=[], scores=[])
    path = directory/'solar_forecasts.sqlite3'
    if not path.is_file():
        return result
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=1) as db:
        db.execute('BEGIN')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table,key in [('latest','solar'),('demand_latest','demand'),('export_demo','export')]:
            if table not in tables:
                continue
            row = db.execute('SELECT detail FROM '+table+' WHERE day=?',(tomorrow,)).fetchone()
            if row:
                result[key] = json.loads(row[0])
        if 'solar_accuracy' in tables:
            row=db.execute('SELECT detail FROM solar_accuracy WHERE id=1').fetchone()
            if row:
                result['solarAccuracy']=json.loads(row[0])
        if 'strategy_history' in tables:
            result['stages'] = [r[0] for r in db.execute(
                'SELECT stage FROM strategy_history WHERE day=? ORDER BY saved',(tomorrow,))]
        if 'vpp_scores' in tables:
            result['scores'] = [json.loads(r[0]) for r in db.execute(
                'SELECT detail FROM vpp_scores ORDER BY day DESC LIMIT 30')]
    demand = result.get('demand',{})
    if demand.get('solarIssued') != result.get('solar',{}).get('issued'):
        result.pop('demand',None)
    if not result.get('demand') or result.get('export',{}).get('issued') != demand.get('issued'):
        result.pop('export',None)
    return result
