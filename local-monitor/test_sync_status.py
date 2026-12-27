from pathlib import Path
import sqlite3
import subprocess
import shutil
import unittest

import accounting
import sync_status


class SyncTests(unittest.TestCase):
    def test_status_lifecycle_preserves_last_success_and_readings(self):
        with sqlite3.connect(':memory:') as db:
            accounting.initialize(db)
            db.execute('INSERT INTO raw_meter_intervals VALUES (?,?,?,?)',('import',0,1800,.5))
            self.assertIsNone(accounting.read(db)['syncStatus'])
            sync_status.record(db,'start','full',10)
            self.assertEqual(accounting.read(db)['syncStatus']['state'],'running')
            sync_status.record(db,'success','full',20)
            status=accounting.read(db)['syncStatus']
            self.assertEqual(status['lastSuccess'],20)
            self.assertIsNone(status['lastFailure'])
            sync_status.record(db,'start','recent',30)
            sync_status.record(db,'failure','recent',40)
            status=accounting.read(db)['syncStatus']
            self.assertEqual(status,dict(state='failure',mode='recent',lastAttempt=30,lastSuccess=20,lastFailure=40))
            self.assertEqual(accounting.read(db)['streams']['gridImport'][0]['value'],.5)
            sync_status.record(db,'start','recent',50)
            sync_status.record(db,'success','recent',60)
            self.assertEqual(accounting.read(db)['syncStatus']['lastFailure'],40)
            self.assertEqual(accounting.read(db)['syncStatus']['lastSuccess'],60)
            with self.assertRaises(ValueError):
                sync_status.record(db,'invalid','full',70)

    @unittest.skipUnless(shutil.which("bash"), "Bash syntax checks run on the development host and CI")
    def test_host_shell_syntax(self):
        here=Path(__file__).parent
        for name in ("sync_octopus.sh","install_sync_timer.sh","update-monitor","install_updates.sh"):
            subprocess.run(["bash","-n",str(here/name)],check=True)

    def test_timer_and_host_script_contract(self):
        here=Path(__file__).parent
        timer=(here/'fox-optimiser-sync.timer').read_text()
        service=(here/'fox-optimiser-sync.service').read_text()
        self.assertIn('OnCalendar=*-*-* 10:15:00 Europe/London',timer)
        self.assertIn('Persistent=true',timer)
        self.assertIn('ExecStart=/usr/local/sbin/fox-optimiser-sync --recent',service)
        self.assertNotIn('/home/',service)
        self.assertIn('NoNewPrivileges=true',service)
        installer=(here/'install_sync_timer.sh').read_text()
        self.assertIn('sudo install -o root -g root -m 0755',installer)
        sync=(here/'sync_octopus.sh').read_text()
        self.assertIn('flock -n 9',sync)
        self.assertIn('trap finish EXIT',sync)
        self.assertIn('credentials | "${docker[@]}" exec -i fox-optimiser-monitor',sync)
        self.assertNotIn('docker socket',sync)


if __name__=='__main__':
    unittest.main()
