export { AGENTS, CONTACT_KINDS, ROLES } from "../lib/choices.mjs";
import { AGENTS, CONTACT_KINDS, ROLES } from "../lib/choices.mjs";

const ROLE_SET = new Set(ROLES.map((item) => item.value));
const AGENT_SET = new Set(AGENTS.map((item) => item.value));
const KIND_SET = new Set(CONTACT_KINDS.map((item) => item.value));

export function cleanText(value, max) {
  if (typeof value !== "string") return "";
  return value
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, max);
}

export function normalizeEmail(value) {
  return cleanText(value || "", 254).toLowerCase();
}

export function emailError(value) {
  const email = normalizeEmail(value);
  if (email.length < 3 || email.length > 254) return "Enter a valid email.";
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return "Enter a valid email.";
  return null;
}

export function choiceLabel(list, value) {
  return list.find((item) => item.value === value)?.label || value;
}

export function validateBeta(input) {
  const errors = {};
  const email = emailError(input.email);
  if (email) errors.email = email;
  if (!ROLE_SET.has(input.role)) errors.role = "Choose the option that fits you best.";
  if (!AGENT_SET.has(input.agent)) errors.agent = "Choose the AI tool you use most.";
  const useCase = cleanText(input.use_case || "", 2000);
  if ((input.use_case || "").length > 2000) errors.use_case = "Keep this under 2000 characters.";
  return {
    errors,
    value: {
      email: normalizeEmail(input.email || ""),
      role: input.role,
      agent: input.agent,
      use_case: useCase,
    },
  };
}

export function validateContact(input) {
  const errors = {};
  const email = emailError(input.email);
  if (email) errors.email = email;
  if (!KIND_SET.has(input.kind)) errors.kind = "Choose what this message is about.";
  const name = cleanText(input.name || "", 120);
  const body = cleanText(input.body || "", 5000);
  if (!body || body.length < 10) errors.body = "Write at least a short note (10 characters).";
  if ((input.body || "").length > 5000) errors.body = "Keep the message under 5000 characters.";
  return {
    errors,
    value: {
      email: normalizeEmail(input.email || ""),
      kind: input.kind,
      name,
      body,
    },
  };
}

export function validateStatus(status) {
  return ["pending", "pending_verification", "approved", "waitlisted", "rejected"].includes(status);
}
