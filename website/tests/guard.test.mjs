import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import test from "node:test";

const BANNED =
  /sqlite|wal\b|rest\b|api|endpoint|token|heuristic|embedding|vector|schema|mcp|graph|index|retriev|latency|payload|json|cli\b|sdk|context window|llm|repo\b|spec\b|hud|sample mode|sec ?0|[0-9]{2} ?\/ ?[0-9]{2}|telemetry|local-first|memory layer|sandbox/i;

function walk(dir, files = []) {
  for (const name of readdirSync(dir)) {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) walk(full, files);
    else if (/\.(tsx|ts|css)$/.test(name)) files.push(full);
  }
  return files;
}

test("marketing copy stays free of banned jargon", () => {
  const roots = [
    "src/components/sections",
    "src/components/Nav.tsx",
    "src/components/Footer.tsx",
    "src/components/Button.tsx",
    "src/components/CtaBand.tsx",
    "src/lib/copy.ts",
    "src/app/page.tsx",
  ];
  const hits = [];
  for (const root of roots) {
    const files = statSync(root).isDirectory() ? walk(root) : [root];
    for (const file of files) {
      if (file.endsWith("ForDevelopers.tsx")) continue;
      const lines = readFileSync(file, "utf8").split("\n");
      lines.forEach((line, index) => {
        if (BANNED.test(line) && !line.trim().startsWith("//") && !line.includes("className")) {
          hits.push(`${file}:${index + 1}:${line.trim()}`);
        }
      });
    }
  }
  assert.deepEqual(hits, []);
});

test("client components do not import the server database", () => {
  const files = walk("src").filter((file) => readFileSync(file, "utf8").includes('"use client"'));
  const hits = files.filter((file) => /src\/server\/|@\/server\//.test(readFileSync(file, "utf8")));
  assert.deepEqual(hits, []);
});
