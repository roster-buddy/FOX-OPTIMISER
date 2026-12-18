"""Private non-sensitive status for the read-only Octopus refresh."""
import os
from pathlib import Path
import sqlite3
import sys
import time
import accounting


def record(db, event, mode, now):
    if event not in ('start','success','failure') or mode not in ('full','recent') or not accounting.number(now):
        raise ValueError('Invalid sync status')
    accounting.initialize(db)
    if event == 'start':
        db.execute("""INSERT INTO octopus_sync_status(id,state,mode,last_attempt)
                    VALUES(1,'running',?,?) ON CONFLICT(id) DO UPDATE SET
                    state='running',mode=excluded.mode,last_attempt=excluded.last_attempt""",(mode,now))
    else:
        column = 'last_success' if event == 'success' else 'last_failure'
        db.execute(f"""UPDATE octopus_sync_status SET state=?,{column}=?
                    WHERE id=1 AND state='running' AND mode=? AND last_attempt<=?""",
                   (event,now,mode,now))


if __name__ == '__main__':
    os.umask(0o077)
    try:
        if len(sys.argv)!=3:
            raise ValueError('Expected event and mode')
        with sqlite3.connect(Path(os.environ.get('FOX_MONITOR_DATA','/data'))/'readings.sqlite3',timeout=30) as db:
            record(db,sys.argv[1],sys.argv[2],time.time())
    except Exception:
        print('Unable to persist refresh status; no credentials or response data logged.',file=sys.stderr)
        sys.exit(1)
