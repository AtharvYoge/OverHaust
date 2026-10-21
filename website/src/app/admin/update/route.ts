import { cookies } from "next/headers";
import { deleteApplication, updateApplicationStatus } from "@/server/applications.mjs";
import { deleteMessage, markMessageRead } from "@/server/messages.mjs";
import { formResponse, guardForm, publicError, readForm } from "@/lib/http";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const back = "/admin";
  const parsed = await readForm(request);
  if (parsed.error) return formResponse(request, { ok: false, code: parsed.error }, back);
  const blocked = guardForm(request, parsed.data);
  if (blocked) return formResponse(request, { ok: false, code: blocked }, back);
  const jar = await cookies();
  const session = jar.get("oh_session")?.value || "";
  const id = Number(parsed.data.id);
  const backTo = parsed.data.kind === "message" ? "/admin/inbox" : "/admin";
  try {
    if (parsed.data.action === "status") {
      const result = updateApplicationStatus(session, id, parsed.data.status || "");
      return formResponse(request, { ok: result.ok, code: result.ok ? "updated" : "invalid" }, backTo);
    }
    if (parsed.data.action === "delete-application") {
      const result = deleteApplication(session, id);
      return formResponse(request, { ok: result.ok, code: result.ok ? "updated" : "invalid" }, backTo);
    }
    if (parsed.data.action === "read") {
      markMessageRead(session, id);
      return formResponse(request, { ok: true, code: "updated" }, backTo);
    }
    if (parsed.data.action === "delete-message") {
      const result = deleteMessage(session, id);
      return formResponse(request, { ok: result.ok, code: result.ok ? "updated" : "invalid" }, backTo);
    }
    return formResponse(request, { ok: false, code: "invalid" }, backTo);
  } catch (error) {
    return formResponse(request, publicError(error), "/admin/login");
  }
}
