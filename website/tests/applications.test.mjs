import assert from "node:assert/strict";
import test from "node:test";
import { createApplication, countApplications, listApplications, verifyApplication } from "../src/server/applications.mjs";
import { setMailerForTests } from "../src/server/email.mjs";
import { outcomeMessage } from "../src/server/outcomes.mjs";
import { betaInput, withSite } from "./helpers.mjs";

test("a valid beta request is stored once", async () => {
  await withSite(async () => {
    const result = await createApplication(betaInput(), "203.0.113.5");
    assert.equal(result.ok, true);
    assert.equal(result.code, "saved_no_mail");
    assert.equal(outcomeMessage(result.code).includes("did not send"), true);
    assert.equal(countApplications(), 1);
    assert.throws(() => listApplications(""), /unauthorized/);
    const { createAdmin, login } = await import("../src/server/auth.mjs");
    createAdmin("owner@example.com", "correct-horse-battery");
    const session = login("owner@example.com", "correct-horse-battery", "203.0.113.5");
    const rows = listApplications(session.sessionId);
    assert.equal(rows[0].status, "pending");
    assert.equal(rows[0].email, "builder@example.com");
  });
});

test("the same email does not create a second row", async () => {
  await withSite(async () => {
    await createApplication(betaInput({ email: "A'Quote@Example.com" }), "203.0.113.5");
    const again = await createApplication(
      betaInput({ email: "a'quote@example.com", role: "student", use_case: "updated note" }),
      "203.0.113.5",
    );
    assert.equal(again.code, "duplicate");
    assert.equal(countApplications(), 1);
    const { createAdmin, login } = await import("../src/server/auth.mjs");
    createAdmin("owner@example.com", "correct-horse-battery");
    const session = login("owner@example.com", "correct-horse-battery", "203.0.113.5");
    const row = listApplications(session.sessionId)[0];
    assert.equal(row.role, "student");
    assert.equal(row.use_case, "updated note");
  });
});

test("honeypot and too-fast submits do not persist", async () => {
  await withSite(async () => {
    const honey = await createApplication(betaInput({ company_website: "https://spam.test" }), "203.0.113.8");
    const fast = await createApplication(betaInput({ email: "fast@example.com", issued_at: String(Date.now()) }), "203.0.113.8");
    assert.equal(honey.code, "saved_review");
    assert.equal(fast.code, "saved_review");
    assert.equal(countApplications(), 0);
  });
});

test("the ninth beta submit from one network is refused", async () => {
  await withSite(async () => {
    for (let i = 0; i < 8; i += 1) {
      const result = await createApplication(betaInput({ email: `person${i}@example.com` }), "198.51.100.10");
      assert.equal(result.ok, true);
    }
    const blocked = await createApplication(betaInput({ email: "extra@example.com" }), "198.51.100.10");
    assert.equal(blocked.ok, false);
    assert.equal(blocked.code, "rate_limited");
    assert.equal(countApplications(), 8);
  });
});

test("a sent confirmation can be verified and a bad link cannot", async () => {
  await withSite(async () => {
    let captured = "";
    setMailerForTests(async (mail) => {
      captured = mail.text;
      return "sent";
    });
    const result = await createApplication(betaInput(), "203.0.113.5");
    assert.equal(result.code, "saved_mail");
    assert.equal(outcomeMessage(result.code).includes("We sent"), true);
    const { createAdmin, login } = await import("../src/server/auth.mjs");
    createAdmin("owner@example.com", "correct-horse-battery");
    const session = login("owner@example.com", "correct-horse-battery", "203.0.113.5");
    assert.equal(listApplications(session.sessionId)[0].status, "pending_verification");
    const token = captured.match(/token=([a-f0-9]{64})/)[1];
    assert.equal((await verifyApplication("nope")).code, "bad_token");
    assert.equal((await verifyApplication(token)).code, "verified");
    assert.equal(listApplications(session.sessionId)[0].status, "pending");
    assert.equal((await verifyApplication(token)).code, "bad_token");
  });
});
