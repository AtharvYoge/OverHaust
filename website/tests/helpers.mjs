import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

export async function withSite(fn) {
  const dir = mkdtempSync(path.join(tmpdir(), "oh-site-"));
  const previous = {
    SITE_DATABASE_PATH: process.env.SITE_DATABASE_PATH,
    NODE_ENV: process.env.NODE_ENV,
    SITE_SECRET: process.env.SITE_SECRET,
    SMTP_HOST: process.env.SMTP_HOST,
    SMTP_FROM: process.env.SMTP_FROM,
    EMAIL_DEV_SHOW_LINK: process.env.EMAIL_DEV_SHOW_LINK,
    BOOTSTRAP_ADMIN_EMAIL: process.env.BOOTSTRAP_ADMIN_EMAIL,
    BOOTSTRAP_ADMIN_PASSWORD: process.env.BOOTSTRAP_ADMIN_PASSWORD,
  };
  process.env.SITE_DATABASE_PATH = path.join(dir, "site.db");
  process.env.NODE_ENV = "test";
  process.env.SITE_SECRET = "test-secret-test-secret-test-secret";
  process.env.EMAIL_DEV_SHOW_LINK = "false";
  delete process.env.SMTP_HOST;
  delete process.env.SMTP_FROM;
  delete process.env.BOOTSTRAP_ADMIN_EMAIL;
  delete process.env.BOOTSTRAP_ADMIN_PASSWORD;
  const dbMod = await import("../src/server/db.mjs");
  const emailMod = await import("../src/server/email.mjs");
  dbMod.closeDb();
  emailMod.setMailerForTests(null);
  try {
    await fn({ dbPath: process.env.SITE_DATABASE_PATH });
  } finally {
    emailMod.setMailerForTests(null);
    dbMod.closeDb();
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    rmSync(dir, { recursive: true, force: true });
  }
}

export function betaInput(overrides = {}) {
  return {
    email: "builder@example.com",
    role: "indie",
    agent: "cursor",
    use_case: "Remember a long running project",
    issued_at: String(Date.now() - 5000),
    company_website: "",
    ...overrides,
  };
}
