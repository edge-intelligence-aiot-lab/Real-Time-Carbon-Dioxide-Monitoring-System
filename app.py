from datetime import datetime, timezone
import os
from pathlib import Path
import math
from contextlib import closing
from threading import Lock
from time import monotonic

import mysql.connector
from dotenv import load_dotenv

from flask import Flask, jsonify, render_template, request

load_dotenv(Path(__file__).with_name(".env"))
app = Flask(__name__)
# Vercel is ALWAYS read-only, even if a setting is accidentally omitted.
app.config["PUBLIC_DASHBOARD_ONLY"] = (
    os.getenv("VERCEL") == "1" or os.getenv("PUBLIC_DASHBOARD_ONLY") == "1"
)


from dashboard_auth import install_auth
install_auth(app)


@app.before_request
def public_access_boundary():
    if app.config["PUBLIC_DASHBOARD_ONLY"]:
        from public_access import public_dashboard_response
        return public_dashboard_response()


@app.after_request
def prevent_public_data_caching(response):
    if app.config["PUBLIC_DASHBOARD_ONLY"]:
        response.headers["Cache-Control"] = "no-store"
    return response


# Units are included in the field names. Only inlet CO2 is required.
READING_LIMITS = {
    "co2_ppm": (0, None),
    "outlet_co2_ppm": (0, None),
    "inlet_temperature_c": (-273.15, None),
    "outlet_temperature_c": (-273.15, None),
    "inlet_humidity_rh": (0, 100),
    "outlet_humidity_rh": (0, 100),
    "inlet_particulate_ug_m3": (0, None),
    "outlet_particulate_ug_m3": (0, None),
    "mass_g": (0, None),
}
READING_COLUMNS = ", ".join(READING_LIMITS)

PAIR_WINDOW_SECONDS = 15
pending_device_readings = {}
device_readings_lock = Lock()



def connect_database():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.getenv("DB_NAME", "co2_monitoring"),
        connection_timeout=5,
    )


def format_reading(row):
    return {
        **({"id": row["id"]} if "id" in row else {}),
        "time": row["recorded_at"].replace(tzinfo=timezone.utc).isoformat(timespec="seconds"),
        **{field: row[field] for field in READING_LIMITS},
    }


@app.errorhandler(mysql.connector.Error)
def database_error(error):
    app.logger.error("Database operation failed: %s", error)
    return jsonify(error="Database unavailable. Please try again."), 503


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/readings/latest")
def latest_reading():
    with closing(connect_database()) as connection:
        with closing(connection.cursor(dictionary=True)) as cursor:
            cursor.execute(f"SELECT id, {READING_COLUMNS}, recorded_at FROM readings ORDER BY id DESC LIMIT 1")
            row = cursor.fetchone()
    if row is None:
        return jsonify(error="No readings received yet."), 404
    return jsonify(format_reading(row))


@app.get("/api/readings")
def readings():
    with closing(connect_database()) as connection:
        with closing(connection.cursor(dictionary=True)) as cursor:
            cursor.execute(f"SELECT id, {READING_COLUMNS}, recorded_at FROM readings ORDER BY id DESC LIMIT 1000")
            rows = cursor.fetchall()
    return jsonify([format_reading(row) for row in reversed(rows)])


@app.post("/api/readings")
def receive_reading():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Send a JSON object containing co2_ppm."), 400

    for field, (minimum, maximum) in READING_LIMITS.items():
        value = payload.get(field)
        if field != "co2_ppm" and value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return jsonify(error=f"{field} must be a number."), 400
        try:
            valid = math.isfinite(value) and value >= minimum
            if maximum is not None:
                valid = valid and value <= maximum
        except OverflowError:
            valid = False
        if not valid:
            return jsonify(error=f"{field} must be finite and within its valid range ({minimum} to {maximum if maximum is not None else 'no upper limit'})."), 400

    # The existing inlet firmware posts here; keep its URL working.
    if payload.get("outlet_co2_ppm") is None:
        return accept_device_sample("inlet", payload)
    return jsonify(save_reading(payload)), 201


def save_reading(payload):
    reading = {field: payload.get(field) for field in READING_LIMITS}
    reading["recorded_at"] = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    placeholders = ", ".join(["%s"] * len(reading))
    with closing(connect_database()) as connection:
        with closing(connection.cursor()) as cursor:
            cursor.execute(
                f"INSERT INTO readings ({READING_COLUMNS}, recorded_at) VALUES ({placeholders})",
                tuple(reading.values()),
            )
        connection.commit()
    return format_reading(reading)


def accept_device_sample(side, sample):
    # This local server uses one process. Never pair a sample older than 15 seconds.
    with device_readings_lock:
        now = monotonic()
        for name, (received_at, _) in tuple(pending_device_readings.items()):
            if now - received_at > PAIR_WINDOW_SECONDS:
                del pending_device_readings[name]
        pending_device_readings[side] = (now, dict(sample))
        inlet = pending_device_readings.get("inlet")
        outlet = pending_device_readings.get("outlet")
        if inlet is None:
            return jsonify(status="waiting_for_inlet"), 202
        combined = dict(inlet[1])
        if outlet is not None:
            combined.update(outlet[1])
        reading = save_reading(combined)
        reading["inlet_age_seconds"] = now - inlet[0]
    return jsonify(reading), 201


@app.post("/api/device-readings")
def receive_device_reading():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or payload.get("side") not in ("inlet", "outlet"):
        return jsonify(error="Send a side of inlet or outlet and a co2_ppm value."), 400
    side = payload["side"]
    sample = {}
    # Device CO2 is named co2_ppm on the wire for either side.
    fields = {"co2_ppm": "co2_ppm" if side == "inlet" else "outlet_co2_ppm"}
    for suffix in ("temperature_c", "humidity_rh", "particulate_ug_m3"):
        name = f"{side}_{suffix}"
        fields[name] = name
    if side == "inlet":
        fields["mass_g"] = "mass_g"
    for source, target in fields.items():
        value = payload.get(source)
        if source != "co2_ppm" and value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return jsonify(error=f"{source} must be a number."), 400
        minimum, maximum = READING_LIMITS[target]
        try:
            valid = math.isfinite(value) and value >= minimum and (maximum is None or value <= maximum)
        except OverflowError:
            valid = False
        if not valid:
            return jsonify(error=f"{source} is outside its valid range."), 400
        sample[target] = value
    return accept_device_sample(side, sample)


from saved_readings import install_saved_routes
install_saved_routes(app, connect_database, READING_COLUMNS, format_reading)
