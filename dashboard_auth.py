"""Shared-account browser login; sensor ingestion keeps its existing local URLs."""
from datetime import timedelta
import hmac
import hashlib
import os
import secrets
import time
from threading import Lock
from collections import OrderedDict
from flask import request, session, redirect, url_for, render_template, jsonify
from werkzeug.security import check_password_hash

_attempts = OrderedDict()
_attempts_lock = Lock()


def install_auth(app):
    app.config.update(SECRET_KEY=os.getenv('DASHBOARD_SECRET_KEY') or None,
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                      SESSION_COOKIE_NAME='co2_dashboard',
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                      SESSION_COOKIE_SECURE=os.getenv('VERCEL') == '1' or os.getenv('COOKIE_SECURE') == '1',
                      MAX_CONTENT_LENGTH=32768)

    def csrf_token():
        if 'csrf' not in session:
            session['csrf'] = secrets.token_urlsafe(32)
        return session['csrf']
    app.jinja_env.globals['csrf_token'] = csrf_token

    def configured():
        return bool(app.secret_key and len(app.secret_key) >= 32 and os.getenv('DASHBOARD_PASSWORD_HASH'))

    def csrf_valid():
        supplied = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token', '')
        return bool(session.get('csrf') and hmac.compare_digest(str(supplied), session['csrf']))

    @app.before_request
    def authenticate():
        # Only these local firmware POSTs bypass browser authentication.
        if not app.config['PUBLIC_DASHBOARD_ONLY'] and request.method == 'POST' and request.path in ('/api/readings', '/api/device-readings'):
            return None
        if request.path == '/favicon.ico':
            return '', 204
        if request.endpoint == 'static':
            return None
        # The loopback gateway authenticates to the Pi using the private bridge key.
        token = os.getenv('PUBLIC_READ_TOKEN', '')
        bearer = request.headers.get('Authorization', '')
        if (not app.config['PUBLIC_DASHBOARD_ONLY'] and token and
                hmac.compare_digest(bearer.encode(), ('Bearer '+token).encode()) and
                (request.path in ('/api/readings', '/api/readings/latest') and request.method in ('GET','HEAD') or
                 request.path == '/api/saved-readings' and request.method in ('GET','POST'))):
            return None
        if not configured():
            return 'Dashboard account setup is required. Sensor collection can continue.', 503
        if request.endpoint == 'login':
            return None
        if not session.get('authenticated') or session.get('credential_version') != hashlib.sha256(os.getenv('DASHBOARD_PASSWORD_HASH','').encode()).hexdigest():
            # Anonymous background requests must preserve the login form's CSRF token.
            if session.get('authenticated'):
                session.clear()
            if request.path.startswith('/api/'):
                return jsonify(error='Sign in to continue.'), 401
            return redirect(url_for('login'))
        if request.method not in ('GET','HEAD','OPTIONS') and not csrf_valid():
            return jsonify(error='Your session changed. Refresh the page and try again.'), 403

    @app.route('/login', methods=['GET','POST'])
    def login():
        error = None
        if request.method == 'POST':
            if not csrf_valid():
                return render_template('login.html', error='Refresh this page and try again.'), 403
            address = request.remote_addr or 'unknown'
            now = time.monotonic()
            with _attempts_lock:
                attempts = [t for t in _attempts.get(address, []) if now-t < 300]
                limited = len(attempts) >= 5
                if not limited:
                    attempts.append(now)
                _attempts[address] = attempts
                _attempts.move_to_end(address)
                while len(_attempts) > 4096:
                    _attempts.popitem(last=False)
            if limited:
                return render_template('login.html', error='Too many attempts. Wait five minutes and try again.'), 429
            username = request.form.get('username', '')
            password = request.form.get('password', '')
            valid = check_password_hash(os.environ['DASHBOARD_PASSWORD_HASH'], password)
            if valid and hmac.compare_digest(username.encode(), os.getenv('DASHBOARD_USERNAME','CO2Admin').encode()):
                session.clear()
                session['authenticated'] = True
                session['credential_version'] = hashlib.sha256(os.environ['DASHBOARD_PASSWORD_HASH'].encode()).hexdigest()
                session.permanent = True
                csrf_token()
                return redirect(url_for('home'))
            error = 'Incorrect username or password.'
        return render_template('login.html', error=error), 401 if error else 200

    @app.post('/logout')
    def logout():
        session.clear()
        return redirect(url_for('login'))

    @app.after_request
    def browser_headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        return response
