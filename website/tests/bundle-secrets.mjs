import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

function walk(dir, files = []) {
  for (const name of readdirSync(dir)) {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) walk(full, files);
    else if (/\.(js|css|html|json)$/.test(name)) files.push(full);
  }
  return files;
}

const root = path.join(process.cwd(), ".next", "static");
const blob = walk(root).map((file) => readFileSync(file, "utf8")).join("\n");
const leaks = ["scrypt$", "SITE_SECRET=", "SMTP_PASSWORD=", "correct-horse", "smoke@"];
const found = leaks.filter((item) => blob.includes(item));
if (found.length) {
  console.error("Client bundle contains sensitive markers:", found.join(", "));
  process.exit(1);
}
console.log("bundle secret scan ok");
