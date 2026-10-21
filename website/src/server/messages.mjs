import { requireSession } from "./auth.mjs";
import { audit, getDb } from "./db.mjs";
import { hashIp } from "./ip.mjs";
import { log } from "./logger.mjs";
import { allow } from "./rate-limit.mjs";
import { validateContact } from "./validate.mjs";

const HOUR = 60 * 60 * 1000;

export function createMessage(input, ip, now = Date.now()) {
  const database = getDb();
  const { errors, value } = validateContact(input);
  if (Object.keys(errors).length) return { ok: false, code: "invalid", fieldErrors: errors };
  if (!allow(database, `contact:${hashIp(ip)}`, 8, HOUR, now)) {
    log("rate_limited", { bucket: "contact" });
    return { ok: false, code: "rate_limited" };
  }
  if (typeof input.company_website === "string" && input.company_website.trim()) {
    log("honeypot_rejected", { bucket: "contact" });
    return { ok: true, code: "contact_saved" };
  }
  const issued = Number(input.issued_at);
  if (!Number.isFinite(issued) || now - issued < 1000 || now - issued > 2 * HOUR) {
    log("timing_rejected", { bucket: "contact" });
    return { ok: true, code: "contact_saved" };
  }
  try {
    const info = database
      .prepare(
        "INSERT INTO contact_messages (kind, email, name, body, created_at, ip_hash) VALUES (?, ?, ?, ?, ?, ?)",
      )
      .run(value.kind, value.email, value.name || null, value.body, new Date(now).toISOString(), hashIp(ip));
    audit(database, `message_created id=${info.lastInsertRowid} kind=${value.kind}`);
    log("message_created", { kind: value.kind });
    return { ok: true, code: "contact_saved" };
  } catch {
    log("message_save_failed");
    return { ok: false, code: "contact_failed" };
  }
}

export function listMessages(sessionToken) {
  requireSession(sessionToken);
  return getDb()
    .prepare("SELECT id, kind, email, name, body, created_at, read_at FROM contact_messages ORDER BY id DESC")
    .all();
}

export function markMessageRead(sessionToken, id) {
  requireSession(sessionToken);
  if (!Number.isInteger(id)) return { ok: false, code: "invalid" };
  const result = getDb()
    .prepare("UPDATE contact_messages SET read_at = ? WHERE id = ? AND read_at IS NULL")
    .run(new Date().toISOString(), id);
  log("message_read");
  return { ok: true, changes: result.changes };
}

export function deleteMessage(sessionToken, id) {
  requireSession(sessionToken);
  if (!Number.isInteger(id)) return { ok: false, code: "invalid" };
  const database = getDb();
  const result = database.prepare("DELETE FROM contact_messages WHERE id = ?").run(id);
  if (!result.changes) return { ok: false, code: "invalid" };
  audit(database, `message_deleted id=${id}`);
  log("message_deleted");
  return { ok: true };
}
