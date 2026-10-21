#!/usr/bin/env node
import { createAdmin } from "../src/server/auth.mjs";

const email = process.env.ADMIN_EMAIL || "";
const password = process.env.ADMIN_PASSWORD || "";

if (!email || !password) {
  console.error("Set ADMIN_EMAIL and ADMIN_PASSWORD. This script never creates a default admin.");
  process.exit(1);
}

try {
  createAdmin(email, password);
  console.log("Admin created. Unset ADMIN_EMAIL and ADMIN_PASSWORD in the environment.");
} catch (error) {
  console.error(error instanceof Error ? error.message : "Could not create the admin.");
  process.exit(1);
}
