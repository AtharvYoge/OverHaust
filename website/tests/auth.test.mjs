import assert from "node:assert/strict";
import test from "node:test";
import { updateApplicationStatus } from "../src/server/applications.mjs";
import { createAdmin, login, logout, requireSession, sessionFromToken } from "../src/server/auth.mjs";
import { withSite } from "./helpers.mjs";

test("there is no default admin and a weak password is refused", async () => {
  await withSite(async () => {
    assert.throws(() => createAdmin("owner@example.com", "password"), /12 characters|too easy/);
    assert.throws(() => createAdmin("owner@example.com", "admin"), /too easy|12 characters/);
    assert.equal(sessionFromToken("anything"), null);
    assert.throws(() => requireSession(""), /unauthorized/);
  });
});

test("login fails closed and a real session can change an application", async () => {
  await withSite(async () => {
    createAdmin("owner@example.com", "correct-horse-battery");
    const bad = login("owner@example.com", "wrong-horse-battery", "203.0.113.9");
    assert.equal(bad.ok, false);
    assert.equal(bad.code, "invalid_login");
    const good = login("owner@example.com", "correct-horse-battery", "203.0.113.9");
    assert.equal(good.ok, true);
    const session = requireSession(good.sessionId);
    assert.equal(session.email, "owner@example.com");
    assert.throws(() => requireSession("not-a-session"), /unauthorized/);
    const { createApplication } = await import("../src/server/applications.mjs");
    await createApplication(
      {
        email: "builder@example.com",
        role: "indie",
        agent: "cursor",
        use_case: "",
        issued_at: String(Date.now() - 5000),
      },
      "203.0.113.4",
    );
    assert.throws(() => updateApplicationStatus("", 1, "approved"), /unauthorized/);
    const changed = updateApplicationStatus(good.sessionId, 1, "approved");
    assert.equal(changed.ok, true);
    logout(good.sessionId);
    assert.equal(sessionFromToken(good.sessionId), null);
  });
});

test("bootstrap does nothing with a weak password and never invents an admin", async () => {
  await withSite(async () => {
    process.env.BOOTSTRAP_ADMIN_EMAIL = "owner@example.com";
    process.env.BOOTSTRAP_ADMIN_PASSWORD = "admin";
    const { getDb } = await import("../src/server/db.mjs");
    const database = getDb();
    const count = database.prepare("SELECT COUNT(*) AS n FROM admins").get().n;
    assert.equal(count, 0);
  });
});
