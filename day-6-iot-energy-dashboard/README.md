# Day 6 - IoT Energy Dashboard

A sensor-ingestion API and browser dashboard backed by PostgreSQL. Readings outside the configured range create anomaly alerts.

## Start

From the repository root:

```powershell
Set-Location day-6-iot-energy-dashboard
Copy-Item .env.example .env
docker compose up --build -d
docker compose ps
```

Compose starts the app only after PostgreSQL reports healthy, and the app retries its database connection during startup. The app health check verifies the database connection through `/health`.

## Data flow

```text
Sensor / browser
      | POST /readings       GET /readings, /alerts
      v
  App :8080  ---- GET /readings ----> Redis :6379
      |                                  (10-second cache)
      +----------- cache miss/write --> PostgreSQL :5432
                                           |
                                      postgres_data
```

## API examples

Submit an in-range sensor reading:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8080/readings `
  -ContentType 'application/json' `
  -Body '{"sensor_id":"meter-kitchen","value":42.7,"unit":"W"}'
```

Submit an anomalous reading (default range is 0–100 W), then inspect the alert:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8080/readings `
  -ContentType 'application/json' `
  -Body '{"sensor_id":"meter-kitchen","value":125.4,"unit":"W"}'
Invoke-RestMethod http://localhost:8080/alerts
Invoke-RestMethod http://localhost:8080/readings
Invoke-RestMethod http://localhost:8080/health
```

The root URL (`http://localhost:8080/`) shows the live dashboard. Configure the allowed range with `MIN_READING` and `MAX_READING`; database credentials and the host port are configurable in `.env`.

## Redis cache: latest readings

`GET /readings` uses cache-aside Redis because the dashboard refreshes it every five seconds:

- **Key:** `iot:readings:latest:100:v1` (latest 100 readings).
- **TTL:** 10 seconds, bounding staleness if explicit invalidation cannot reach Redis.
- **Invalidation:** after a successful `POST /readings` transaction commits, delete the key. If Redis is unavailable, the request still succeeds and stale data can persist only until its TTL.
- **Miss behavior:** query PostgreSQL, cache the result, and return it. Redis read/write errors are logged and PostgreSQL remains the source of truth; reads continue to work if Redis is down.

```text
GET /readings -> Redis GET
                 | hit: return cached JSON
                 | miss/error: PostgreSQL SELECT -> return rows
POST /readings -> PostgreSQL INSERT/COMMIT -> Redis DEL readings key
```

Example:

```powershell
Invoke-RestMethod http://localhost:8080/readings
```

The cache test measures database-loader calls: a cold request makes **1** call; the next warm request makes **0 additional** calls; after invalidation, the next request makes **1 additional** call. The test also asserts the 10-second TTL and verifies database fallback when Redis is unavailable. Run it from this directory with `python -m unittest discover -s tests -p "test*.py"`.

## Persistence check

After startup, `docker compose ps` should show `db` and `app` as healthy. Submit a reading and note its `id`, then restart the services:

```powershell
docker compose down
docker compose up -d
Invoke-RestMethod http://localhost:8080/readings
```

The reading and its alert (if anomalous) should remain because `postgres_data` is retained across `down`/`up`. `docker compose down -v` removes that data.
