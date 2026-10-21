import { NextResponse } from "next/server";
import { getDb } from "@/server/db.mjs";
import { putFlash } from "@/server/flash.mjs";
import { clientIp, sameOrigin, tokensMatch } from "@/server/ip.mjs";
import { log } from "@/server/logger.mjs";
import { outcomeMessage } from "@/server/outcomes.mjs";
import { cookiesAreSecure } from "@/lib/secure-cookie";

export type FormResult = {
  ok: boolean;
  code: string;
  fieldErrors?: Record<string, string>;
  devLink?: string;
};

function cookieValue(header: string, name: string) {
  const parts = header.split(";").map((part) => part.trim());
  const found = parts.find((part) => part.startsWith(`${name}=`));
  return found ? decodeURIComponent(found.slice(name.length + 1)) : "";
}

export async function readForm(request: Request) {
  const length = Number(request.headers.get("content-length") || 0);
  if (length > 20_000) return { error: "too_large" as const, data: {} };
  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return { error: "invalid" as const, data: {} };
  }
  const data: Record<string, string> = {};
  for (const [key, value] of form.entries()) {
    if (typeof value === "string") data[key] = value;
  }
  return { error: null, data };
}

export function guardForm(request: Request, data: Record<string, string>) {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  if (!origin || !sameOrigin(origin, host)) return "bad_origin";
  const csrf = cookieValue(request.headers.get("cookie") || "", "oh_csrf");
  if (!tokensMatch(csrf, data.csrf || "")) return "bad_csrf";
  return null;
}

export function addressOf(request: Request) {
  return clientIp(request.headers);
}

function wantsJson(request: Request) {
  return (request.headers.get("accept") || "").includes("application/json");
}

export function formResponse(request: Request, result: FormResult, back: string) {
  const message = outcomeMessage(result.code);
  const status = result.ok ? 200 : result.code === "unauthorized" ? 401 : result.code === "rate_limited" ? 429 : 400;
  if (wantsJson(request)) {
    return NextResponse.json(
      { ok: result.ok, code: result.code, message, fieldErrors: result.fieldErrors || {}, devLink: result.devLink || null },
      { status },
    );
  }
  try {
    const id = putFlash(getDb(), { code: result.code, message, fieldErrors: result.fieldErrors || {}, devLink: result.devLink || null });
    const response = NextResponse.redirect(new URL(back, request.url), 303);
    response.cookies.set("oh_flash", id, {
      httpOnly: true,
      sameSite: "lax",
      secure: cookiesAreSecure(),
      path: "/",
      maxAge: 600,
    });
    return response;
  } catch {
    log("flash_failed");
    return NextResponse.json({ ok: false, code: "generic_error", message: outcomeMessage("generic_error") }, { status: 500 });
  }
}

export function sessionCookie(id: string) {
  return {
    name: "oh_session",
    value: id,
    options: {
      httpOnly: true,
      sameSite: "lax" as const,
      secure: cookiesAreSecure(),
      path: "/",
      maxAge: 60 * 60 * 24 * 7,
    },
  };
}

export function publicError(error: unknown): FormResult {
  const code = typeof error === "object" && error && "code" in error ? String((error as { code?: string }).code) : "";
  if (code === "config") return { ok: false, code: "config_error" };
  if (code === "db" || code === "unauthorized") return { ok: false, code: code === "unauthorized" ? "unauthorized" : "db_error" };
  log("unhandled");
  return { ok: false, code: "generic_error" };
}
