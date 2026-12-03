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
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_readings(base, path, token=None, local=False):
    parts = urlsplit(base)
    valid = (parts.scheme == ("http" if local else "https") and parts.hostname
             and not parts.username and not parts.password
             and parts.path in ("", "/") and not parts.query and not parts.fragment)
    if not valid or path not in READ_PATHS:
        raise ValueError("Invalid read-only upstream configuration")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(base.rstrip("/") + path, headers=headers, method="GET")
    try:
        response = build_opener(NoRedirects()).open(req, timeout=5)
    except HTTPError as error:
        if error.code != 404:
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
    """Called before local Flask routes when running on Vercel."""
    if request.method not in ("GET", "HEAD"):
        return jsonify(error="This public dashboard is view-only."), 405
    if request.path == "/":
        return None  # Render the existing dashboard without database access.
    if request.path not in READ_PATHS:
        return jsonify(error="Not found."), 404
    base = os.getenv("PUBLIC_BACKEND_URL", "").strip()
    token = os.getenv("PUBLIC_READ_TOKEN", "").strip()
    if not base or not token:
        return jsonify(error="Public data connection is not configured yet."), 503
    try:
        data, status = fetch_readings(base, request.path, token=token)
        return jsonify(data), status
    except (ValueError, URLError, OSError):
        return jsonify(error="Live data connection unavailable. Please try again."), 503


def create_gateway():
    """Run on Pi loopback port 5001. Expose ONLY this port through the tunnel."""
    load_dotenv(Path(__file__).with_name(".env"))
    gateway = Flask("co2_read_gateway")

    @gateway.before_request
    def read_only():
        if request.method not in ("GET", "HEAD"):
            return jsonify(error="View-only gateway."), 405
        if request.path not in READ_PATHS:
            return jsonify(error="Not found."), 404
        token = os.getenv("PUBLIC_READ_TOKEN", "").strip()
        if not token:
            return jsonify(error="Gateway not configured."), 503
        supplied = request.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
            return jsonify(error="Unauthorized."), 401
        try:
            data, status = fetch_readings("http://127.0.0.1:5000", request.path, local=True)
            return jsonify(data), status
        except (ValueError, URLError, OSError):
            return jsonify(error="Local monitoring server unavailable."), 503

    @gateway.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    return gateway
