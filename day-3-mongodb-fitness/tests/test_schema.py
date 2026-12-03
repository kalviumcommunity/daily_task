import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class FitnessMongoSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
        cls.collections = cls.schema["collections"]

    def test_defines_two_related_collections_with_strict_validation(self):
        self.assertEqual(
            set(self.collections), {"workout_plans", "progress_entries"}
        )
        for definition in self.collections.values():
            self.assertEqual(definition["validator"]["$jsonSchema"]["bsonType"], "object")
            self.assertIs(
                definition["validator"]["$jsonSchema"]["additionalProperties"], False
            )

        plan_schema = self.collections["workout_plans"]["validator"]["$jsonSchema"]
        progress_schema = self.collections["progress_entries"]["validator"]["$jsonSchema"]
        self.assertIn("plan_id", progress_schema["required"])
        self.assertEqual(
            progress_schema["properties"]["plan_id"]["bsonType"], "objectId"
        )
        self.assertEqual(
            plan_schema["properties"]["exercises"]["bsonType"], "array"
        )

    def test_requires_exactly_two_named_compound_indexes_for_target_queries(self):
        indexes = [
            index
            for definition in self.collections.values()
            for index in definition["indexes"]
        ]
        self.assertEqual(len(indexes), 2)

        by_name = {index["options"]["name"]: index["keys"] for index in indexes}
        self.assertEqual(
            by_name["plans_by_coach_active_recent"],
            {"coach_id": 1, "active": 1, "updated_at": -1},
        )
        self.assertEqual(
            by_name["progress_by_member_recent"],
            {"member_id": 1, "recorded_at": -1},
        )

    def test_validation_captures_fitness_domain_bounds_and_enums(self):
        plan_schema = self.collections["workout_plans"]["validator"]["$jsonSchema"]
        progress_schema = self.collections["progress_entries"]["validator"]["$jsonSchema"]
        self.assertEqual(
            plan_schema["properties"]["goal"]["enum"],
            ["strength", "endurance", "mobility", "weight_management"],
        )
        self.assertEqual(
            plan_schema["properties"]["difficulty"]["enum"],
            ["beginner", "intermediate", "advanced"],
        )
        self.assertEqual(
            progress_schema["properties"]["metrics"]["properties"]["duration_minutes"][
                "minimum"
            ],
            1,
        )


if __name__ == "__main__":
    unittest.main()
