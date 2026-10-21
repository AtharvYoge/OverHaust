import { createHash, randomBytes } from "node:crypto";
import { audit, getDb } from "./db.mjs";
import { deliverMail } from "./email.mjs";
import { hashIp } from "./ip.mjs";
import { log } from "./logger.mjs";
import { allow } from "./rate-limit.mjs";
import { requireSession } from "./auth.mjs";
import { validateBeta, validateStatus } from "./validate.mjs";

const HOUR = 60 * 60 * 1000;
const TWO_DAYS = 48 * HOUR;

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function siteUrl() {
  return (process.env.SITE_URL || "http://localhost:3000").replace(/\/$/, "");
}

function devLinkAllowed() {
  return process.env.NODE_ENV !== "production" && process.env.EMAIL_DEV_SHOW_LINK === "true";
}

export function createApplication(input, ip, now = Date.now()) {
  const database = getDb();
  const { errors, value } = validateBeta(input);
  if (Object.keys(errors).length) return { ok: false, code: "invalid", fieldErrors: errors };
  if (!allow(database, `beta:${hashIp(ip)}`, 8, HOUR, now)) {
    log("rate_limited", { bucket: "beta" });
    return { ok: false, code: "rate_limited" };
  }
  if (cleanHoney(input.company_website)) {
    log("honeypot_rejected");
    return { ok: true, code: "saved_review" };
  }
  const issued = Number(input.issued_at);
  if (!Number.isFinite(issued) || now - issued < 1000 || now - issued > 2 * HOUR) {
    log("timing_rejected");
    return { ok: true, code: "saved_review" };
  }
  const existing = database
    .prepare("SELECT id, status FROM beta_applications WHERE email = ?")
    .get(value.email);
  if (existing) {
    if (existing.status === "pending" || existing.status === "pending_verification") {
      database
        .prepare("UPDATE beta_applications SET role = ?, agent = ?, use_case = ?, updated_at = ? WHERE id = ?")
        .run(value.role, value.agent, value.use_case || null, new Date(now).toISOString(), existing.id);
    }
    audit(database, `beta_duplicate id=${existing.id}`);
    log("beta_duplicate");
    return { ok: true, code: "duplicate" };
  }
  return insertApplication(database, value, ip, now);
}

function cleanHoney(value) {
  return typeof value === "string" && value.trim() !== "";
}

function insertApplication(database, value, ip, now) {
  const token = randomBytes(32).toString("hex");
  const stamp = new Date(now).toISOString();
  const info = database
    .prepare(
      `INSERT INTO beta_applications
        (email, role, agent, use_case, status, verify_token_hash, verify_expires_at, created_at, updated_at, ip_hash)
       VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)`,
    )
    .run(
      value.email,
      value.role,
      value.agent,
      value.use_case || null,
      sha256(token),
      new Date(now + TWO_DAYS).toISOString(),
      stamp,
      stamp,
      hashIp(ip),
    );
  audit(database, `beta_created id=${info.lastInsertRowid}`);
  log("beta_created");
  return finishMail(database, info.lastInsertRowid, value.email, token);
}

async function finishMail(database, id, email, token) {
  const link = `${siteUrl()}/beta/verify?token=${token}`;
  const delivery = await deliverMail({
    to: email,
    subject: "Confirm your OverHaust early beta request",
    text: `Confirm your email to finish the early beta request:\n${link}\n\nThis link expires in two days. If you did not ask for this, ignore it.`,
  });
  if (delivery === "sent") {
    database
      .prepare("UPDATE beta_applications SET status = 'pending_verification', updated_at = ? WHERE id = ?")
      .run(new Date().toISOString(), id);
    log("beta_mail_sent");
    return { ok: true, code: "saved_mail" };
  }
  database
    .prepare(
      "UPDATE beta_applications SET status = 'pending', verify_token_hash = NULL, verify_expires_at = NULL, updated_at = ? WHERE id = ?",
    )
    .run(new Date().toISOString(), id);
  const code = delivery === "failed" ? "saved_mail_failed" : "saved_no_mail";
  log(code);
  const devLink = devLinkAllowed() && delivery !== "sent" ? link : undefined;
  if (devLink) {
    database
      .prepare("UPDATE beta_applications SET verify_token_hash = ?, verify_expires_at = ? WHERE id = ?")
      .run(sha256(token), new Date(Date.now() + TWO_DAYS).toISOString(), id);
  }
  return { ok: true, code, devLink };
}

export function verifyApplication(token) {
  if (typeof token !== "string" || !/^[a-f0-9]{64}$/.test(token)) return { ok: false, code: "bad_token" };
  const database = getDb();
  const row = database
    .prepare("SELECT id, verify_expires_at FROM beta_applications WHERE verify_token_hash = ?")
    .get(sha256(token));
  if (!row) return { ok: false, code: "bad_token" };
  if (!row.verify_expires_at || row.verify_expires_at < new Date().toISOString()) {
    return { ok: false, code: "expired" };
  }
  const stamp = new Date().toISOString();
  database
    .prepare(
      `UPDATE beta_applications
       SET status = 'pending', verified_at = ?, verify_token_hash = NULL, verify_expires_at = NULL, updated_at = ?
       WHERE id = ?`,
    )
    .run(stamp, stamp, row.id);
  audit(database, `beta_verified id=${row.id}`);
  log("beta_verified");
  return { ok: true, code: "verified" };
}

export function listApplications(sessionToken) {
  requireSession(sessionToken);
  return getDb()
    .prepare(
      "SELECT id, email, role, agent, use_case, status, created_at, updated_at, verified_at FROM beta_applications ORDER BY id DESC",
    )
    .all();
}

export function updateApplicationStatus(sessionToken, id, status) {
  requireSession(sessionToken);
  if (!validateStatus(status) || !Number.isInteger(id)) return { ok: false, code: "invalid" };
  const database = getDb();
  const result = database
    .prepare("UPDATE beta_applications SET status = ?, updated_at = ? WHERE id = ?")
    .run(status, new Date().toISOString(), id);
  if (!result.changes) return { ok: false, code: "invalid" };
  audit(database, `beta_status id=${id} to=${status}`);
  log("beta_status_changed");
  return { ok: true, code: "updated" };
}

export function deleteApplication(sessionToken, id) {
  requireSession(sessionToken);
  if (!Number.isInteger(id)) return { ok: false, code: "invalid" };
  const database = getDb();
  const result = database.prepare("DELETE FROM beta_applications WHERE id = ?").run(id);
  if (!result.changes) return { ok: false, code: "invalid" };
  audit(database, `beta_deleted id=${id}`);
  log("beta_deleted");
  return { ok: true };
}

export function countApplications() {
  return getDb().prepare("SELECT COUNT(*) AS n FROM beta_applications").get().n;
}
