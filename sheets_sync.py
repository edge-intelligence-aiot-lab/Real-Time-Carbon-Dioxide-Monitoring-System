"""Pi-only database-to-Google-Sheets worker; independent of sensor ingestion."""
import json
import logging
import math
import os
import re
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app import READING_COLUMNS, connect_database, format_reading

LOG = logging.getLogger("sheets_sync")
BATCH_SIZE = 100
MAX_REPLY = 65536


def settings():
    url = os.getenv("SHEETS_WEBHOOK_URL", "").strip()
    token = os.getenv("SHEETS_SYNC_TOKEN", "").strip()
    source = os.getenv("SHEETS_SOURCE_ID", "co2-monitor").strip()
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != "script.google.com" or
            not re.fullmatch(r"/macros/s/[A-Za-z0-9_-]+/exec", parts.path) or
            parts.query or parts.fragment):
        raise ValueError("Set SHEETS_WEBHOOK_URL to the deployed Apps Script /exec URL")
    if len(token) < 32:
        raise ValueError("Set a private SHEETS_SYNC_TOKEN of at least 32 characters")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", source):
        raise ValueError("Invalid SHEETS_SOURCE_ID")
    start = int(os.getenv("SHEETS_START_ID", "0"))
    if start < 0:
        raise ValueError("SHEETS_START_ID must be nonnegative")
    return url, token, source, start


def post(payload, url):
    body = json.dumps(payload, allow_nan=False).encode("utf-8")
    req = Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    # Apps Script ContentService redirects its result to Google's content host.
    # urllib follows this as GET and does not resend the secret POST body.
    with urlopen(req, timeout=30) as response:
        result = response.read(MAX_REPLY + 1)
        if len(result) > MAX_REPLY:
            raise ValueError("Unexpectedly large Sheets response")
    data = json.loads(result)
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise ValueError("Sheets endpoint rejected request; check deployment and private token")
    return data


def build_row(record, source):
    formatted = format_reading(record)
    received = datetime.fromisoformat(formatted["time"])
    def value(name):
        v = formatted.get(name)
        if v is None:
            return ""
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("Invalid numeric database record")
        return v
    return [source, int(record["id"]), formatted["time"],
            received.astimezone(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
            value("co2_ppm"), value("outlet_co2_ppm"),
            value("inlet_temperature_c"), value("outlet_temperature_c"),
            value("inlet_humidity_rh"), value("outlet_humidity_rh"),
            value("inlet_particulate_ug_m3"), value("outlet_particulate_ug_m3"),
            value("mass_g"), "", "Mass estimated; see calibration log"]


def fetch_rows(after_id):
    with closing(connect_database()) as connection:
        with closing(connection.cursor(dictionary=True)) as cursor:
            cursor.execute(
                f"SELECT id, {READING_COLUMNS}, recorded_at FROM readings WHERE id > %s ORDER BY id ASC LIMIT %s",
                (after_id, BATCH_SIZE))
            return cursor.fetchall()


def sync_once(config, send=post, read=fetch_rows):
    url, token, source, start = config
    common = {"token": token, "source": source}
    status = send({**common, "action": "status"}, url)
    last_id = status.get("last_id")
    if type(last_id) is not int or last_id < 0:
        raise ValueError("Invalid Sheets checkpoint")
    records = read(max(start, last_id))
    if not records:
        return 0
    result = send({**common, "action": "append", "rows": [build_row(r, source) for r in records]}, url)
    if result.get("last_id", -1) < records[-1]["id"]:
        raise ValueError("Sheets did not confirm the batch")
    return len(records)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    failures = 0
    while True:
        try:
            count = sync_once(settings())
            if count:
                LOG.info("Confirmed %d database records in Google Sheets", count)
            failures = 0
        except Exception as error:
            failures = min(failures + 1, 4)
            # Do not print credentials, request bodies, or signed Google URLs.
            LOG.warning("Sheets sync deferred (%s); database collection continues", type(error).__name__)
        time.sleep(min(20 * (2 ** failures), 300))


if __name__ == "__main__":
    main()
