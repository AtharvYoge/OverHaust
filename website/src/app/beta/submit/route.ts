import { createApplication } from "@/server/applications.mjs";
import { addressOf, formResponse, guardForm, publicError, readForm } from "@/lib/http";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const parsed = await readForm(request);
  if (parsed.error) return formResponse(request, { ok: false, code: parsed.error }, "/beta");
  const blocked = guardForm(request, parsed.data);
  if (blocked) return formResponse(request, { ok: false, code: blocked }, "/beta");
  try {
    const result = await createApplication(parsed.data, addressOf(request));
    return formResponse(request, result, "/beta");
  } catch (error) {
    return formResponse(request, publicError(error), "/beta");
  }
}
