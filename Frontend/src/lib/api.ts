/**
 * Browser-side client for the FairQuote API. Every call goes to this site's own /api/backend/* route, which adds the
 * logged-in user's token and forwards to the FastAPI backend (see src/app/api/backend/[...path]/route.ts).
 */
import { unavailableNotice } from "./intake";
import type {
  ChatMessage, ChatResult, ConfirmOutcome, ConfirmPayload, MessageKind, PendingResponse, PolicyOutcome, SessionList,
} from "./types";

const BASE = "/api/backend";

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(typeof detail === "string" ? detail : `Request failed (${status})`);
  }
}
/** 404: the session is deleted, unknown, or not this user's. */
export class SessionNotFound extends ApiError {}
/** 503: the AI service or backend could not be reached. The turn was rolled back, so the same message can be sent again. */
export class ServiceUnavailable extends ApiError {}
/** 401: the login has expired. */
export class SignedOut extends ApiError {}
/** 409: the backend is still working on an earlier message for this session. Wait, then send again. */
export class SessionBusy extends ApiError {}
/** 409 when starting a conversation: the user already has the maximum. They delete one to make room. */
export class SessionLimit extends ApiError {}

async function readDetail(res: Response): Promise<unknown> {
  try {
    return ((await res.json()) as { detail?: unknown }).detail;
  } catch {
    return undefined;
  }
}

async function failure(res: Response): Promise<ApiError> {
  const detail = await readDetail(res);
  if (res.status === 404) return new SessionNotFound(404, detail);
  if (res.status === 503) return new ServiceUnavailable(503, unavailableNotice(detail));
  if (res.status === 401) return new SignedOut(401, detail);
  if (res.status === 409) return new SessionBusy(409, detail);
  return new ApiError(res.status, detail);
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}/${path}`, init);
  if (!res.ok) throw await failure(res);
  return (await res.json()) as T;
}

const jsonInit = (method: string, body: unknown): RequestInit => ({
  method, headers: { "content-type": "application/json" }, body: JSON.stringify(body),
});

let counter = 0;
export const newId = () => `m${Date.now().toString(36)}${(counter++).toString(36)}`;

export const api = {
  async createSession(): Promise<{ session_id: string }> {
    try {
      return await call<{ session_id: string }>("sessions/create", { method: "POST" });
    } catch (e) {
      // a 409 here can only mean the limit (there is no message in progress to be busy with)
      if (e instanceof SessionBusy) throw new SessionLimit(409, e.detail);
      throw e;
    }
  },

  /** The user's conversations, newest first, and the most they may keep. */
  listSessions: () => call<SessionList>("sessions"),

  async history(sessionId: string): Promise<ChatMessage[]> {
    const body = await call<{ messages: { role: "user" | "assistant"; content: string }[] }>(
      `sessions/${sessionId}/history`);
    return body.messages.map((m) => ({ id: newId(), role: m.role, content: m.content }));
  },

  sendMessage: (sessionId: string, message: string, kind: MessageKind = "message") =>
    call<ChatResult>("chat", jsonInit("POST", { session_id: sessionId, message, kind })),

  upload(sessionId: string, message: string, file: File) {
    const form = new FormData();
    form.set("session_id", sessionId);
    form.set("message", message);
    form.set("file", file);
    return call<ChatResult>("chat/upload", { method: "POST", body: form });
  },

  /** busy: a message for this session is still being worked on. */
  status: (sessionId: string) => call<{ busy: boolean }>(`sessions/${sessionId}/status`),

  pending: (sessionId: string) => call<PendingResponse>(`sessions/${sessionId}/intake/pending`),

  /** 409 (the details changed) and 422 (a correction was refused) come back as outcomes, not exceptions. */
  async confirm(sessionId: string, payload: ConfirmPayload): Promise<ConfirmOutcome> {
    const res = await fetch(`${BASE}/sessions/${sessionId}/intake/confirm`, jsonInit("POST", payload));
    if (res.ok) return { status: 200, detail: await res.json().catch(() => ({})) };
    if (res.status === 401) throw new SignedOut(401, await readDetail(res));
    if (res.status === 404) throw new SessionNotFound(404, await readDetail(res));
    if (res.status === 503) throw new ServiceUnavailable(503, unavailableNotice(await readDetail(res)));
    return { status: res.status, detail: await readDetail(res) };
  },

  /** 404 (none yet) and 409 (stale) are normal answers here. */
  async policy(sessionId: string): Promise<PolicyOutcome> {
    const res = await fetch(`${BASE}/sessions/${sessionId}/policy`);
    if (res.ok) return { status: 200, document: await res.json() };
    if (res.status === 401) throw new SignedOut(401, await readDetail(res));
    return { status: res.status };
  },

  policyDownloadUrl: (sessionId: string) => `${BASE}/sessions/${sessionId}/policy?format=markdown`,

  /** Deletes the conversation (its details, messages and policy). Throws SessionBusy if a reply is still being written. */
  deleteSession: (sessionId: string) =>
    call<{ status: string; memory_purged?: boolean }>(`sessions/${sessionId}`, { method: "DELETE" }),
};
