const REDACT = new Set([
  "email",
  "message",
  "body",
  "token",
  "password",
  "authorization",
  "cookie",
  "secret",
  "use_case",
  "usecase",
  "name",
]);

let writer = (line) => {
  process.stdout.write(line + "\n");
};

export function setLogWriter(fn) {
  writer = fn;
}

export function log(event, fields = {}) {
  const safe = { t: new Date().toISOString(), event: String(event).slice(0, 80) };
  for (const [key, value] of Object.entries(fields)) {
    if (REDACT.has(key.toLowerCase())) continue;
    if (typeof value === "string") {
      if (value.includes("@") || value.length > 120) continue;
      safe[key] = value;
    } else if (typeof value === "number" || typeof value === "boolean") {
      safe[key] = value;
    }
  }
  writer(JSON.stringify(safe));
}
