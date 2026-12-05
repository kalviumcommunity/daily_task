# Day 11 - Redis caching for the IoT energy dashboard

The implementation extends the Day-6 app in [day-6-iot-energy-dashboard](../day-6-iot-energy-dashboard/). It cache-asides the dashboard's read-heavy `GET /readings` endpoint, which the page refreshes every five seconds.

## Cache design

- **Key:** `iot:readings:latest:100:v1` for the latest 100 readings.
- **TTL:** 10 seconds.
- **Miss:** query PostgreSQL, write the result to Redis, and return the database result.
- **Invalidation:** after `POST /readings` commits, delete the key. If Redis is unavailable, log the cache failure and continue serving from PostgreSQL; TTL bounds stale data when invalidation fails or a concurrent in-flight read repopulates an older value.

```text
GET /readings -> Redis GET
                 | hit: return cached readings
                 | miss/error: PostgreSQL SELECT -> return, then cache
POST /readings -> PostgreSQL INSERT/COMMIT -> Redis DEL readings key
```

## API example

```powershell
Invoke-RestMethod http://localhost:8080/readings
```

From `day-6-iot-energy-dashboard`, run `python -m unittest discover -s tests -p "test*.py"` to verify behavior. The cache test checks database-loader calls: cold read = 1, following warm read = 0 additional, and a read after invalidation = 1 additional. It also checks the configured TTL and database fallback when Redis is unavailable.
