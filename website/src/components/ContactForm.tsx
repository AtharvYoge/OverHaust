"use client";

import { useState } from "react";
import { CONTACT_KINDS } from "@/lib/choices.mjs";

type Flash = { code: string; message: string; fieldErrors?: Record<string, string> } | null;

export function ContactForm({ csrf, issuedAt, flash }: { csrf: string; issuedAt: string; flash: Flash }) {
  const [pending, setPending] = useState(false);
  const [local, setLocal] = useState<Flash>(null);
  const view = local || flash;
  const errors = view?.fieldErrors || {};
  const bad = view && !view.code.endsWith("saved") && view.code !== "contact_saved";

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    try {
      const response = await fetch("/contact/submit", {
        method: "POST",
        body: new FormData(event.currentTarget),
        headers: { accept: "application/json" },
      });
      setLocal(await response.json());
    } catch {
      setLocal({ code: "generic_error", message: "Something went wrong. Please try again in a little while." });
    } finally {
      setPending(false);
    }
  }

  return (
    <form action="/contact/submit" method="post" onSubmit={onSubmit} className="max-w-xl space-y-5" noValidate>
      <input type="hidden" name="csrf" value={csrf} />
      <input type="hidden" name="issued_at" value={issuedAt} />
      <p className="honeypot">
        <label htmlFor="company_website">Company website</label>
        <input id="company_website" name="company_website" tabIndex={-1} autoComplete="off" />
      </p>
      {view?.message ? <p role="status" className={`border px-4 py-3 text-base ${bad ? "border-danger text-danger" : "border-line"}`}>{view.message}</p> : null}
      <label className="block text-base" htmlFor="kind">What is this about?
        <select id="kind" name="kind" defaultValue="support" className="mt-2 w-full border border-line bg-bg px-3 py-2">
          {CONTACT_KINDS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
        {errors.kind ? <span className="mt-1 block text-sm text-danger">{errors.kind}</span> : null}
      </label>
      <label className="block text-base" htmlFor="email">Email
        <input id="email" name="email" type="email" required autoComplete="email" aria-invalid={Boolean(errors.email)} className="mt-2 w-full border border-line bg-bg px-3 py-2" />
        {errors.email ? <span className="mt-1 block text-sm text-danger">{errors.email}</span> : null}
      </label>
      <label className="block text-base" htmlFor="name">Name <span className="text-muted">(optional)</span>
        <input id="name" name="name" autoComplete="name" className="mt-2 w-full border border-line bg-bg px-3 py-2" />
      </label>
      <label className="block text-base" htmlFor="body">Message
        <textarea id="body" name="body" required rows={6} maxLength={5000} aria-invalid={Boolean(errors.body)} className="mt-2 w-full border border-line bg-bg px-3 py-2" />
        {errors.body ? <span className="mt-1 block text-sm text-danger">{errors.body}</span> : null}
      </label>
      <button type="submit" disabled={pending} aria-busy={pending} className="h-12 bg-invert-bg px-5 font-mono text-[11px] font-bold uppercase tracking-[0.12em] text-invert-fg disabled:opacity-60">
        {pending ? "Sending" : "Send"}
      </button>
    </form>
  );
}
