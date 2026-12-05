import json
import logging
import os
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import psycopg
import redis
from psycopg.rows import dict_row


DATABASE_URL = os.environ["DATABASE_URL"]
MIN_READING = float(os.environ.get("MIN_READING", "0"))
MAX_READING = float(os.environ.get("MAX_READING", "100"))
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
READINGS_CACHE_KEY = "iot:readings:latest:100:v1"
READINGS_CACHE_TTL_SECONDS = 10
LOGGER = logging.getLogger(__name__)
CACHE = redis.Redis.from_url(REDIS_URL, decode_responses=True)


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def get_cached_readings(cache_client, load_from_database):
    try:
        cached = cache_client.get(READINGS_CACHE_KEY)
    except redis.RedisError as error:
        LOGGER.warning("Redis cache read failed; using PostgreSQL: %s", error)
        return load_from_database()

    if cached is not None:
        try:
            return json.loads(cached)
        except (TypeError, json.JSONDecodeError) as error:
            LOGGER.warning(
                "Invalid readings cache value; refreshing from PostgreSQL: %s",
                error,
            )

    rows = load_from_database()
    encoded = json.dumps(
        rows,
        default=lambda value: value.isoformat()
        if isinstance(value, datetime)
        else str(value),
    )
    try:
        cache_client.setex(
            READINGS_CACHE_KEY, READINGS_CACHE_TTL_SECONDS, encoded
        )
    except redis.RedisError as error:
        LOGGER.warning("Redis cache write failed; serving PostgreSQL result: %s", error)
    return rows


def invalidate_readings_cache(cache_client):
    try:
        cache_client.delete(READINGS_CACHE_KEY)
    except redis.RedisError as error:
        LOGGER.warning(
            "Redis cache invalidation failed; TTL will expire stale data: %s",
            error,
        )


def initialize_database():
    for attempt in range(30):
        try:
            with connect() as connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS readings (
                        id BIGSERIAL PRIMARY KEY,
                        sensor_id TEXT NOT NULL,
                        value DOUBLE PRECISION NOT NULL,
                        unit TEXT NOT NULL,
                        recorded_at TIMESTAMPTZ NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS alerts (
                        id BIGSERIAL PRIMARY KEY,
                        reading_id BIGINT NOT NULL REFERENCES readings(id),
                        sensor_id TEXT NOT NULL,
                        value DOUBLE PRECISION NOT NULL,
                        message TEXT NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
            return
        except psycopg.OperationalError:
            if attempt == 29:
                raise
            time.sleep(2)


class DashboardHandler(BaseHTTPRequestHandler):
    def respond(self, status, payload, content_type="application/json"):
        body = (
            payload.encode()
            if isinstance(payload, str)
            else json.dumps(
                payload,
                default=lambda value: value.isoformat()
                if isinstance(value, datetime)
                else str(value),
            ).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            try:
                with connect() as connection:
                    connection.execute("SELECT 1")
                self.respond(200, {"status": "ok", "database": "ready"})
            except psycopg.OperationalError:
                self.respond(503, {"status": "unavailable", "database": "not ready"})
            return

        if path == "/":
            self.respond(
                200,
                """<!doctype html>
<html><head><meta charset="utf-8"><title>IoT Energy Dashboard</title>
<style>body{font:16px system-ui;max-width:900px;margin:3rem auto;padding:0 1rem}
table{border-collapse:collapse;width:100%}td,th{padding:.6rem;border-bottom:1px solid #ddd}
.alert{color:#a20;font-weight:bold}</style></head>
<body><h1>IoT Energy Dashboard</h1>
<p>Recent sensor readings and out-of-range anomaly alerts.</p>
<h2>Readings</h2><table><thead><tr><th>Time</th><th>Sensor</th><th>Reading</th></tr></thead>
<tbody id="readings"></tbody></table><h2>Alerts</h2><ul id="alerts"></ul>
<script>
async function refresh(){const [r,a]=await Promise.all([
fetch('/readings').then(x=>x.json()),fetch('/alerts').then(x=>x.json())]);
const readings=document.querySelector('#readings');readings.replaceChildren();
r.forEach(x=>{const row=document.createElement('tr');[x.recorded_at,x.sensor_id,`${x.value} ${x.unit}`].forEach(value=>{const cell=document.createElement('td');cell.textContent=value;row.append(cell)});readings.append(row)});
const alerts=document.querySelector('#alerts');alerts.replaceChildren();
if(a.length){a.forEach(x=>{const item=document.createElement('li');item.className='alert';item.textContent=`${x.sensor_id}: ${x.message} (${x.created_at})`;alerts.append(item)})}
else{const item=document.createElement('li');item.textContent='None';alerts.append(item)}}
refresh();setInterval(refresh,5000);
</script></body></html>""",
                "text/html; charset=utf-8",
            )
            return

        if path in ("/readings", "/alerts"):
            if path == "/readings":

                def load_readings():
                    with connect() as connection:
                        return connection.execute(
                            "SELECT * FROM readings ORDER BY id DESC LIMIT 100"
                        ).fetchall()

                rows = get_cached_readings(CACHE, load_readings)
                self.respond(200, rows)
                return

            with connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM alerts ORDER BY id DESC LIMIT 100"
                ).fetchall()
            self.respond(200, rows)
            return

        self.respond(404, {"error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/readings":
            self.respond(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            reading = json.loads(self.rfile.read(length))
            sensor_id = reading["sensor_id"]
            value = float(reading["value"])
            unit = reading.get("unit", "W")
            if not isinstance(sensor_id, str) or not sensor_id.strip() or not isinstance(unit, str):
                raise ValueError("sensor_id and unit must be strings")
            recorded_at = reading.get("recorded_at")
            if recorded_at is None:
                recorded_at = datetime.now(timezone.utc)
            with connect() as connection:
                row = connection.execute(
                    """
                    INSERT INTO readings (sensor_id, value, unit, recorded_at)
                    VALUES (%s, %s, %s, %s) RETURNING *
                    """,
                    (sensor_id, value, unit, recorded_at),
                ).fetchone()
                if value < MIN_READING or value > MAX_READING:
                    message = f"Reading outside configured range [{MIN_READING}, {MAX_READING}]"
                    connection.execute(
                        """
                        INSERT INTO alerts (reading_id, sensor_id, value, message)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (row["id"], sensor_id, value, message),
                    )
            invalidate_readings_cache(CACHE)
            self.respond(201, row)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            self.respond(400, {"error": str(error)})

    def log_message(self, format, *args):
        print("%s - %s" % (self.address_string(), format % args), flush=True)


if __name__ == "__main__":
    initialize_database()
    server = ThreadingHTTPServer(("0.0.0.0", 8080), DashboardHandler)
    print("IoT energy dashboard listening on :8080", flush=True)
    server.serve_forever()
