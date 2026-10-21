import { createHash, randomBytes } from "node:crypto";
import { audit, getDb } from "./db.mjs";
import { hashIp } from "./ip.mjs";
import { log } from "./logger.mjs";
import { hashPassword, passwordProblems, verifyPassword } from "./password.mjs";
import { allow } from "./rate-limit.mjs";
import { emailError, normalizeEmail } from "./validate.mjs";

const WEEK_MS = 7 * 24 * 60 * 60 * 1000;

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

export function createAdmin(email, password) {
  const emailProblem = emailError(email);
  if (emailProblem) throw new Error(emailProblem);
  const passwordProblem = passwordProblems(password);
  if (passwordProblem) throw new Error(passwordProblem);
  const database = getDb();
  const normalized = normalizeEmail(email);
  const existing = database.prepare("SELECT id FROM admins WHERE email = ?").get(normalized);
  if (existing) throw new Error("An admin with that email already exists.");
  database
    .prepare("INSERT INTO admins (email, password_hash, created_at) VALUES (?, ?, ?)")
    .run(normalized, hashPassword(password), new Date().toISOString());
  audit(database, "admin_created");
  log("admin_created");
}

export function login(email, password, ip) {
  const database = getDb();
  const bucket = `login:${hashIp(ip)}`;
  if (!allow(database, bucket, 10, 15 * 60 * 1000)) {
    log("admin_login_rate_limited");
    return { ok: false, code: "rate_limited" };
  }
  const row = database
    .prepare("SELECT id, password_hash FROM admins WHERE email = ?")
    .get(normalizeEmail(email || ""));
  const dummy =
    "scrypt$16384$8$1$" + "ab".repeat(16) + "$" + "cd".repeat(32);
  const matched = verifyPassword(password || "", row?.password_hash || dummy) && Boolean(row);
  if (!matched) {
    log("admin_login_failed");
    return { ok: false, code: "invalid_login" };
  }
  const sessionId = randomBytes(32).toString("hex");
  const csrf = randomBytes(32).toString("hex");
  const now = new Date();
  database
    .prepare(
      "INSERT INTO sessions (id_hash, admin_id, csrf_secret, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
    )
    .run(sha256(sessionId), row.id, csrf, new Date(now.getTime() + WEEK_MS).toISOString(), now.toISOString());
  audit(database, `admin_login id=${row.id}`);
  log("admin_login_ok");
  return { ok: true, sessionId, csrf };
}

export function sessionFromToken(raw) {
  if (!raw || typeof raw !== "string") return null;
  const database = getDb();
  const row = database
    .prepare(
      `SELECT s.csrf_secret, s.expires_at, a.id AS admin_id, a.email
       FROM sessions s JOIN admins a ON a.id = s.admin_id
       WHERE s.id_hash = ?`,
    )
    .get(sha256(raw));
  if (!row) return null;
  if (row.expires_at < new Date().toISOString()) return null;
  return { adminId: row.admin_id, email: row.email, csrf: row.csrf_secret };
}

export function requireSession(raw) {
  const session = sessionFromToken(raw);
  if (!session) {
    const error = new Error("unauthorized");
    error.code = "unauthorized";
    throw error;
  }
  return session;
}

export function logout(raw) {
  if (!raw) return;
  getDb().prepare("DELETE FROM sessions WHERE id_hash = ?").run(sha256(raw));
  log("admin_logout");
}
