import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { logout } from "@/server/auth.mjs";
import { guardForm, readForm } from "@/lib/http";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const parsed = await readForm(request);
  if (parsed.error || guardForm(request, parsed.data)) {
    return NextResponse.redirect(new URL("/admin/login", request.url), 303);
  }
  const jar = await cookies();
  logout(jar.get("oh_session")?.value);
  const response = NextResponse.redirect(new URL("/admin/login", request.url), 303);
  response.cookies.set("oh_session", "", { httpOnly: true, path: "/", maxAge: 0 });
  return response;
}
