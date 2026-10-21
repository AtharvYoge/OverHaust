import { randomBytes, scryptSync, timingSafeEqual } from "node:crypto";

const KEY_LEN = 32;
const BLOCKED = new Set([
  "password",
  "password123",
  "admin",
  "admin123",
  "administrator",
  "changeme",
  "changeme123",
  "overhaust",
  "overhaust123",
  "letmein",
  "letmein1234",
  "123456789012",
  "qwertyuiop12",
]);

export function passwordProblems(password) {
  if (typeof password !== "string" || password.length < 12) {
    return "Password must be at least 12 characters.";
  }
  if (password.length > 200) return "Password is too long.";
  if (BLOCKED.has(password.toLowerCase())) {
    return "That password is too easy to guess.";
  }
  return null;
}

export function hashPassword(password) {
  const problem = passwordProblems(password);
  if (problem) throw new Error(problem);
  const salt = randomBytes(16);
  const hash = scryptSync(password, salt, KEY_LEN, { N: 16384, r: 8, p: 1 });
  return `scrypt$16384$8$1$${salt.toString("hex")}$${hash.toString("hex")}`;
}

export function verifyPassword(password, stored) {
  if (typeof password !== "string" || typeof stored !== "string") return false;
  const parts = stored.split("$");
  if (parts.length !== 6 || parts[0] !== "scrypt") return false;
  const n = Number(parts[1]);
  const r = Number(parts[2]);
  const p = Number(parts[3]);
  if (!n || !r || !p) return false;
  const salt = Buffer.from(parts[4], "hex");
  const expected = Buffer.from(parts[5], "hex");
  if (salt.length === 0 || expected.length === 0) return false;
  const actual = scryptSync(password, salt, expected.length, { N: n, r, p });
  if (actual.length !== expected.length) return false;
  return timingSafeEqual(actual, expected);
}
