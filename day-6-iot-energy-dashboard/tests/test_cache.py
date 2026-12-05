import os
import unittest

os.environ.setdefault("DATABASE_URL", "postgresql://energy:energy@localhost/energy")

import redis

from app.main import (
    READINGS_CACHE_KEY,
    READINGS_CACHE_TTL_SECONDS,
    get_cached_readings,
    invalidate_readings_cache,
)


class MemoryCache:
    def __init__(self):
        self.values = {}
        self.ttls = {}
        self.deleted = []

    def get(self, key):
        return self.values.get(key)

    def setex(self, key, ttl, value):
        self.values[key] = value
        self.ttls[key] = ttl

    def delete(self, key):
        self.deleted.append(key)
        self.values.pop(key, None)


class ReadingsCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = MemoryCache()

    def test_miss_loads_database_hit_avoids_database_and_invalidation_reloads(self):
        rows = [{"id": 1, "sensor_id": "meter-kitchen"}]
        database_calls = []

        def load_from_database():
            database_calls.append(True)
            return rows

        cold_result = get_cached_readings(self.cache, load_from_database)
        warm_result = get_cached_readings(self.cache, load_from_database)

        self.assertEqual(cold_result, rows)
        self.assertEqual(warm_result, rows)
        self.assertEqual(len(database_calls), 1)
        self.assertEqual(self.cache.ttls[READINGS_CACHE_KEY], READINGS_CACHE_TTL_SECONDS)

        invalidate_readings_cache(self.cache)
        refreshed_result = get_cached_readings(self.cache, load_from_database)

        self.assertEqual(refreshed_result, rows)
        self.assertEqual(len(database_calls), 2)
        self.assertEqual(self.cache.deleted, [READINGS_CACHE_KEY])

    def test_redis_unavailable_falls_back_to_database(self):
        rows = [{"id": 2, "sensor_id": "meter-lobby"}]
        database_calls = []

        class UnavailableCache:
            def get(self, key):
                raise redis.ConnectionError("Redis unavailable")

        def load_from_database():
            database_calls.append(True)
            return rows

        result = get_cached_readings(UnavailableCache(), load_from_database)

        self.assertEqual(result, rows)
        self.assertEqual(len(database_calls), 1)


if __name__ == "__main__":
    unittest.main()
