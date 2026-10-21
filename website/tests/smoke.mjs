import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const port = 3456;
const base = `http://127.0.0.1:${port}`;
const dir = mkdtempSync(path.join(tmpdir(), "oh-smoke-"));
const dbPath = path.join(dir, "site.db");
const env = {
  ...process.env,
  NODE_ENV: "production",
  PORT: String(port),
  HOSTNAME: "127.0.0.1",
  SITE_URL: base,
  SITE_DATABASE_PATH: dbPath,
  SITE_SECRET: "smoke-secret-smoke-secret-smoke-secret",
  EMAIL_DEV_SHOW_LINK: "false",
};

function startServer() {
  const child = spawn(process.execPath, ["node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", String(port)], {
    cwd: process.cwd(),
    env: { ...env, SMTP_HOST: "", SMTP_FROM: "", SMTP_PASSWORD: "" },
    stdio: ["ignore", "pipe", "pipe"],
    detached: true,
  });
  let logs = "";
  child.stdout.on("data", (chunk) => { logs += chunk; });
  child.stderr.on("data", (chunk) => { logs += chunk; });
  return { child, logs: () => logs };
}

async function waitForHealth(child) {
  const started = Date.now();
  while (Date.now() - started < 30000) {
    if (child.exitCode != null) throw new Error("server exited");
    try {
      const response = await fetch(`${base}/health`);
      if (response.ok) return;
    } catch { /* retry */ }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  throw new Error("health check timed out");
}

function cookieHeader(response) {
  const raw = response.headers.getSetCookie?.() || [];
  return raw.map((item) => item.split(";")[0]).join("; ");
}

async function main() {
  const server = startServer();
  try {
    await waitForHealth(server.child);
    const pages = ["/", "/product", "/docs", "/beta", "/about", "/contact", "/privacy", "/terms", "/security"];
    for (const page of pages) {
      const response = await fetch(base + page);
      assert.equal(response.status, 200, page);
      const html = await response.text();
      assert.equal(html.includes("Join the early beta"), true, page);
    }
    const home = await (await fetch(base + "/")).text();
    const visibleHome = home
      .replace(/<script[\s\S]*?<\/script>/gi, "")
      .replace(/<style[\s\S]*?<\/style>/gi, "")
      .replace(/<details[\s\S]*?<\/details>/gi, "");
    const jargon = visibleHome.match(/sqlite|mcp|hud|sample mode|sec 01/i);
    assert.equal(jargon, null, jargon ? jargon[0] : "");
    const missing = await fetch(base + "/missing-page");
    assert.equal(missing.status, 404);
    const alpha = await fetch(base + "/alpha", { redirect: "manual" });
    assert.equal(alpha.status, 307);
    assert.equal(alpha.headers.get("location"), "/beta");
    const admin = await fetch(base + "/admin", { redirect: "manual" });
    assert.equal([302, 307].includes(admin.status), true);

    const beta = await fetch(base + "/beta");
    const betaHtml = await beta.text();
    const csrf = betaHtml.match(/name="csrf" value="([^"]+)"/)[1];
    const jar = cookieHeader(beta);
    const post = (body) => fetch(base + "/beta/submit", {
      method: "POST",
      headers: { accept: "application/json", origin: base, cookie: `${jar}; oh_csrf=${csrf}`, "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ csrf, issued_at: String(Date.now() - 5000), ...body }),
    });
    const bad = await post({ email: "nope", role: "indie", agent: "cursor" });
    assert.equal((await bad.json()).code, "invalid");
    const saved = await post({ email: "smoke@example.com", role: "indie", agent: "cursor", use_case: "A long project" });
    const savedBody = await saved.json();
    assert.equal(savedBody.code, "saved_no_mail");
    assert.equal(/sent a confirmation|delivered/i.test(savedBody.message), false);
    const again = await post({ email: "smoke@example.com", role: "student", agent: "windsurf" });
    assert.equal((await again.json()).code, "duplicate");
    const honey = await post({ email: "bot@example.com", role: "other", agent: "other", company_website: "spam" });
    assert.equal((await honey.json()).code, "saved_review");

    const contactPage = await fetch(base + "/contact");
    const contactHtml = await contactPage.text();
    const contactCsrf = contactHtml.match(/name="csrf" value="([^"]+)"/)[1];
    const contactJar = cookieHeader(contactPage);
    const note = await fetch(base + "/contact/submit", {
      method: "POST",
      headers: { accept: "application/json", origin: base, cookie: `${contactJar}; oh_csrf=${contactCsrf}`, "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ csrf: contactCsrf, issued_at: String(Date.now() - 5000), email: "person@example.com", kind: "bug", body: "The health check note is unclear." }),
    });
    assert.equal((await note.json()).code, "contact_saved");

    const blocked = await fetch(base + "/admin/update", {
      method: "POST",
      redirect: "manual",
      headers: {
        accept: "application/json",
        origin: base,
        cookie: `${jar}; oh_csrf=${csrf}; oh_session=not-a-real-session`,
        "content-type": "application/x-www-form-urlencoded",
      },
      body: new URLSearchParams({ csrf, action: "status", id: "1", status: "approved" }),
    });
    assert.equal(blocked.status, 401);

    const { createAdmin } = await import("../src/server/auth.mjs");
    process.env.SITE_DATABASE_PATH = dbPath;
    process.env.NODE_ENV = "production";
    process.env.SITE_SECRET = env.SITE_SECRET;
    createAdmin("owner@example.com", "correct-horse-battery");
    const loginPage = await fetch(base + "/admin/login");
    const loginHtml = await loginPage.text();
    const loginCsrf = loginHtml.match(/name="csrf" value="([^"]+)"/)[1];
    const loginJar = cookieHeader(loginPage);
    const signed = await fetch(base + "/admin/session", {
      method: "POST",
      headers: { accept: "application/json", origin: base, cookie: `${loginJar}; oh_csrf=${loginCsrf}`, "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ csrf: loginCsrf, email: "owner@example.com", password: "wrong-horse-battery" }),
    });
    assert.equal((await signed.json()).code, "invalid_login");
    const ok = await fetch(base + "/admin/session", {
      method: "POST",
      headers: { accept: "application/json", origin: base, cookie: `${loginJar}; oh_csrf=${loginCsrf}`, "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ csrf: loginCsrf, email: "owner@example.com", password: "correct-horse-battery" }),
    });
    const session = cookieHeader(ok);
    const list = await fetch(base + "/admin", { headers: { cookie: session } });
    const listHtml = await list.text();
    assert.equal(listHtml.includes("smoke@example.com"), true);
    assert.equal(listHtml.includes("bot@example.com"), false);
    const inbox = await fetch(base + "/admin/inbox", { headers: { cookie: session } });
    assert.equal((await inbox.text()).includes("person@example.com"), true);
    const logs = server.logs();
    assert.equal(logs.includes("smoke@example.com"), false);
    assert.equal(logs.includes("person@example.com"), false);
    console.log("smoke ok");
  } finally {
    try { process.kill(-server.child.pid, "SIGTERM"); } catch { server.child.kill("SIGTERM"); }
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
