# IoT Energy Dashboard — Day 6

A small sensor-ingestion API and browser dashboard backed by PostgreSQL. Readings outside the configured range create anomaly alerts.

## Start

```powershell
Copy-Item .env.example .env
docker compose up --build -d
docker compose ps
```

The database health check uses `pg_isready`. Compose starts the app only after the database reports healthy (`depends_on: condition: service_healthy`); the app also retries its database connection while initializing. The app health check calls `/health`, which verifies the database connection.

## Data flow

```text
Sensor / browser
      | POST /readings       GET /readings, /alerts
      v
  App :8080  --------------------> PostgreSQL :5432
                                     |
                                postgres_data
                             (named persistent volume)
```

## API example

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

The root URL (`http://localhost:8080/`) shows the live dashboard. Configure the allowed range with `MIN_READING` and `MAX_READING`; database credentials and the host port are also configurable through `.env`.

## Startup and persistence verification

After startup, `docker compose ps` should show both `db` and `app` as healthy. For a persistence check, submit a reading and note its `id`, then run:

```powershell
docker compose down
docker compose up -d
Invoke-RestMethod http://localhost:8080/readings
```

The noted reading and its alert (if anomalous) should still be present because `postgres_data` is retained across `down`/`up`. `docker compose down -v` intentionally removes that data.

Verification performed for this change: `docker compose config --quiet`, Python syntax parsing, and `git diff --check` all passed. Runtime startup and persistence could not be verified in this environment: `docker compose up --build -d` failed because the Docker Desktop Linux Engine pipe (`//./pipe/dockerDesktopLinuxEngine`) is unavailable. Start Docker Desktop and run the commands above to complete the runtime check.
