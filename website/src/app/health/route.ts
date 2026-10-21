import { NextResponse } from "next/server";
import { pingDb } from "@/server/db.mjs";
import { log } from "@/server/logger.mjs";

export const dynamic = "force-dynamic";

export async function GET() {
  try {
    pingDb();
    return NextResponse.json({ status: "ok" }, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    const code = typeof error === "object" && error && "code" in error ? String((error as { code?: string }).code) : "db";
    log("health_failed", { code });
    return NextResponse.json({ status: "unavailable" }, { status: 503, headers: { "Cache-Control": "no-store" } });
  }
}
