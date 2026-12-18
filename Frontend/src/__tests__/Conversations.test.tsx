import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SID, UNAVAILABLE, chatReply, mockBackend, type Handler } from "./backend";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import Chat from "@/components/Chat";

const B = "bbbbbbbb-2222-3333-4444-555555555555";
const C = "cccccccc-2222-3333-4444-555555555555";
const WHEN = 1_797_033_600;

type Card = { session_id: string; created_at: number; preview: string | null };
const card = (id: string, preview: string | null, age = 0): Card => ({ session_id: id, created_at: WHEN - age, preview });
const pendingNone = { body: { version: "v0", pending: [] } };

/** A fake backend with a mutable list, so a refresh after a change shows the change. */
function backendWith(initial: Card[], extra: Record<string, Handler> = {}) {
  const state = { sessions: initial, limit: 5 };
  const history: Record<string, { role: string; content: string }[]> = {
    [SID]: [{ role: "user", content: "first conversation message" }, { role: "assistant", content: "first reply" }],
    [B]: [{ role: "user", content: "second conversation message" }, { role: "assistant", content: "second reply" }],
    [C]: [{ role: "user", content: "third conversation message" }],
  };
  const routes: Record<string, Handler> = {
    "GET sessions": () => ({ body: { sessions: state.sessions, limit: state.limit } }),
    "POST sessions/create": { body: { session_id: SID } },
    "POST chat": chatReply("ok"),
  };
  for (const id of [SID, B, C]) {
    routes[`GET sessions/${id}/history`] = () => ({ body: { messages: history[id] } });
    routes[`GET sessions/${id}/intake/pending`] = pendingNone;
    routes[`GET sessions/${id}/status`] = { body: { busy: false } };
    routes[`DELETE sessions/${id}`] = () => { state.sessions = state.sessions.filter((s) => s.session_id !== id); return { body: { status: "deleted" } }; };
  }
  return { state, backend: mockBackend({ ...routes, ...extra }) };
}

async function open(initial: Card[], extra: Record<string, Handler> = {}) {
  const ctx = backendWith(initial, extra);
  const user = userEvent.setup();
  render(<Chat userLabel="Guest" />);
  await waitFor(() => expect(screen.queryByText(/Starting your conversation/)).not.toBeInTheDocument());
  return { ...ctx, user };
}

const sidebar = () => within(screen.getByRole("complementary", { name: "Conversations" }));

beforeEach(() => {
  router.replace.mockClear();
});

describe("opening the app with conversations already saved", () => {
  it("shows them as cards and resumes the latest instead of making a new one", async () => {
    const { backend } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    expect(await screen.findByText("first reply")).toBeInTheDocument();             // the latest one is open
    expect(backend.to("POST sessions/create")).toHaveLength(0);
    expect(window.location.search).toBe(`?sid=${SID}`);
    expect(await sidebar().findByText("second conversation message")).toBeInTheDocument();
    expect(sidebar().getByText("2 of 5 conversations")).toBeInTheDocument();
  });

  it("starts the first conversation when there are none", async () => {
    const { backend } = await open([]);
    expect(backend.to("POST sessions/create")).toHaveLength(1);
    expect(sidebar().getByText("No conversations yet.")).toBeInTheDocument();
  });
});

describe("switching between conversations", () => {
  it("loads the other conversation's history and moves the URL", async () => {
    const { user } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    await screen.findByText("first reply");
    await user.click(await sidebar().findByRole("button", { name: /^second conversation message/ }));
    expect(await screen.findByText("second reply")).toBeInTheDocument();
    expect(screen.queryByText("first reply")).toBeNull();
    expect(window.location.search).toBe(`?sid=${B}`);
  });

  it("says so and refreshes the list when that conversation has gone", async () => {
    const { user, backend } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    await screen.findByText("first reply");
    backend.set(`GET sessions/${B}/history`, { status: 404, body: { detail: "Session not found" } });
    await user.click(await sidebar().findByRole("button", { name: /^second conversation message/ }));
    expect(await screen.findByText(/no longer available/)).toBeInTheDocument();
    expect(window.location.search).toBe(`?sid=${SID}`);
  });

  it("cannot switch away while a reply is being written", async () => {
    let release = () => {};
    const gate = new Promise<void>((r) => { release = r; });
    const { user } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)], {
      "POST chat": async () => { await gate; return chatReply("done"); },
    });
    await screen.findByText("first reply");
    await user.type(screen.getByLabelText("Your message"), "hello there");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(sidebar().getByRole("button", { name: /^second conversation message/ })).toBeDisabled());
    expect(sidebar().getByRole("button", { name: "+ New conversation" })).toBeDisabled();
    release();
    expect(await screen.findByText("done")).toBeInTheDocument();
    await waitFor(() => expect(sidebar().getByRole("button", { name: /^second conversation message/ })).toBeEnabled());
  });

  it("gives a conversation its card title after the first message", async () => {
    const { state, user } = await open([]);
    expect(sidebar().getByText("No conversations yet.")).toBeInTheDocument();
    state.sessions = [card(SID, "I'd like a quote please")];              // what the backend now says
    await user.type(screen.getByLabelText("Your message"), "I'd like a quote please");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(await sidebar().findByText("I'd like a quote please")).toBeInTheDocument();
  });
});

describe("starting a new conversation", () => {
  it("keeps the old one in the list and opens a clean chat", async () => {
    const { state, user, backend } = await open([card(SID, "first conversation message")]);
    await screen.findByText("first reply");
    backend.set("POST sessions/create", () => { state.sessions = [card(C, null, -60), ...state.sessions]; return { body: { session_id: C, status: "created" } }; });
    await user.click(sidebar().getByRole("button", { name: "+ New conversation" }));
    await waitFor(() => expect(window.location.search).toBe(`?sid=${C}`));
    expect(screen.queryByText("first reply")).toBeNull();
    expect(await sidebar().findByText("first conversation message")).toBeInTheDocument();    // still there
    expect(sidebar().getByText("New conversation", { selector: "span" })).toBeInTheDocument();
    expect(backend.calls.some((c) => c.method === "DELETE")).toBe(false);
  });

  it("does nothing visible when the unused conversation it is handed is the one already open", async () => {
    const { user, backend } = await open([card(SID, null)]);
    backend.set(`GET sessions/${SID}/history`, { body: { messages: [] } });
    await user.type(screen.getByLabelText("Your message"), "draft");
    await user.click(sidebar().getByRole("button", { name: "+ New conversation" }));
    await waitFor(() => expect(backend.to("POST sessions/create")).toHaveLength(1));
    expect(window.location.search).toBe(`?sid=${SID}`);
    expect(screen.getByLabelText("Your message")).toHaveValue("draft");           // not reset
  });

  it("at the limit, explains why and offers the list so one can be deleted", async () => {
    const { user, backend } = await open([card(SID, "one"), card(B, "two", 1), card(C, "three", 2)]);
    await screen.findByText("first reply");
    backend.set("POST sessions/create", { status: 409, body: { detail: "You have 5 conversations, which is the limit. Delete one to start a new one." } });
    await user.click(sidebar().getByRole("button", { name: "+ New conversation" }));
    expect(await screen.findByText(/which is the limit\. Delete one to start a new one/)).toBeInTheDocument();
    expect(window.location.search).toBe(`?sid=${SID}`);                                 // still where they were
    expect(screen.getByRole("complementary", { name: "Conversations" })).toHaveClass("translate-x-0");   // list opened
    expect(screen.getByText("first reply")).toBeInTheDocument();
  });
});

describe("deleting conversations", () => {
  it("deletes another conversation after confirming, and stays where you are", async () => {
    const { user, backend } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    await screen.findByText("first reply");
    await user.click(await sidebar().findByRole("button", { name: /Delete conversation: second conversation message/ }));
    await user.click(sidebar().getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(backend.to(`DELETE sessions/${B}`)).toHaveLength(1));
    await waitFor(() => expect(sidebar().queryByText("second conversation message")).toBeNull());
    expect(screen.getByText("first reply")).toBeInTheDocument();
    expect(window.location.search).toBe(`?sid=${SID}`);
  });

  it("moves to the next conversation when the open one is deleted", async () => {
    const { user } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    await screen.findByText("first reply");
    await user.click(await sidebar().findByRole("button", { name: /Delete conversation: first conversation message/ }));
    await user.click(sidebar().getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByText("second reply")).toBeInTheDocument();
    expect(screen.queryByText("first reply")).toBeNull();
    expect(window.location.search).toBe(`?sid=${B}`);
  });

  it("starts a fresh conversation when the last one is deleted", async () => {
    const { user, backend } = await open([card(SID, "first conversation message")]);
    await screen.findByText("first reply");
    backend.set("POST sessions/create", { body: { session_id: C } });
    await user.click(await sidebar().findByRole("button", { name: /Delete conversation: first conversation message/ }));
    await user.click(sidebar().getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(window.location.search).toBe(`?sid=${C}`));
    expect(screen.queryByText("first reply")).toBeNull();
    expect(backend.to("POST sessions/create")).toHaveLength(1);
  });

  it("explains when the conversation is still being answered, and keeps it", async () => {
    const { user, backend } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    await screen.findByText("first reply");
    backend.set(`DELETE sessions/${B}`, { status: 409, body: { detail: "A message is still being processed for this conversation." } });
    await user.click(await sidebar().findByRole("button", { name: /Delete conversation: second conversation message/ }));
    await user.click(sidebar().getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByText(/still being answered/)).toBeInTheDocument();
    expect(sidebar().getByText("second conversation message")).toBeInTheDocument();
    expect(window.location.search).toBe(`?sid=${SID}`);
  });

  it("does not treat an already-deleted conversation as an error", async () => {
    const { user, backend } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    await screen.findByText("first reply");
    backend.set(`DELETE sessions/${B}`, { status: 404, body: { detail: "Session not found" } });
    await user.click(await sidebar().findByRole("button", { name: /Delete conversation: second conversation message/ }));
    await user.click(sidebar().getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(backend.to(`DELETE sessions/${B}`)).toHaveLength(1));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("explains a failed delete instead of silently keeping the card", async () => {
    const { user, backend } = await open([card(SID, "first conversation message"), card(B, "second conversation message", 86_400)]);
    await screen.findByText("first reply");
    backend.set(`DELETE sessions/${B}`, { status: 503, body: { detail: UNAVAILABLE } });
    await user.click(await sidebar().findByRole("button", { name: /Delete conversation: second conversation message/ }));
    await user.click(sidebar().getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();
  });
});
