"""Run on the Pi from the project root. Password input is hidden."""
from getpass import getpass
from pathlib import Path
import secrets
from dotenv import set_key, dotenv_values
from werkzeug.security import generate_password_hash

p=Path(__file__).resolve().parents[1]/'.env'
password=getpass('Choose a new password for CO2Admin (at least 12 characters): ')
if len(password)<12:
    raise SystemExit('Use at least 12 characters. No settings changed.')
if password!=getpass('Repeat the password: '):
    raise SystemExit('Passwords did not match. No settings changed.')
existing=dotenv_values(p)
set_key(p,'DASHBOARD_USERNAME','CO2Admin')
set_key(p,'DASHBOARD_PASSWORD_HASH',generate_password_hash(password))
set_key(p,'DASHBOARD_SECRET_KEY',existing.get('DASHBOARD_SECRET_KEY') or secrets.token_urlsafe(48))
p.chmod(0o600)
print('CO2Admin configured privately. No readable password was saved.')
print('Vercel also needs DASHBOARD_USERNAME, DASHBOARD_PASSWORD_HASH and DASHBOARD_SECRET_KEY from this .env.')
print('Keep the hash and session key private. They are not your PUBLIC_READ_TOKEN.')
