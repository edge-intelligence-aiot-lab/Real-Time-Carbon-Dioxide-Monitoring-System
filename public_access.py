"""Read-only HTTP bridge. The Pi's upload server is never the tunnel target."""
import hmac
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from pathlib import Path

READ_PATHS = frozenset(("/api/readings", "/api/readings/latest"))
SAVED_PATH = "/api/saved-readings"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_readings(base, path, token=None, local=False, method="GET", payload=None, query=""):
    parts = urlsplit(base)
    valid = (parts.scheme == ("http" if local else "https") and parts.hostname
             and not parts.username and not parts.password
             and parts.path in ("", "/") and not parts.query and not parts.fragment)
    if not valid or path not in READ_PATHS | {SAVED_PATH}:
        raise ValueError("Invalid read-only upstream configuration")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if method not in ("GET", "POST") or method == "POST" and path != SAVED_PATH:
        raise ValueError("Invalid bridge method")
    suffix = ""
    if query:
        if path != SAVED_PATH or not query.isdigit() or len(query)>20:
            raise ValueError("Invalid saved reading page")
        suffix = "?before=" + query
    body = None
    if payload is not None:
        body = json.dumps(payload, allow_nan=False).encode()
        if len(body)>16384: raise ValueError("Save request too large")
        headers["Content-Type"] = "application/json"
    req = Request(base.rstrip("/") + path + suffix, data=body, headers=headers, method=method)
    try:
        response = build_opener(NoRedirects()).open(req, timeout=5)
    except HTTPError as error:
        if error.code not in (400, 404, 409):
            error.close()
            raise ValueError("Upstream unavailable") from None
        response = error
    with response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise ValueError("Upstream response too large")
        data = json.loads(body)
        status = response.code
    if status == 200:
        if path == "/api/readings" and not isinstance(data, list):
            raise ValueError("Invalid history response")
        if path == "/api/readings/latest" and not isinstance(data, dict):
            raise ValueError("Invalid latest response")
    return data, status


def public_dashboard_response():
    """Authenticated Vercel routes proxy only the allowed data operations."""
    if request.endpoint == "static" and request.method in ("GET", "HEAD"):
        return None
    if request.path in ("/login", "/logout", "/saved-readings", "/"):
        if request.method in ("GET", "HEAD") or request.path in ("/login", "/logout"):
            return None
    if request.method not in ("GET", "HEAD") and not (request.path == SAVED_PATH and request.method == "POST"):
        return jsonify(error="Sensor uploads are unavailable on this website."), 405
    if request.path not in READ_PATHS | {SAVED_PATH}:
        return jsonify(error="Not found."), 404
    base = os.getenv("PUBLIC_BACKEND_URL", "").strip()
    token = os.getenv("PUBLIC_READ_TOKEN", "").strip()
    if not base or not token:
        return jsonify(error="Public data connection is not configured yet."), 503
    try:
        options = {}
        if request.path == SAVED_PATH:
            options = dict(method="POST" if request.method == "POST" else "GET",
                           payload=request.get_json(silent=True) if request.method == "POST" else None,
                           query=request.args.get("before", ""))
        data, status = fetch_readings(base, request.path, token=token, **options)
        return jsonify(data), status
    except (ValueError, URLError, OSError):
        return jsonify(error="Data connection unavailable. Please try again."), 503


def create_gateway():
    """Pi loopback port 5001; authenticated reads and saved snapshots only."""
    load_dotenv(Path(__file__).with_name(".env"))
    gateway = Flask("co2_read_gateway")
    gateway.config['MAX_CONTENT_LENGTH'] = 32768

    @gateway.before_request
    def bridge():
        allowed = (request.path in READ_PATHS and request.method in ("GET","HEAD") or
                   request.path == SAVED_PATH and request.method in ("GET","HEAD","POST"))
        if not allowed:
            return jsonify(error="Operation unavailable."), 405 if request.method not in ("GET","HEAD") else 404
        token = os.getenv("PUBLIC_READ_TOKEN", "").strip()
        if not token: return jsonify(error="Gateway not configured."), 503
        supplied = request.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
            return jsonify(error="Unauthorized."), 401
        try:
            options = dict(token=token)
            if request.path == SAVED_PATH:
                options.update(method="POST" if request.method == "POST" else "GET",
                               payload=request.get_json(silent=True) if request.method == "POST" else None,
                               query=request.args.get("before", ""))
            data, status = fetch_readings("http://127.0.0.1:5000", request.path, local=True, **options)
            return jsonify(data), status
        except (ValueError, URLError, OSError):
            return jsonify(error="Local monitoring server unavailable."), 503

    @gateway.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response
    return gateway
