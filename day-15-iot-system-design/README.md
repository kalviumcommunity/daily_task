# Day 15 - System design fundamentals: IoT energy dashboard

## Context and scope

The dashboard accepts sensor readings, stores them durably, and records an
anomaly alert when a value falls outside the configured range. It displays the
latest 100 readings and alerts. This design describes the implemented Day-6
application and Day-11 Redis extension, not a separate replacement service.

## Component-level architecture

```text
 Sensor devices                 Browser dashboard
      | POST /readings           | GET /readings, /alerts (every 5s)
      +-------------+------------+
                    v
          HTTP API :8080
          validate + threshold check
             |                  |
             | POST             | GET /readings
             v                  v
      PostgreSQL :5432 <---- Redis :6379
      readings + alerts       latest 100 readings
      durable source of truth  cache-aside, 10s TTL
             ^                  ^
             +-- read on miss --+
             |
             +-- one transaction:
                 insert reading; insert alert if anomalous
                 commit; then invalidate readings cache
```

### Responsibilities and choices

- **API:** `POST /readings` validates the sensor payload and writes the reading.
  It evaluates the configured `MIN_READING`/`MAX_READING` bounds and inserts an
  alert in the same PostgreSQL transaction when the value is anomalous.
  `GET /readings` returns the latest 100 readings; `GET /alerts` returns the
  latest 100 alerts; `GET /health` checks PostgreSQL readiness.
- **Database:** PostgreSQL stores `readings` and `alerts`. It is the durable
  source of truth; an alert row references its originating reading.
- **Cache:** Redis is justified by the dashboard polling `/readings` every five
  seconds. The cache-aside key is `iot:readings:latest:100:v1`, with a 10-second
  TTL. A successful reading commit invalidates that key. Cache failures fall
  back to PostgreSQL, so Redis is not a correctness dependency.
- **Queue:** No queue is used for recording anomaly alerts. The alert is a small
  database write that must succeed or fail atomically with its reading; an
  asynchronous consumer would risk showing a reading without its alert. If
  downstream work such as SMS/email notifications or expensive analytics is
  added, persist an outbox event in the same transaction and publish it to a
  durable queue for retryable workers. Keep the alert row itself transactional.

## API example

Submit an anomalous 125.4 W reading (assuming the default allowed range of 0–100 W):

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8080/readings `
  -ContentType 'application/json' `
  -Body '{"sensor_id":"meter-kitchen","value":125.4,"unit":"W"}'
```

The API responds `201 Created` with the inserted reading, including its
generated `id` and `recorded_at`. The transaction also adds an alert. Inspect
the results with:

```powershell
Invoke-RestMethod http://localhost:8080/readings
Invoke-RestMethod http://localhost:8080/alerts
```

## Bottleneck, failure boundary, and scaling

- **Likely bottleneck:** PostgreSQL is the synchronous durable write path for
  every sensor reading and, for anomalies, a second alert insert in the same
  transaction. At higher ingestion rates, database write/commit capacity and
  connection capacity are likely to constrain throughput before the Redis
  dashboard cache helps; the cache only reduces repeated reading queries.
- **Failure boundary:** Redis is optional. If it is unavailable, reading GETs
  query PostgreSQL and writes can still commit; failed invalidation is logged
  and the 10-second TTL bounds stale cached readings. PostgreSQL is required:
  the health endpoint returns `503` when it cannot connect, and there is no
  durable local buffer for writes during a database outage. The current API
  does not promise deduplication if a sensor retries a POST after an ambiguous
  network failure.
- **Scaling option:** For bursty multi-sensor ingestion, add a durable broker
  and worker pool fed through a PostgreSQL transactional outbox. API requests
  continue to commit readings (and anomaly alert rows) atomically, while the
  outbox enables workers to handle notifications/analytics with retries and
  horizontal consumer scaling. This avoids making Redis a write queue and
  avoids losing a notification between a database commit and message publish.

## Assumptions

1. The dashboard needs the latest 100 readings and alerts, not an unbounded
   history in each response.
2. The configured threshold check is the complete anomaly rule for this
   simulator; anomaly analysis is inexpensive and synchronous.
3. Sensor timestamps are supplied in UTC or omitted, in which case the API
   records the current UTC time.
4. PostgreSQL availability is required to acknowledge a reading because it is
   the source of truth. Redis is rebuildable and may be stale for up to its TTL
   when invalidation fails.
5. Authentication, per-sensor rate limits, and production high availability
   are outside the current simulator's scope.

## Verification evidence

From `day-6-iot-energy-dashboard`, run:

```powershell
..\.venv\Scripts\python.exe -m unittest discover -s tests -p "test*.py" -v
```

The cache tests verify that a cold request loads PostgreSQL once, a warm request
avoids another database load, invalidation causes a reload, the configured
10-second TTL is applied, and Redis connection failure falls back to the
database. The API routes, PostgreSQL transaction, threshold check, and health
behavior were cross-checked against `app/main.py`; the service topology and
health dependencies were cross-checked against `compose.yaml`.

Observed result: **2 tests passed**. The Redis-unavailable test emitted the
expected fallback warning and passed.
