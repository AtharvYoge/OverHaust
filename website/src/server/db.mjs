import fs from "node:fs";
import path from "node:path";
import Database from "better-sqlite3";
import { createAdmin } from "./auth.mjs";
import { log } from "./logger.mjs";

let db = null;
let bootstrapped = false;

export function databasePath() {
  if (process.env.SITE_DATABASE_PATH) return process.env.SITE_DATABASE_PATH;
  return path.join(process.cwd(), "data", "site.db");
}

function migrationsDir() {
  const candidates = [
    path.join(process.cwd(), "migrations"),
    path.join(process.cwd(), "website", "migrations"),
  ];
  return candidates.find((dir) => fs.existsSync(dir)) || null;
}

export function migrate(database) {
  database.exec(`CREATE TABLE IF NOT EXISTS schema_migrations (
    id TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
  )`);
  const dir = migrationsDir();
  if (!dir) throw new Error("Could not find the migrations folder.");
  const files = fs.readdirSync(dir).filter((name) => name.endsWith(".sql")).sort();
  const applied = new Set(
    database.prepare("SELECT id FROM schema_migrations").all().map((row) => row.id),
  );
  for (const file of files) {
    const id = file.replace(/\.sql$/, "");
    if (applied.has(id)) continue;
    database.exec(fs.readFileSync(path.join(dir, file), "utf8"));
    database
      .prepare("INSERT INTO schema_migrations (id, applied_at) VALUES (?, ?)")
      .run(id, new Date().toISOString());
  }
}

function assertProdConfig() {
  if (process.env.NODE_ENV !== "production") return;
  const secret = process.env.SITE_SECRET || "";
  if (secret.length < 32) {
    const error = new Error("SITE_SECRET must be a random string of at least 32 characters.");
    error.code = "config";
    throw error;
  }
}

function bootstrap() {
  const email = process.env.BOOTSTRAP_ADMIN_EMAIL?.trim();
  const password = process.env.BOOTSTRAP_ADMIN_PASSWORD;
  if (!email || !password) return;
  const count = db.prepare("SELECT COUNT(*) AS n FROM admins").get().n;
  if (count > 0) return;
  try {
    createAdmin(email, password);
    log("bootstrap_admin_created");
  } catch {
    log("bootstrap_admin_skipped", { reason: "invalid" });
  }
}

export function getDb() {
  if (!db) {
    assertProdConfig();
    const file = databasePath();
    try {
      fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
      db = new Database(file);
      db.pragma("foreign_keys = ON");
      db.pragma("journal_mode = WAL");
      migrate(db);
      try {
        fs.chmodSync(file, 0o600);
      } catch {
        /* some filesystems ignore chmod */
      }
    } catch (error) {
      if (error?.code === "config") throw error;
      log("db_open_failed");
      const wrapped = new Error("Could not open the site database.");
      wrapped.code = "db";
      throw wrapped;
    }
  }
  if (!bootstrapped) {
    bootstrapped = true;
    bootstrap();
  }
  return db;
}

export function pingDb() {
  getDb().prepare("SELECT 1 AS ok").get();
  return true;
}

export function closeDb() {
  if (db) db.close();
  db = null;
  bootstrapped = false;
}

export function audit(database, action) {
  const clean = String(action).replace(/[\r\n@]/g, " ").slice(0, 180);
  database.prepare("INSERT INTO audit_log (at, action) VALUES (?, ?)").run(new Date().toISOString(), clean);
}
