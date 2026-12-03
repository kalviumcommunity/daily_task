# Day 3 — MongoDB Schema & Indexes: Fitness Coaching

Two MongoDB collections model workout plans and member progress for a fitness coaching app. The schema uses MongoDB `$jsonSchema` validators, an explicit reference strategy, and two compound indexes.

## Relationship strategy

```text
users (existing identity collection)
  ├── coach_id ──< workout_plans ──< progress_entries >── member_id
  │                   embeds bounded exercises      plan_id reference
  └───────────────────────────────────────────────────────────────┘
```

`coach_id` in a plan and `member_id` in a progress entry are `ObjectId` references to the app's existing user/identity collection. `progress_entries.plan_id` references `workout_plans._id`. Exercises are embedded in a plan because each plan owns a bounded set that is normally read with the plan. Progress is a separate collection because entries accumulate over time and are queried as analytics history; embedding them would make plan documents grow without bound. MongoDB schema validation cannot enforce cross-collection references, so the application must verify that the referenced plan exists and is available to the member before writing progress.

## Document examples

`workout_plans`:

```javascript
{
  _id: ObjectId("..."),
  coach_id: ObjectId("..."),
  title: "Foundational Strength",
  goal: "strength",
  difficulty: "beginner",
  active: true,
  exercises: [
    { name: "Goblet squat", sets: 3, reps: 10, rest_seconds: 90 }
  ],
  created_at: ISODate("2026-12-03T08:00:00Z"),
  updated_at: ISODate("2026-12-03T08:00:00Z")
}
```

`progress_entries`:

```javascript
{
  _id: ObjectId("..."),
  member_id: ObjectId("..."),
  plan_id: ObjectId("..."),
  recorded_at: ISODate("2026-12-03T08:00:00Z"),
  metrics: {
    body_weight_kg: 68.5,
    workout_completed: true,
    duration_minutes: 42
  }
}
```

The full `$jsonSchema` validators and index specifications are in [`schema.json`](schema.json). Plans require a supported fitness goal/difficulty, non-empty title, timestamps, and at least one exercise with bounded sets, reps, and rest time. Progress requires valid ObjectId references, a timestamp, and metrics with bounded weight/duration and a boolean completion flag. Both validators reject undeclared fields.

## Indexes and query trade-offs

| Index | Query improved | Trade-off |
| --- | --- | --- |
| `workout_plans`: `{ coach_id: 1, active: 1, updated_at: -1 }` (`plans_by_coach_active_recent`) | `db.workout_plans.find({ coach_id, active: true }).sort({ updated_at: -1 })` — equality on coach and active status, with newest plan first. | Uses memory/disk and adds work to inserts and updates, including changes to `active` or `updated_at`. Compound prefix order matters: it is not an efficient index for filtering only by `active` or `updated_at`. |
| `progress_entries`: `{ member_id: 1, recorded_at: -1 }` (`progress_by_member_recent`) | `db.progress_entries.find({ member_id, recorded_at: { $gte: from, $lt: to } }).sort({ recorded_at: -1 })` — one member's progress in a time window, newest first. | Uses memory/disk and adds write cost for every progress entry. It does not efficiently serve a query on `plan_id` alone because `member_id` is the leading key. |

These are the two expected read patterns: coaches browse their current plans, and members/coaches inspect a member's progress timeline.

## Apply and verify with mongosh

Requires MongoDB 6.0+ and `mongosh`. From this folder, connect to a local MongoDB instance:

```powershell
mongosh "mongodb://127.0.0.1:27017" --file apply_schema.js
mongosh "mongodb://127.0.0.1:27017" --file verify.js
```

`apply_schema.js` creates the `fitness_coaching_demo` collections (or applies strict validators to those named collections) and creates the two named indexes. `verify.js` inserts valid documents, confirms invalid goal and duration values are rejected, and checks both target query shapes produce `IXSCAN` using their named indexes. It removes only the uniquely generated sample documents afterward.

## Verification evidence

The static schema checks and environment limitation are recorded in [`evidence/verification.txt`](evidence/verification.txt). The Python test suite verifies the schema file, relationship fields, domain constraints, and exact index key order:

```powershell
python -m unittest discover -s tests -v
```

This environment has no local MongoDB server or `mongosh`, and its Docker engine is unavailable. Therefore, the static checks were run here, but the live MongoDB validator/index execution in `verify.js` still needs to be run against a MongoDB instance.
