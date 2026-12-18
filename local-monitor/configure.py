"""Run on HomeClaw. Credentials go only into a private local file."""
import getpass
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from server import password_hash

os.umask(0o077)
data = Path.home() / '.fox-optimiser'
data.mkdir(mode=0o700, exist_ok=True)
target = data / 'config.json'
if target.exists():
    raise SystemExit('Configuration exists. Move it to a private backup before reconfiguring.')
url = input('Home Assistant URL [http://192.168.0.32:8123]: ').strip() or 'http://192.168.0.32:8123'
p = urlsplit(url)
if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password or p.query or p.fragment or p.path not in ('', '/'):
    raise SystemExit('Enter only the Home Assistant origin, including its port.')
token = getpass.getpass('Paste NEW Home Assistant token (hidden): ').strip()
if not token or any(c.isspace() for c in token):
    raise SystemExit('Invalid token format.')
password = getpass.getpass('Choose a separate local app password, at least 12 characters (hidden): ')
if len(password) < 12 or password != getpass.getpass('Repeat local app password: '):
    raise SystemExit('Passwords must match and contain at least 12 characters.')
salt = os.urandom(16).hex()
config = dict(ha_url=url.rstrip('/'), token=token, salt=salt, password_hash=password_hash(password, salt))
with target.open('x') as f:
    json.dump(config, f)
print('Private configuration saved. Local app username: fox')
