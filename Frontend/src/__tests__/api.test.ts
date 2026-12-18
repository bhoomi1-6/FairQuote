import { describe, expect, it } from "vitest";
import { ServiceUnavailable, SessionBusy, SessionLimit, SessionNotFound, SignedOut, ApiError, api } from "@/lib/api";
import { SID, UNAVAILABLE, chatReply, mockBackend } from "./backend";

describe("api client", () => {
  it("creates a session and reads history as chat messages", async () => {
    mockBackend({
      "POST sessions/create": { body: { session_id: SID } },
      [`GET sessions/${SID}/history`]: { body: { messages: [{ role: "user", content: "hi" }, { role: "assistant", content: "hello" }] } },
    });
    expect((await api.createSession()).session_id).toBe(SID);
    const history = await api.history(SID);
    expect(history.map((m) => [m.role, m.content])).toEqual([["user", "hi"], ["assistant", "hello"]]);
    expect(new Set(history.map((m) => m.id)).size).toBe(2);
  });

  it("sends a message with its kind", async () => {
    const backend = mockBackend({ "POST chat": chatReply("ok") });
    await api.sendMessage(SID, "no claims", "message");
    await api.sendMessage(SID, "confirmed", "app_confirmation");
    expect(backend.calls.map((c) => c.json)).toEqual([
      { session_id: SID, message: "no claims", kind: "message" },
      { session_id: SID, message: "confirmed", kind: "app_confirmation" },
    ]);
  });

  it("maps 409 on a chat message to SessionBusy, and reads the busy flag", async () => {
    mockBackend({
      "POST chat": { status: 409, body: { detail: "A request for this session is already in progress" } },
      [`GET sessions/${SID}/status`]: { body: { session_id: SID, busy: true, tools_count: 3 } },
    });
    await expect(api.sendMessage(SID, "hi")).rejects.toBeInstanceOf(SessionBusy);
    expect((await api.status(SID)).busy).toBe(true);
  });

  it.each([
    [404, SessionNotFound], [401, SignedOut], [500, ApiError],
  ])("maps a %s to a typed error", async (status, type) => {
    mockBackend({ [`GET sessions/${SID}/history`]: { status, body: { detail: "nope" } } });
    await expect(api.history(SID)).rejects.toBeInstanceOf(type);
  });

  it("maps 503 to ServiceUnavailable with the backend's wording to show as is", async () => {
    mockBackend({ "POST chat": { status: 503, body: { detail: UNAVAILABLE }, headers: { "retry-after": "5" } } });
    const error = await api.sendMessage(SID, "hi").catch((e) => e);
    expect(error).toBeInstanceOf(ServiceUnavailable);
    expect(error.message).toBe(UNAVAILABLE);
  });

  it("falls back to a safe 503 message when there is no detail", async () => {
    mockBackend({ "POST chat": { status: 503, body: {} } });
    const error = await api.sendMessage(SID, "hi").catch((e) => e);
    expect(error.message).toMatch(/send your last message again/);
  });

  it("returns 409 and 422 from confirm as outcomes, not exceptions", async () => {
    const backend = mockBackend({ [`POST sessions/${SID}/intake/confirm`]: { status: 409, body: { detail: "changed" } } });
    expect(await api.confirm(SID, { version: "v", confirm: ["year"], corrections: {} })).toEqual({ status: 409, detail: "changed" });
    backend.set(`POST sessions/${SID}/intake/confirm`, { status: 422, body: { detail: { problems: [] } } });
    expect((await api.confirm(SID, { version: "v", confirm: [], corrections: { a: 1 } })).status).toBe(422);
  });

  it("returns the policy outcome for 200, 404 and 409", async () => {
    const backend = mockBackend({ [`GET sessions/${SID}/policy`]: { body: { markdown: "# P", policy_type: "COMP", generated_at: 1 } } });
    expect((await api.policy(SID)).status).toBe(200);
    backend.set(`GET sessions/${SID}/policy`, { status: 404, body: {} });
    expect((await api.policy(SID)).status).toBe(404);
    backend.set(`GET sessions/${SID}/policy`, { status: 409, body: {} });
    expect((await api.policy(SID)).status).toBe(409);
  });

  it("uploads a file as multipart form data", async () => {
    const backend = mockBackend({ "POST chat/upload": chatReply("read it", { intake_pending: ["age"] }) });
    const file = new File(["%PDF-"], "licence.pdf", { type: "application/pdf" });
    await api.upload(SID, "Please extract all relevant details.", file);
    const form = backend.calls[0].form!;
    expect(form.get("session_id")).toBe(SID);
    expect((form.get("file") as File).name).toBe("licence.pdf");
  });

  it("lists conversations, and reads a delete that was refused because a reply is still running as busy", async () => {
    mockBackend({
      "GET sessions": { body: { sessions: [{ session_id: SID, created_at: 1, preview: "hi" }], limit: 5 } },
      [`DELETE sessions/${SID}`]: { status: 409, body: { detail: "still being processed" } },
    });
    expect((await api.listSessions()).sessions[0].preview).toBe("hi");
    await expect(api.deleteSession(SID)).rejects.toBeInstanceOf(SessionBusy);
  });

  it("reads a 409 when starting a conversation as hitting the limit, with the backend's wording", async () => {
    mockBackend({ "POST sessions/create": { status: 409, body: { detail: "You have 5 conversations, which is the limit." } } });
    const error = await api.createSession().catch((e) => e);
    expect(error).toBeInstanceOf(SessionLimit);
    expect(error.message).toBe("You have 5 conversations, which is the limit.");
  });

  it("deletes a conversation", async () => {
    const backend = mockBackend({ [`DELETE sessions/${SID}`]: { body: { status: "deleted", memory_purged: true } } });
    expect((await api.deleteSession(SID)).status).toBe("deleted");
    expect(backend.calls[0].method).toBe("DELETE");
  });

  it("builds the markdown download link", () => {
    expect(api.policyDownloadUrl(SID)).toBe(`/api/backend/sessions/${SID}/policy?format=markdown`);
  });
});
