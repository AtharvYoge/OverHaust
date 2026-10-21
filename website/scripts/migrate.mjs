#!/usr/bin/env node
import { getDb } from "../src/server/db.mjs";

try {
  getDb();
  console.log("Migrations applied.");
} catch (error) {
  console.error(error instanceof Error ? error.message : "Migration failed.");
  process.exit(1);
}
