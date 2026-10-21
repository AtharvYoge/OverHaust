import { randomBytes } from "node:crypto";

export function putFlash(database, payload) {
  const id = randomBytes(16).toString("hex");
  const expires = new Date(Date.now() + 10 * 60 * 1000).toISOString();
  database
    .prepare("INSERT INTO flashes (id, payload, expires_at) VALUES (?, ?, ?)")
    .run(id, JSON.stringify(payload), expires);
  return id;
}

export function takeFlash(database, id) {
  const now = new Date().toISOString();
  if (typeof id !== "string" || !/^[a-f0-9]{32}$/.test(id)) {
    database.prepare("DELETE FROM flashes WHERE expires_at < ?").run(now);
    return null;
  }
  const row = database.prepare("SELECT payload, expires_at FROM flashes WHERE id = ?").get(id);
  database.prepare("DELETE FROM flashes WHERE id = ? OR expires_at < ?").run(id, now);
  if (!row || row.expires_at < now) return null;
  try {
    return JSON.parse(row.payload);
  } catch {
    return null;
  }
}
