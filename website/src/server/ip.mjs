import { createHash, timingSafeEqual } from "node:crypto";

export function hashIp(ip) {
  const secret =
    process.env.SITE_SECRET ||
    (process.env.NODE_ENV === "production" ? "" : "dev-only-pepper");
  return createHash("sha256").update(`${secret}|${ip || "unknown"}`).digest("hex");
}

export function clientIp(headerMap) {
  const trust = process.env.TRUST_PROXY === "1";
  if (trust) {
    const forwarded = headerMap.get("x-forwarded-for") || "";
    const first = forwarded.split(",")[0]?.trim();
    if (first) return first;
  }
  return headerMap.get("x-real-ip") || "local";
}

export function tokensMatch(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  if (left.length === 0 || left.length !== right.length) return false;
  return timingSafeEqual(left, right);
}

export function sameOrigin(origin, host) {
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}
