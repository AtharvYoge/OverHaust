import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { createApplication, listApplications } from "../src/server/applications.mjs";
import { closeDb } from "../src/server/db.mjs";
import { setMailerForTests } from "../src/server/email.mjs";
import { setLogWriter, log } from "../src/server/logger.mjs";
import { outcomeMessage } from "../src/server/outcomes.mjs";
import { tokensMatch } from "../src/server/ip.mjs";
import { betaInput, withSite } from "./helpers.mjs";

test("a mail failure still saves the request and does not claim delivery", async () => {
  await withSite(async () => {
    setMailerForTests(async () => "failed");
    const result = await createApplication(betaInput(), "203.0.113.30");
    assert.equal(result.code, "saved_mail_failed");
    const message = outcomeMessage(result.code);
    assert.equal(message.includes("did not send"), true);
    assert.equal(/delivered|we sent/i.test(message), false);
    const { createAdmin, login } = await import("../src/server/auth.mjs");
    createAdmin("owner@example.com", "correct-horse-battery");
    const session = login("owner@example.com", "correct-horse-battery", "203.0.113.30");
    assert.equal(listApplications(session.sessionId)[0].status, "pending");
  });
});

test("a missing database reports a useful error without sqlite details", async () => {
  const dir = mkdtempSync(path.join(tmpdir(), "oh-block-"));
  const blocker = path.join(dir, "not-a-directory");
  writeFileSync(blocker, "nope");
  process.env.SITE_DATABASE_PATH = path.join(blocker, "site.db");
  process.env.NODE_ENV = "test";
  closeDb();
  await assert.rejects(async () => {
    const { getDb } = await import("../src/server/db.mjs");
    getDb();
  }, /Could not open the site database/);
  closeDb();
});

test("csrf tokens must match exactly", () => {
  assert.equal(tokensMatch("abc", "abc"), true);
  assert.equal(tokensMatch("abc", "abd"), false);
  assert.equal(tokensMatch("abc", "abcd"), false);
  assert.equal(tokensMatch("", ""), false);
});

test("logs drop emails, passwords, and message text", () => {
  const lines = [];
  setLogWriter((line) => lines.push(line));
  log("unit", {
    email: "secret@example.com",
    password: "hunter2hunter2",
    body: "private note",
    token: "abcdef",
    bucket: "beta",
  });
  setLogWriter((line) => process.stdout.write(line + "\n"));
  const text = lines.join("\n");
  assert.equal(text.includes("secret@example.com"), false);
  assert.equal(text.includes("hunter2"), false);
  assert.equal(text.includes("private note"), false);
  assert.equal(text.includes("abcdef"), false);
  assert.equal(text.includes("beta"), true);
});
