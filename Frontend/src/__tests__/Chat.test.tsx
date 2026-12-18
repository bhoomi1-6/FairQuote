import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SID, UNAVAILABLE, chatReply, mockBackend, type Handler } from "./backend";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import Chat from "@/components/Chat";
import { polling } from "@/lib/idle";

const OTHER = "99999999-8888-7777-6666-555555555555";
const PENDING = {
  version: "v1",
  pending: [
    { field: "year", value: 2018, source: "dvla" },
    { field: "engine_size", value: 1.4, source: "dvla" },
  ],
};
const POLICY = { markdown: "## Coverage\n- Accidental damage", policy_type: "COMP", generated_at: 1 };

function routes(extra: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    "GET sessions": { body: { sessions: [], limit: 5 } },
    "POST sessions/create": { body: { session_id: SID } },
    [`GET sessions/${SID}/intake/pending`]: { body: { version: "v0", pending: [] } },
    "POST chat": chatReply("Hello! Let's get you a quote."),
    ...extra,
  };
}

async function renderChat(extra: Record<string, Handler> = {}) {
  const backend = mockBackend(routes(extra));
  const user = userEvent.setup();
  render(<Chat userLabel="Guest" />);
  await waitFor(() => expect(screen.queryByText(/Starting your conversation/)).not.toBeInTheDocument());
  return { backend, user };
}

const say = async (user: ReturnType<typeof userEvent.setup>, text: string) => {
  await user.type(screen.getByLabelText("Your message"), text);
  await user.click(screen.getByRole("button", { name: "Send" }));
};

beforeEach(() => {
  router.replace.mockClear();
});

describe("starting and resuming", () => {
  it("creates a session, remembers it in the URL, and shows who is signed in", async () => {
    const { backend } = await renderChat();
    expect(backend.to("POST sessions/create")).toHaveLength(1);
    expect(window.location.search).toBe(`?sid=${SID}`);
    expect(localStorage.getItem("fairquote:session")).toBe(SID);
    expect(screen.getByText(/Guest/)).toBeInTheDocument();
  });

  it("resumes the session named in the URL and restores its messages", async () => {
    window.history.replaceState(null, "", `/?sid=${OTHER}`);
    const { backend } = await renderChat({
      [`GET sessions/${OTHER}/history`]: { body: { messages: [{ role: "user", content: "my reg is AB" }, { role: "assistant", content: "thanks" }] } },
      [`GET sessions/${OTHER}/intake/pending`]: { body: { version: "v0", pending: [] } },
    });
    expect(screen.getByText("my reg is AB")).toBeInTheDocument();
    expect(screen.getByText("thanks")).toBeInTheDocument();
    expect(backend.to("POST sessions/create")).toHaveLength(0);
  });

  it("starts a new conversation, and says so, when the remembered one is gone or not theirs", async () => {
    window.history.replaceState(null, "", `/?sid=${OTHER}`);
    await renderChat({ [`GET sessions/${OTHER}/history`]: { status: 404, body: { detail: "Session not found" } } });
    expect(screen.getByRole("status")).toHaveTextContent(/no longer available/);
    expect(window.location.search).toBe(`?sid=${SID}`);
  });

  it("does not create a second session when React renders twice", async () => {
    const { backend } = await renderChat();
    await new Promise((r) => setTimeout(r, 20));
    expect(backend.to("POST sessions/create")).toHaveLength(1);
  });

  it("sends a logged-out visitor to the login page", async () => {
    mockBackend({ "POST sessions/create": { status: 401, body: { detail: "Please sign in again" } } });
    render(<Chat userLabel="Guest" />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/login"));
  });
});

describe("chatting", () => {
  it("shows the customer's message and the assistant's Markdown reply", async () => {
    const { user, backend } = await renderChat({ "POST chat": chatReply("Your **quote** is ready:\n\n- one\n- two") });
    await say(user, "I'd like a quote");
    expect(await screen.findByText("quote", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getByText("I'd like a quote")).toBeInTheDocument();
    expect(within(screen.getByRole("log")).getAllByRole("listitem")).toHaveLength(2);
    expect(backend.to("POST chat")[0].json).toEqual({ session_id: SID, message: "I'd like a quote", kind: "message" });
  });

  it("does not render HTML or scripts from the assistant", async () => {
    const { user } = await renderChat({ "POST chat": chatReply('hi <img src=x onerror="alert(1)"><script>alert(1)</script> [bad](javascript:alert(1))') });
    await say(user, "hello");
    await screen.findByText(/^hi/);
    expect(document.querySelector("script, img")).toBeNull();
    expect(document.querySelector('a[href^="javascript"]')).toBeNull();
  });

  it("sends with Enter and keeps Shift+Enter for new lines", async () => {
    const { user, backend } = await renderChat();
    await user.type(screen.getByLabelText("Your message"), "line one{Shift>}{Enter}{/Shift}line two{Enter}");
    await screen.findByText(/Hello! Let's get you a quote/);
    expect(backend.to("POST chat")[0].json.message).toBe("line one\nline two");
  });

  it("will not send an empty message", async () => {
    await renderChat();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });
});

describe("the AI service being unreachable (503)", () => {
  function flaky() {
    let calls = 0;
    return () => (++calls === 1 ? { status: 503, body: { detail: UNAVAILABLE }, headers: { "retry-after": "5" } } : chatReply("Back again!"));
  }

  it("shows the backend's wording as a notice, not an error, and offers Resend", async () => {
    const { user } = await renderChat({ "POST chat": flaky() });
    await say(user, "comprehensive please");
    expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.getByRole("status", { name: "" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: /Resend my last message/ })).toBeInTheDocument();
  });

  it("resends the same message once, without showing it twice, and clears the notice", async () => {
    const { user, backend } = await renderChat({ "POST chat": flaky() });
    await say(user, "comprehensive please");
    await user.click(await screen.findByRole("button", { name: /Resend my last message/ }));
    expect(await screen.findByText("Back again!")).toBeInTheDocument();
    expect(screen.getAllByText("comprehensive please")).toHaveLength(1);
    expect(screen.queryByText(UNAVAILABLE)).toBeNull();
    expect(screen.queryByRole("button", { name: /Resend/ })).toBeNull();
    expect(backend.to("POST chat").map((c) => c.json.message)).toEqual(["comprehensive please", "comprehensive please"]);
  });

  it("offers Resend again if the second attempt also fails", async () => {
    const { user } = await renderChat({ "POST chat": { status: 503, body: { detail: UNAVAILABLE } } });
    await say(user, "hello");
    await user.click(await screen.findByRole("button", { name: /Resend/ }));
    expect(await screen.findAllByText(UNAVAILABLE)).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Resend/ })).toBeInTheDocument();
  });

  it("drops the Resend offer when the customer types something new", async () => {
    const { user, backend } = await renderChat({ "POST chat": flaky() });
    await say(user, "first try");
    await screen.findByRole("button", { name: /Resend/ });
    await say(user, "never mind");
    await screen.findByText("Back again!");
    expect(screen.queryByRole("button", { name: /Resend/ })).toBeNull();
    expect(backend.to("POST chat").map((c) => c.json.message)).toEqual(["first try", "never mind"]);
  });

  it("is a plain error for other failures", async () => {
    const { user } = await renderChat({ "POST chat": { status: 500, body: { detail: "The assistant could not complete this request" } } });
    await say(user, "hello");
    expect(await screen.findByRole("alert")).toHaveTextContent("The assistant could not complete this request");
    expect(screen.queryByRole("button", { name: /Resend/ })).toBeNull();
  });

  it("starts a new conversation when the session vanished", async () => {
    const { user, backend } = await renderChat({ "POST chat": { status: 404, body: { detail: "Session not found" } } });
    backend.set("POST sessions/create", { body: { session_id: OTHER } });
    backend.set(`GET sessions/${OTHER}/intake/pending`, { body: { version: "v0", pending: [] } });
    await say(user, "hello");
    expect(await screen.findByText(/no longer exists, so a new one was started/)).toBeInTheDocument();
    expect(window.location.search).toBe(`?sid=${OTHER}`);
  });
});

describe("confirming DVLA and document details", () => {
  function withCard() {
    let current: typeof PENDING | { version: string; pending: never[] } = PENDING;
    return {
      get: () => ({ body: current }),
      clear: () => { current = { version: "v2", pending: [] }; },
    };
  }

  it("shows the card with friendly labels once the lookup has run", async () => {
    const { user } = await renderChat({ [`GET sessions/${SID}/intake/pending`]: { body: PENDING } });
    await say(user, "AA02AAA");
    const card = await screen.findByRole("form", { name: "Confirm these details" });
    expect(within(card).getByLabelText("Vehicle year")).toHaveValue("2018");
    expect(within(card).getByLabelText("Engine size (litres)")).toHaveValue("1.4");
    expect(within(card).getAllByText("From your DVLA lookup")).toHaveLength(2);
  });

  it("confirms unchanged values and, when that was the last thing missing, tells the assistant as the app (not as the customer)", async () => {
    const card = withCard();
    const { user, backend } = await renderChat({
      [`GET sessions/${SID}/intake/pending`]: card.get,
      [`POST sessions/${SID}/intake/confirm`]: () => { card.clear(); return { body: { confirmed: ["year", "engine_size"], ready: true } }; },
    });
    await say(user, "AA02AAA");
    await user.click(await screen.findByRole("button", { name: "Confirm these details" }));
    await screen.findByText(/I've confirmed my details in the app\./);
    expect(backend.to(`POST sessions/${SID}/intake/confirm`)[0].json).toEqual({
      version: "v1", confirm: ["year", "engine_size"], corrections: {},
    });
    const chats = backend.to("POST chat").map((c) => c.json);
    expect(chats[1]).toEqual({ session_id: SID, message: "I've confirmed my details in the app.", kind: "app_confirmation" });
    await waitFor(() => expect(screen.queryByRole("form", { name: "Confirm these details" })).toBeNull());
  });

  it("does not start an assistant turn when other details are still missing, so it doesn't ask for them all again", async () => {
    const card = withCard();
    const { user, backend } = await renderChat({
      [`GET sessions/${SID}/intake/pending`]: card.get,
      [`POST sessions/${SID}/intake/confirm`]: () => { card.clear(); return { body: { confirmed: ["year", "engine_size"], ready: false } }; },
    });
    await say(user, "AA02AAA");
    await user.click(await screen.findByRole("button", { name: "Confirm these details" }));
    expect(await screen.findByText(/those details are confirmed/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("form", { name: "Confirm these details" })).toBeNull());
    expect(backend.to("POST chat")).toHaveLength(1);                         // only the customer's own message
    expect(screen.queryByText(/I've confirmed my details in the app\./)).toBeNull();
    expect(screen.queryByText("Thinking…")).toBeNull();
    // and they can carry on straight away with everything else, as a normal message
    await say(user, "I'm 34, a nurse, M12");
    await waitFor(() => expect(backend.to("POST chat")).toHaveLength(2));
    expect(backend.to("POST chat")[1].json).toEqual({ session_id: SID, message: "I'm 34, a nurse, M12", kind: "message" });
  });

  it("lets the customer type their other details while the card is still open", async () => {
    const { user, backend } = await renderChat({ [`GET sessions/${SID}/intake/pending`]: { body: PENDING } });
    await say(user, "AA02AAA");
    await screen.findByRole("form", { name: "Confirm these details" });
    await say(user, "I'm 34, a nurse, postcode M12");
    await waitFor(() => expect(backend.to("POST chat")).toHaveLength(2));
    expect(screen.getByRole("form", { name: "Confirm these details" })).toBeInTheDocument();   // still there to confirm
  });

  it("sends an edited value as a correction", async () => {
    const card = withCard();
    const { user, backend } = await renderChat({
      [`GET sessions/${SID}/intake/pending`]: card.get,
      [`POST sessions/${SID}/intake/confirm`]: () => { card.clear(); return { body: {} }; },
    });
    await say(user, "AA02AAA");
    const input = await screen.findByLabelText("Engine size (litres)");
    await user.clear(input);
    await user.type(input, "1.6");
    await user.click(screen.getByRole("button", { name: "Confirm these details" }));
    await waitFor(() => expect(backend.to(`POST sessions/${SID}/intake/confirm`)).toHaveLength(1));
    expect(backend.to(`POST sessions/${SID}/intake/confirm`)[0].json).toEqual({
      version: "v1", confirm: ["year"], corrections: { engine_size: 1.6 },
    });
  });

  it("keeps the card open and explains when a correction is refused (422), and tells the assistant nothing", async () => {
    const { user, backend } = await renderChat({
      [`GET sessions/${SID}/intake/pending`]: { body: PENDING },
      [`POST sessions/${SID}/intake/confirm`]: { status: 422, body: { detail: { problems: [{ field: "engine_size", kind: "invalid", reason: "engine size must be at most 10" }] } } },
    });
    await say(user, "AA02AAA");
    const input = await screen.findByLabelText("Engine size (litres)");
    await user.clear(input);
    await user.type(input, "99");
    await user.click(screen.getByRole("button", { name: "Confirm these details" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Engine size (litres): engine size must be at most 10");
    expect(screen.getByRole("form", { name: "Confirm these details" })).toBeInTheDocument();
    expect(backend.to("POST chat")).toHaveLength(1);                 // only the customer's own message
  });

  it("reloads with a notice when the details changed meanwhile (409)", async () => {
    let version = "v1";
    const { user } = await renderChat({
      [`GET sessions/${SID}/intake/pending`]: () => ({ body: { ...PENDING, version } }),
      [`POST sessions/${SID}/intake/confirm`]: () => { version = "v2"; return { status: 409, body: { detail: "changed" } }; },
    });
    await say(user, "AA02AAA");
    await user.click(await screen.findByRole("button", { name: "Confirm these details" }));
    expect(await screen.findByText(/changed while you were reviewing them/)).toBeInTheDocument();
    expect(screen.getByRole("form", { name: "Confirm these details" })).toBeInTheDocument();
  });

  it("a stale card never carries edits over to a changed set of details", async () => {
    let state = PENDING;
    const { user } = await renderChat({ [`GET sessions/${SID}/intake/pending`]: () => ({ body: state }) });
    await say(user, "AA02AAA");
    const input = await screen.findByLabelText("Vehicle year");
    await user.clear(input);
    await user.type(input, "1999");
    state = { version: "v7", pending: [{ field: "year", value: 2015, source: "dvla" }, PENDING.pending[1]] };
    await say(user, "actually a different car");
    await waitFor(() => expect(screen.getByLabelText("Vehicle year")).toHaveValue("2015"));
  });
});

describe("the policy document", () => {
  it("opens the stored document when the reply links one, and offers a download", async () => {
    const { user } = await renderChat({
      "POST chat": chatReply("Your policy is ready. See the full document below.", { documents: [{ type: "policy", url: `/sessions/${SID}/policy`, policy_type: "COMP" }] }),
      [`GET sessions/${SID}/policy`]: { body: POLICY },
    });
    await say(user, "yes give official policy doc");
    expect(await screen.findByRole("heading", { name: "Your policy document" })).toBeInTheDocument();
    expect(await screen.findByText("Accidental damage")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download/ })).toHaveAttribute("href", `/api/backend/sessions/${SID}/policy?format=markdown`);
  });

  it("does not ask for a policy until one exists or is requested", async () => {
    const { user, backend } = await renderChat();
    await say(user, "hello");
    await screen.findByText(/Hello!/);
    expect(backend.to(`GET sessions/${SID}/policy`)).toHaveLength(0);
  });

  it("opens on demand from the header, and says when there is none", async () => {
    const { user } = await renderChat({ [`GET sessions/${SID}/policy`]: { status: 404, body: {} } });
    await user.click(screen.getByRole("button", { name: "Policy document" }));
    expect(await screen.findByText("No policy document has been generated yet.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("heading", { name: "Your policy document" })).toBeNull();
  });

  it("warns instead of showing an out-of-date document (409)", async () => {
    const { user } = await renderChat({ [`GET sessions/${SID}/policy`]: { status: 409, body: {} } });
    await user.click(screen.getByRole("button", { name: "Policy document" }));
    expect(await screen.findByText(/Ask for a new policy document/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Download/ })).toBeNull();
  });
});

describe("uploading a document", () => {
  const pdf = () => new File(["%PDF-1.7"], "licence.pdf", { type: "application/pdf" });

  it("uploads the file and shows the reply and the card for what was read", async () => {
    let pending: typeof PENDING | { version: string; pending: never[] } = { version: "v0", pending: [] };
    const { user, backend } = await renderChat({
      [`GET sessions/${SID}/intake/pending`]: () => ({ body: pending }),
      "POST chat/upload": () => { pending = { version: "v3", pending: [{ field: "age", value: 41, source: "document" }] as never }; return chatReply("I read your licence.", { intake_pending: ["age"] }); },
    });
    await user.upload(screen.getByLabelText("Choose a document", { selector: "input" }), pdf());
    await user.click(screen.getByRole("button", { name: "Upload document" }));
    expect(await screen.findByText("I read your licence.")).toBeInTheDocument();
    expect(screen.getByText("📄 Uploaded: licence.pdf")).toBeInTheDocument();
    const form = backend.to("POST chat/upload")[0].form!;
    expect(form.get("session_id")).toBe(SID);
    expect((form.get("file") as File).name).toBe("licence.pdf");
    expect(await screen.findByLabelText("Age")).toHaveValue("41");
    expect(screen.getByText("From your uploaded document")).toBeInTheDocument();
  });

  it.each([
    ["notes.txt", "text/plain", 10, /PDF, PNG or JPEG/],
    ["huge.pdf", "application/pdf", 5 * 1024 * 1024, /over 4 MB/],
  ])("refuses %s before sending anything", async (name, type, size, message) => {
    const { backend } = await renderChat();
    // a person can pick "All files" in the file dialog, so the app must check too (this skips the picker's accept filter)
    const user = userEvent.setup({ applyAccept: false });
    const file = new File([new Uint8Array(size)], name, { type });
    await user.upload(screen.getByLabelText("Choose a document", { selector: "input" }), file);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(screen.queryByRole("button", { name: "Upload document" })).toBeNull();
    expect(backend.to("POST chat/upload")).toHaveLength(0);
  });

  it("shows a notice when the upload could not be processed because the service was down", async () => {
    const { user } = await renderChat({ "POST chat/upload": { status: 503, body: { detail: UNAVAILABLE } } });
    await user.upload(screen.getByLabelText("Choose a document", { selector: "input" }), pdf());
    await user.click(screen.getByRole("button", { name: "Upload document" }));
    expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Resend/ })).toBeNull();      // a file can't be resent: attach it again
  });
});

describe("new conversation and sign out", () => {
  it("starts a new conversation and keeps the old one (nothing is deleted)", async () => {
    const { user, backend } = await renderChat({
      [`GET sessions/${OTHER}/intake/pending`]: { body: { version: "v0", pending: [] } },
    });
    await say(user, "hello");
    await screen.findByText(/Hello!/);
    backend.set("POST sessions/create", { body: { session_id: OTHER } });
    await user.click(screen.getByRole("button", { name: /New conversation/ }));
    await waitFor(() => expect(window.location.search).toBe(`?sid=${OTHER}`));
    expect(screen.queryByText("hello")).toBeNull();                          // a clean chat window
    expect(backend.calls.some((c) => c.method === "DELETE")).toBe(false);    // the old conversation was not deleted
  });

  it("keeps the current conversation if a new one can't be created", async () => {
    const { user, backend } = await renderChat();
    await say(user, "hello");
    await screen.findByText(/Hello!/);
    backend.set("POST sessions/create", { status: 503, body: { detail: UNAVAILABLE } });
    await user.click(screen.getByRole("button", { name: /New conversation/ }));
    expect(await screen.findByText(UNAVAILABLE)).toBeInTheDocument();
    expect(screen.getByText("hello")).toBeInTheDocument();
    expect(window.location.search).toBe(`?sid=${SID}`);
  });

  it("signs out with a POST to the sign-out route", async () => {
    await renderChat();
    const button = screen.getByRole("button", { name: "Sign out" });
    expect(button.closest("form")).toHaveAttribute("action", "/auth/signout");
    expect(button.closest("form")).toHaveAttribute("method", "post");
  });
});


describe("a message sent while the server is still working on an earlier one (409)", () => {
  const defaults = { ...polling };
  beforeEach(() => { polling.intervalMs = 5; polling.maxMs = 400; });
  afterEach(() => { Object.assign(polling, defaults); });

  const BUSY = { status: 409, body: { detail: "A request for this session is already in progress" } };

  /** busy for the first `checks` status polls, then free */
  function busyFor(checks: number) {
    let n = 0;
    return () => ({ body: { busy: ++n <= checks } });
  }

  it("waits for the session to be free and then sends the message once, without an error", async () => {
    let chats = 0;
    const { user, backend } = await renderChat({
      "POST chat": () => (++chats === 1 ? BUSY : chatReply("Done, thanks!")),
      [`GET sessions/${SID}/status`]: busyFor(2),
    });
    await say(user, "engine size is 1L");
    expect(await screen.findByText("Done, thanks!")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();                                  // never shown as an error
    expect(screen.queryByText(/still working on your previous message/)).toBeNull(); // the waiting notice is cleared
    expect(screen.getAllByText("engine size is 1L")).toHaveLength(1);                // not shown twice
    expect(backend.to("POST chat").map((c) => c.json.message)).toEqual(["engine size is 1L", "engine size is 1L"]);
    expect(backend.to(`GET sessions/${SID}/status`).length).toBeGreaterThanOrEqual(3);
  });

  it("tells the customer it is waiting while it waits, and blocks double sends", async () => {
    let release = () => {};
    const gate = new Promise<void>((r) => { release = r; });
    let chats = 0;
    const { user } = await renderChat({
      "POST chat": () => (++chats === 1 ? BUSY : chatReply("ok")),
      [`GET sessions/${SID}/status`]: async () => { await gate; return { body: { busy: false } }; },
    });
    await say(user, "hello");
    expect(await screen.findByText(/still working on your previous message/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    release();
    expect(await screen.findByText("ok")).toBeInTheDocument();
  });

  it("keeps the message kind when it waits (an app confirmation stays an app confirmation)", async () => {
    let chats = 0;
    const { user, backend } = await renderChat({
      [`GET sessions/${SID}/intake/pending`]: { body: PENDING },
      [`POST sessions/${SID}/intake/confirm`]: { body: { ready: true } },
      "POST chat": () => (++chats === 2 ? BUSY : chatReply("ok")),
      [`GET sessions/${SID}/status`]: { body: { busy: false } },
    });
    await say(user, "AA02AAA");
    await user.click(await screen.findByRole("button", { name: "Confirm these details" }));
    await waitFor(() => expect(backend.to("POST chat").length).toBeGreaterThanOrEqual(3));
    expect(backend.to("POST chat").slice(1).map((c) => c.json.kind)).toEqual(["app_confirmation", "app_confirmation"]);
  });

  it("offers Resend when the session is still busy after the wait, and Resend works once it is free", async () => {
    let busy = true;
    const { user, backend } = await renderChat({
      "POST chat": () => (busy ? BUSY : chatReply("finally")),
      [`GET sessions/${SID}/status`]: () => ({ body: { busy } }),
    });
    await say(user, "hello");
    expect(await screen.findByText(/give it a minute, then press Resend/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    busy = false;                                                          // the server's message ended
    await user.click(screen.getByRole("button", { name: /Resend my last message/ }));
    expect(await screen.findByText("finally")).toBeInTheDocument();
    expect(screen.getAllByText("hello")).toHaveLength(1);
    expect(backend.to("POST chat").at(-1)!.json.message).toBe("hello");
  });

  it("after a page refresh, says the last message is still running and then shows its reply", async () => {
    window.history.replaceState(null, "", `/?sid=${OTHER}`);
    let finished = false;
    const { backend } = await renderChat({
      [`GET sessions/${OTHER}/history`]: () => ({ body: { messages: finished
        ? [{ role: "user", content: "engine size is 1L" }, { role: "assistant", content: "Thanks, noted the engine size." }]
        : [{ role: "user", content: "engine size is 1L" }] } }),
      [`GET sessions/${OTHER}/intake/pending`]: { body: { version: "v0", pending: [] } },
      [`GET sessions/${OTHER}/status`]: () => { const busy = !finished; finished = true; return { body: { busy } }; },
    });
    expect(await screen.findByText("Thanks, noted the engine size.")).toBeInTheDocument();
    expect(screen.queryByText(/still working on your last message/)).toBeNull();     // the notice is replaced by the history
    expect(backend.to("POST sessions/create")).toHaveLength(0);
  });

  it("does not wait at all when the session is idle after a refresh", async () => {
    window.history.replaceState(null, "", `/?sid=${OTHER}`);
    await renderChat({
      [`GET sessions/${OTHER}/history`]: { body: { messages: [{ role: "assistant", content: "hello again" }] } },
      [`GET sessions/${OTHER}/intake/pending`]: { body: { version: "v0", pending: [] } },
      [`GET sessions/${OTHER}/status`]: { body: { busy: false } },
    });
    expect(screen.getByText("hello again")).toBeInTheDocument();
    expect(screen.queryByText(/still working/)).toBeNull();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();             // disabled only because the box is empty
  });
});
