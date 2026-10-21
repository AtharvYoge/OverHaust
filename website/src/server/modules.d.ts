declare module "@/lib/choices.mjs" {
  export const ROLES: { value: string; label: string }[];
  export const AGENTS: { value: string; label: string }[];
  export const CONTACT_KINDS: { value: string; label: string }[];
}

declare module "@/server/applications.mjs" {
  export function createApplication(
    input: Record<string, string>,
    ip: string,
  ): Promise<{ ok: boolean; code: string; fieldErrors?: Record<string, string>; devLink?: string }>;
  export function verifyApplication(token?: string): { ok: boolean; code: string };
  export function listApplications(sessionToken: string): Array<{
    id: number;
    email: string;
    role: string;
    agent: string;
    use_case: string | null;
    status: string;
    created_at: string;
    updated_at: string;
    verified_at: string | null;
  }>;
  export function updateApplicationStatus(sessionToken: string, id: number, status: string): { ok: boolean };
  export function deleteApplication(sessionToken: string, id: number): { ok: boolean };
}

declare module "@/server/messages.mjs" {
  export function createMessage(
    input: Record<string, string>,
    ip: string,
  ): Promise<{ ok: boolean; code: string; fieldErrors?: Record<string, string> }>;
  export function listMessages(sessionToken: string): Array<{
    id: number;
    kind: string;
    email: string;
    name: string | null;
    body: string;
    created_at: string;
    read_at: string | null;
  }>;
  export function markMessageRead(sessionToken: string, id: number): { ok: boolean };
  export function deleteMessage(sessionToken: string, id: number): { ok: boolean };
}

declare module "@/server/auth.mjs" {
  export function login(email: string, password: string, ip: string): { ok: boolean; code?: string; sessionId?: string };
  export function logout(raw?: string): void;
  export function sessionFromToken(raw?: string): { adminId: number; email: string; csrf: string } | null;
  export function requireSession(raw?: string): { adminId: number; email: string; csrf: string };
}

declare module "@/server/outcomes.mjs" {
  export function outcomeMessage(code: string): string;
}

declare module "@/server/validate.mjs" {
  export const ROLES: { value: string; label: string }[];
  export const AGENTS: { value: string; label: string }[];
  export const CONTACT_KINDS: { value: string; label: string }[];
  export function choiceLabel(list: { value: string; label: string }[], value: string): string;
}

declare module "@/server/flash.mjs" {
  export function putFlash(database: unknown, payload: unknown): string;
  export function takeFlash(
    database: unknown,
    id?: string,
  ): { code: string; message: string; fieldErrors?: Record<string, string>; devLink?: string | null } | null;
}

declare module "@/server/db.mjs" {
  export function getDb(): unknown;
  export function pingDb(): boolean;
}

declare module "@/server/ip.mjs" {
  export function clientIp(headerMap: { get(name: string): string | null }): string;
  export function tokensMatch(a: string, b: string): boolean;
  export function sameOrigin(origin: string | null, host: string | null): boolean;
}

declare module "@/server/logger.mjs" {
  export function log(event: string, fields?: Record<string, string | number | boolean>): void;
}
