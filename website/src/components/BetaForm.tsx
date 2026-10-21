"use client";

import { useState } from "react";
import { AGENTS, ROLES } from "@/lib/choices.mjs";

type Flash = {
  code: string;
  message: string;
  fieldErrors?: Record<string, string>;
  devLink?: string | null;
} | null;

export function BetaForm({ csrf, issuedAt, flash }: { csrf: string; issuedAt: string; flash: Flash }) {
  const [pending, setPending] = useState(false);
  const [local, setLocal] = useState<Flash>(null);
  const view = local || flash;
  const errors = view?.fieldErrors || {};

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    try {
      const response = await fetch("/beta/submit", {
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
    <form action="/beta/submit" method="post" onSubmit={onSubmit} className="max-w-xl space-y-5" noValidate>
      <input type="hidden" name="csrf" value={csrf} />
      <input type="hidden" name="issued_at" value={issuedAt} />
      <p className="honeypot">
        <label htmlFor="company_website">Company website</label>
        <input id="company_website" name="company_website" tabIndex={-1} autoComplete="off" />
      </p>
      {view?.message ? (
        <p role="status" className={`border px-4 py-3 text-base ${view.code === "invalid" || view.code === "rate_limited" || view.code.endsWith("error") || view.code === "bad_csrf" ? "border-danger text-danger" : "border-line text-ink"}`}>
          {view.message}
        </p>
      ) : null}
      {view?.devLink ? (
        <p className="border border-line bg-bg-sunken px-4 py-3 text-sm text-muted">
          Email is not configured. This development link is not shown in production.{" "}
          <a className="text-accent-ink underline" href={view.devLink}>Confirm this browser</a>
        </p>
      ) : null}
      <Field label="Email" name="email" type="email" error={errors.email} autoComplete="email" required />
      <Select label="What fits you best?" name="role" options={ROLES} error={errors.role} />
      <Select label="Which AI tool do you use?" name="agent" options={AGENTS} error={errors.agent} />
      <label className="block text-base text-ink" htmlFor="use_case">
        What do you want to try? <span className="text-muted">(optional)</span>
        <textarea id="use_case" name="use_case" rows={4} maxLength={2000} className="mt-2 w-full border border-line bg-bg px-3 py-2 text-base" />
      </label>
      {errors.use_case ? <p className="text-sm text-danger">{errors.use_case}</p> : null}
      <button type="submit" disabled={pending} aria-busy={pending} className="h-12 bg-invert-bg px-5 font-mono text-[11px] font-bold uppercase tracking-[0.12em] text-invert-fg disabled:opacity-60">
        {pending ? "Sending" : "Join the early beta"}
      </button>
    </form>
  );
}

function Field({ label, name, type, error, autoComplete, required }: { label: string; name: string; type: string; error?: string; autoComplete?: string; required?: boolean }) {
  return (
    <label className="block text-base text-ink" htmlFor={name}>
      {label}
      <input id={name} name={name} type={type} required={required} autoComplete={autoComplete} aria-invalid={Boolean(error)} aria-describedby={error ? `${name}-error` : undefined} className="mt-2 w-full border border-line bg-bg px-3 py-2 text-base" />
      {error ? <span id={`${name}-error`} className="mt-1 block text-sm text-danger">{error}</span> : null}
    </label>
  );
}

function Select({ label, name, options, error }: { label: string; name: string; options: { value: string; label: string }[]; error?: string }) {
  return (
    <label className="block text-base text-ink" htmlFor={name}>
      {label}
      <select id={name} name={name} defaultValue="" required aria-invalid={Boolean(error)} className="mt-2 w-full border border-line bg-bg px-3 py-2 text-base">
        <option value="" disabled>Choose one</option>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
      {error ? <span className="mt-1 block text-sm text-danger">{error}</span> : null}
    </label>
  );
}
