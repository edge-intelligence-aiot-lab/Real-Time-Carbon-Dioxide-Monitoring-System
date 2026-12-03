# Public read-only dashboard

## Architecture

ESP32 nodes keep POSTing over local Wi-Fi to the Pi port 5000. MariaDB remains local.
Vercel serves the same dashboard and proxies only GET/HEAD /api/readings and
/api/readings/latest over HTTPS to a token-protected Pi gateway on loopback port 5001.
The tunnel must target 5001, never 5000 or MariaDB. Visitors need no account.
All public write methods are rejected. Vercel must not receive DB credentials.
The app automatically enables public-only mode when VERCEL=1. vercel.json also
sets PUBLIC_DASHBOARD_ONLY=1. Do not set either variable on the local Pi backend.

## Pi prerequisites and service

Keep the existing backend running. Pull this commit on the Pi, then:

```sh
cd ~/Real-Time-Carbon-Dioxide-Monitoring-System
git pull --ff-only
.venv/bin/pip install -r requirements-pi.txt
```

Generate PUBLIC_READ_TOKEN privately and store it in .env. Copy the same value into
Vercel's sensitive environment settings. Do not paste it into chat, source control,
command arguments, screenshots, or browser JavaScript. Preserve existing DB settings.
Example that adds a secret only if missing/empty, without printing it:

```sh
.venv/bin/python - <<'PY'
from pathlib import Path
from dotenv import dotenv_values, set_key
import secrets
p = Path('.env')
if not dotenv_values(p).get('PUBLIC_READ_TOKEN'):
    set_key(p, 'PUBLIC_READ_TOKEN', secrets.token_urlsafe(32))
p.chmod(0o600)
print('Read token configured; value hidden.')
PY
sudo cp deploy/co2-read-gateway.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now co2-read-gateway
sudo systemctl status co2-read-gateway --no-pager
```

The service files use the deployed user co2monitoring and existing project path.
Change those paths if installing elsewhere. The main backend MUST remain one worker:
it uses in-memory pairing. The separate gateway does not hold pairing state.
For an initial main service installation use deploy/co2-monitor.service; do not run
Flask's development server alongside it on port 5000.

Check that unauthorized access returns 401 and POST returns 405:

```sh
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5001/api/readings/latest
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:5001/api/readings
```

## Tunnel

Suggested no-custom-domain option: Tailscale Funnel. Create the Tailscale account,
install the official Linux client, authenticate the Pi, and review the Funnel grant.
Enable HTTPS/MagicDNS/Funnel as directed by the official client. Then expose only:

```sh
sudo tailscale funnel --bg http://127.0.0.1:5001
sudo tailscale funnel status
```

Record the HTTPS origin printed by Funnel. Put that origin (no /api path) in
PUBLIC_BACKEND_URL in Vercel. Unauthenticated reads on the tunnel must return 401;
POST must return 405. Do not enable a proxy to port 5000, database access, an exit node,
or subnet routing for this deployment. Visitors do not install Tailscale.
Funnel availability and bandwidth limits are subject to Tailscale's current terms.
Keep the machine registered and review device-key expiry for unattended use.

Official references:
- https://tailscale.com/docs/features/tailscale-funnel
- https://tailscale.com/docs/reference/tailscale-cli/funnel
- https://tailscale.com/docs/install/linux

## Vercel

Import the GitHub repository, root directory ./, framework Flask, branch main.
Use the repository vercel.json. Add sensitive environment variables for Production:
PUBLIC_BACKEND_URL=https://the-pi-funnel-host.ts.net
PUBLIC_READ_TOKEN=(the private token from the Pi)
PUBLIC_DASHBOARD_ONLY=1 is already set in vercel.json.
Do not copy .env or DB_HOST/DB_USER/DB_PASSWORD into Vercel.
Deploy only after the Pi gateway and HTTPS tunnel checks pass. Review deployment
protection so the intended production link permits anonymous viewing; do not
assume preview links have the same audience.

Official framework reference: https://vercel.com/docs/frameworks/backend/flask

## Acceptance checks

1. Local dashboard and both ESP32 uploads still update; TFT shows both sides.
2. Vercel root renders and GET history/latest match the Pi.
3. POST, PUT, PATCH, DELETE on Vercel return 405, including both upload endpoints.
4. Unknown paths return 404; no arbitrary target or query string is forwarded.
5. Tunnel reads without the private token return 401; tunnel POST returns 405.
6. Check public access from cellular with Tailscale disabled on that phone.
7. Reboot Pi and verify main service, gateway, tunnel, and fresh public data resume.
8. Stop tunnel temporarily: public app reports unavailable, local recording continues.
9. Ensure no .env, token, firmware sdkconfig, or private address is in deployment files.

Automated boundary checks: .venv/bin/python -m unittest discover -s tests -v

## Network changes and limitations

No test-site network is needed to prepare or deploy at home. Tunnel hostname can
remain the same while the Pi moves networks if machine identity and service settings
are retained. The Pi still needs Internet for public viewing. Local uploads and
LCD pairing require local connectivity, not cellular Internet. If the Pi's local IP
changes, ESP32 server URLs must be updated. No offline buffering exists in firmware.
No data is mirrored to Vercel: it cannot show new readings while Pi/tunnel is offline.
History currently returns latest 1000 records. Public access is an extension beyond
the manuscript's local-only hosting scope and must be documented if included.

To disable public access while keeping collection: sudo systemctl stop co2-read-gateway
and disable Funnel using its CLI. Do not stop co2-monitor for that purpose.
