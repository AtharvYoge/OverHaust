import assert from "node:assert/strict";
import test from "node:test";
import { validateBeta, validateContact } from "../src/server/validate.mjs";

test("beta form rejects a bad email and unknown choices", () => {
  const { errors } = validateBeta({ email: "not-an-email", role: "nope", agent: "", use_case: "" });
  assert.equal(errors.email, "Enter a valid email.");
  assert.ok(errors.role);
  assert.ok(errors.agent);
});

test("beta form accepts a normal request and normalizes email", () => {
  const { errors, value } = validateBeta({
    email: "  Builder@Example.com ",
    role: "startup",
    agent: "claude-code",
    use_case: "  a long project  ",
  });
  assert.deepEqual(errors, {});
  assert.equal(value.email, "builder@example.com");
  assert.equal(value.use_case, "a long project");
});

test("contact form requires a real note", () => {
  const { errors } = validateContact({
    email: "a@b.co",
    kind: "bug",
    name: "",
    body: "short",
  });
  assert.ok(errors.body);
});

test("contact form strips control characters", () => {
  const { errors, value } = validateContact({
    email: "a@b.co",
    kind: "feedback",
    name: "Ada\u0000",
    body: "This is a useful note about the site.",
  });
  assert.deepEqual(errors, {});
  assert.equal(value.name, "Ada");
});
