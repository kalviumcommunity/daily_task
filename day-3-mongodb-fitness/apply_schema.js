const schema = JSON.parse(cat("schema.json"));
const fitnessDb = db.getSiblingDB(schema.database);

for (const [collectionName, definition] of Object.entries(schema.collections)) {
  const options = {
    validator: definition.validator,
    validationLevel: "strict",
    validationAction: "error"
  };
  const exists = fitnessDb.getCollectionInfos({ name: collectionName }).length > 0;

  if (exists) {
    fitnessDb.runCommand({ collMod: collectionName, ...options });
  } else {
    fitnessDb.createCollection(collectionName, options);
  }

  for (const index of definition.indexes) {
    fitnessDb.getCollection(collectionName).createIndex(index.keys, index.options);
  }
}

print(`Applied validators and indexes to ${schema.database}.`);
