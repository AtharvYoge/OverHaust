import assert from "node:assert/strict";
import test from "node:test";
import { createMessage, deleteMessage, listMessages, markMessageRead } from "../src/server/messages.mjs";
import { withSite } from "./helpers.mjs";

function note(overrides = {}) {
  return {
    email: "person@example.com",
    kind: "bug",
    name: "Ada",
    body: "The setup guide step is unclear on the health check.",
    issued_at: String(Date.now() - 4000),
    company_website: "",
    ...overrides,
  };
}

test("support, bug, and feedback messages are stored", async () => {
  await withSite(async () => {
    for (const kind of ["support", "bug", "feedback"]) {
      const result = await createMessage(note({ kind, email: `${kind}@example.com` }), "203.0.113.20");
      assert.equal(result.code, "contact_saved");
    }
    const { createAdmin, login } = await import("../src/server/auth.mjs");
    createAdmin("owner@example.com", "correct-horse-battery");
    const session = login("owner@example.com", "correct-horse-battery", "203.0.113.20");
    assert.throws(() => listMessages(""), /unauthorized/);
    assert.equal(listMessages(session.sessionId).length, 3);
    assert.equal(markMessageRead(session.sessionId, 1).ok, true);
    assert.ok(listMessages(session.sessionId).find((row) => row.id === 1).read_at);
    assert.equal(deleteMessage(session.sessionId, 2).ok, true);
    assert.equal(listMessages(session.sessionId).length, 2);
  });
});

test("a contact honeypot is not stored", async () => {
  await withSite(async () => {
    const result = await createMessage(note({ company_website: "spam" }), "203.0.113.21");
    assert.equal(result.code, "contact_saved");
    const { createAdmin, login } = await import("../src/server/auth.mjs");
    createAdmin("owner@example.com", "correct-horse-battery");
    const session = login("owner@example.com", "correct-horse-battery", "203.0.113.21");
    assert.equal(listMessages(session.sessionId).length, 0);
  });
});
