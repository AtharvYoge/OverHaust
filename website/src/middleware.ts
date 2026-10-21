import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { cookiesAreSecure } from "@/lib/secure-cookie";

function nonce() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  let raw = "";
  for (const byte of bytes) raw += String.fromCharCode(byte);
  return btoa(raw);
}

export function middleware(request: NextRequest) {
  const isProd = process.env.NODE_ENV === "production";
  const secure = cookiesAreSecure();
  const value = nonce();
  const script = isProd
    ? `script-src 'self' 'nonce-${value}' 'strict-dynamic'`
    : `script-src 'self' 'nonce-${value}' 'strict-dynamic' 'unsafe-eval'`;
  const directives = [
    "default-src 'self'",
    script,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ];
  if (isProd) directives.push("upgrade-insecure-requests");

  let csrf = request.cookies.get("oh_csrf")?.value;
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", value);
  if (!csrf) csrf = crypto.randomUUID().replace(/-/g, "") + crypto.randomUUID().replace(/-/g, "");
  requestHeaders.set("x-csrf-token", csrf);

  const { pathname } = request.nextUrl;
  const adminOpen = pathname === "/admin/login" || pathname === "/admin/session";
  const needsLogin = pathname.startsWith("/admin") && !adminOpen && !request.cookies.get("oh_session")?.value;
  const response = needsLogin
    ? NextResponse.redirect(new URL("/admin/login", request.url))
    : NextResponse.next({ request: { headers: requestHeaders } });

  if (!request.cookies.get("oh_csrf")) {
    response.cookies.set("oh_csrf", csrf, {
      httpOnly: true,
      sameSite: "lax",
      secure,
      path: "/",
      maxAge: 60 * 60 * 8,
    });
  }

  response.headers.set("Content-Security-Policy", directives.join("; "));
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  response.headers.set("X-Frame-Options", "DENY");
  response.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  response.headers.set("Cross-Origin-Opener-Policy", "same-origin");
  if (pathname.startsWith("/admin")) {
    response.headers.set("Cache-Control", "no-store");
    response.headers.set("X-Robots-Tag", "noindex, nofollow");
  }
  if (pathname === "/beta" || pathname === "/contact" || pathname.startsWith("/beta/")) {
    response.headers.set("Cache-Control", "no-store");
  }
  return response;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
