const schema = JSON.parse(cat("schema.json"));
const fitnessDb = db.getSiblingDB(schema.database);
const plans = fitnessDb.getCollection("workout_plans");
const progress = fitnessDb.getCollection("progress_entries");

const coachId = new ObjectId();
const memberId = new ObjectId();
const planId = new ObjectId();
const progressId = new ObjectId();
const invalidPlanId = new ObjectId();
const timestamp = new Date();

const plan = {
  _id: planId,
  coach_id: coachId,
  title: "Foundational Strength",
  goal: "strength",
  difficulty: "beginner",
  active: true,
  exercises: [
    { name: "Goblet squat", sets: 3, reps: 10, rest_seconds: 90 }
  ],
  created_at: timestamp,
  updated_at: timestamp
};
const entry = {
  _id: progressId,
  member_id: memberId,
  plan_id: planId,
  recorded_at: timestamp,
  metrics: {
    body_weight_kg: 68.5,
    workout_completed: true,
    duration_minutes: 42
  }
};

function findIndexNames(value, names) {
  if (value && typeof value === "object") {
    if (value.stage === "IXSCAN" && value.indexName) {
      names.push(value.indexName);
    }
    for (const child of Object.values(value)) {
      findIndexNames(child, names);
    }
  }
  return names;
}

try {
  plans.insertOne(plan);
  progress.insertOne(entry);

  let invalidPlanRejected = false;
  try {
    plans.insertOne({ ...plan, _id: invalidPlanId, goal: "teleportation" });
  } catch (error) {
    if (error.code !== 121) {
      throw error;
    }
    invalidPlanRejected = true;
  }
  if (!invalidPlanRejected) {
    throw new Error("The workout_plans validator accepted an unsupported goal.");
  }

  let invalidProgressRejected = false;
  try {
    progress.insertOne({
      ...entry,
      _id: new ObjectId(),
      metrics: { ...entry.metrics, duration_minutes: 0 }
    });
  } catch (error) {
    if (error.code !== 121) {
      throw error;
    }
    invalidProgressRejected = true;
  }
  if (!invalidProgressRejected) {
    throw new Error("The progress_entries validator accepted duration_minutes: 0.");
  }

  const planExplain = plans
    .find({ coach_id: coachId, active: true })
    .sort({ updated_at: -1 })
    .hint("plans_by_coach_active_recent")
    .explain("executionStats");
  const progressExplain = progress
    .find({
      member_id: memberId,
      recorded_at: { $gte: timestamp, $lte: timestamp }
    })
    .sort({ recorded_at: -1 })
    .hint("progress_by_member_recent")
    .explain("executionStats");

  const planIndexes = findIndexNames(planExplain.queryPlanner.winningPlan, []);
  const progressIndexes = findIndexNames(progressExplain.queryPlanner.winningPlan, []);
  if (!planIndexes.includes("plans_by_coach_active_recent")) {
    throw new Error("The workout-plan query did not use its expected index.");
  }
  if (!progressIndexes.includes("progress_by_member_recent")) {
    throw new Error("The progress query did not use its expected index.");
  }

  printjson({
    validation: {
      validDocumentsInserted: true,
      unsupportedGoalRejected: invalidPlanRejected,
      invalidDurationRejected: invalidProgressRejected
    },
    indexes: {
      workoutPlans: planIndexes,
      progressEntries: progressIndexes
    },
    executionStats: {
      workoutPlans: planExplain.executionStats,
      progressEntries: progressExplain.executionStats
    }
  });
} finally {
  plans.deleteMany({ _id: { $in: [planId, invalidPlanId] } });
  progress.deleteMany({ _id: { $in: [progressId] } });
}
