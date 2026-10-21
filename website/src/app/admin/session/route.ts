import { NextResponse } from "next/server";
import { login } from "@/server/auth.mjs";
import { addressOf, formResponse, guardForm, publicError, readForm, sessionCookie } from "@/lib/http";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const parsed = await readForm(request);
  if (parsed.error) return formResponse(request, { ok: false, code: parsed.error }, "/admin/login");
  const blocked = guardForm(request, parsed.data);
  if (blocked) return formResponse(request, { ok: false, code: blocked }, "/admin/login");
  try {
    const result = login(parsed.data.email || "", parsed.data.password || "", addressOf(request));
    if (!result.ok || !result.sessionId) {
      return formResponse(request, { ok: false, code: result.code || "invalid_login" }, "/admin/login");
    }
    const cookie = sessionCookie(result.sessionId);
    const json = (request.headers.get("accept") || "").includes("application/json");
    const response = json
      ? NextResponse.json({ ok: true, code: "signed_in" })
      : NextResponse.redirect(new URL("/admin", request.url), 303);
    response.cookies.set(cookie.name, cookie.value, cookie.options);
    return response;
  } catch (error) {
    return formResponse(request, publicError(error), "/admin/login");
  }
}
