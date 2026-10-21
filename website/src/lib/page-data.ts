import { cookies, headers } from "next/headers";
import { getDb } from "@/server/db.mjs";
import { takeFlash } from "@/server/flash.mjs";
import { sessionFromToken } from "@/server/auth.mjs";

export async function csrfToken() {
  return (await headers()).get("x-csrf-token") || "";
}

export async function currentFlash() {
  const jar = await cookies();
  const id = jar.get("oh_flash")?.value;
  if (!id) return null;
  try {
    return takeFlash(getDb(), id);
  } catch {
    return null;
  }
}

export async function currentSession() {
  const jar = await cookies();
  try {
    return sessionFromToken(jar.get("oh_session")?.value);
  } catch {
    return null;
  }
}

export function issuedNow() {
  return String(Date.now());
}
