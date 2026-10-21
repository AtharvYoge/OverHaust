import { createMessage } from "@/server/messages.mjs";
import { addressOf, formResponse, guardForm, publicError, readForm } from "@/lib/http";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const parsed = await readForm(request);
  if (parsed.error) return formResponse(request, { ok: false, code: parsed.error }, "/contact");
  const blocked = guardForm(request, parsed.data);
  if (blocked) return formResponse(request, { ok: false, code: blocked }, "/contact");
  try {
    const result = await createMessage(parsed.data, addressOf(request));
    return formResponse(request, result, "/contact");
  } catch (error) {
    return formResponse(request, publicError(error), "/contact");
  }
}
