"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, ServiceUnavailable, SessionBusy, SessionLimit, SessionNotFound, SignedOut, api, newId } from "@/lib/api";
import { BUSY_NOTICE, RESUMING_NOTICE, STILL_BUSY_NOTICE, waitUntilIdle } from "@/lib/idle";
import { CONFIRMED_NOTICE, FOLLOW_UP_MESSAGE, describeFailure } from "@/lib/intake";
import type { ChatMessage, ConfirmPayload, MessageKind, PendingResponse, Role, SessionSummary } from "@/lib/types";
import { Composer } from "./Composer";
import { ConfirmCard } from "./ConfirmCard";
import { MessageView } from "./MessageView";
import { PolicyViewer } from "./PolicyViewer";
import { Sidebar } from "./Sidebar";

const STORAGE_KEY = "fairquote:session";
const UPLOAD_PROMPT = "Please extract all relevant details.";
const GONE_NOTICE = "That conversation no longer exists, so a new one was started. Please send your message again.";

interface Offer { text: string; kind: MessageKind }

export default function Chat({ userLabel }: { userLabel: string }) {
  const router = useRouter();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [pending, setPending] = useState<PendingResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [offer, setOffer] = useState<Offer | null>(null);       // a message that can be sent again after a 503
  const [policyOpen, setPolicyOpen] = useState(false);
  const [policyKey, setPolicyKey] = useState(0);
  const [bootError, setBootError] = useState<string | null>(null);
  const [conversations, setConversations] = useState<SessionSummary[]>([]);
  const [limit, setLimit] = useState(5);
  const [drawerOpen, setDrawerOpen] = useState(false);          // the conversation list on small screens

  const sessionRef = useRef<string | null>(null);
  const busyRef = useRef(false);
  const booted = useRef(false);
  const endRef = useRef<HTMLDivElement>(null);

  const push = useCallback((role: Role, content: string) => {
    setMessages((list) => [...list, { id: newId(), role, content }]);
  }, []);

  const dropNotices = useCallback(() => {
    setMessages((list) => list.filter((m) => m.role !== "notice"));
  }, []);

  const adopt = useCallback((sid: string, history: ChatMessage[] = []) => {
    sessionRef.current = sid;
    setSessionId(sid);
    setMessages(history);
    setPending(null);
    setOffer(null);
    setPolicyOpen(false);
    try {
      localStorage.setItem(STORAGE_KEY, sid);
      window.history.replaceState(null, "", `?sid=${sid}`);
    } catch { /* private mode: the session simply isn't remembered */ }
  }, []);

  const refreshPending = useCallback(async (sid: string) => {
    try {
      const data = await api.pending(sid);
      if (sessionRef.current === sid) setPending(data.pending.length > 0 ? data : null);
    } catch { /* leave the card as it was */ }
  }, []);

  const refreshList = useCallback(async () => {
    try {
      const data = await api.listSessions();
      setConversations(data.sessions);
      setLimit(data.limit);
    } catch { /* keep the list as it was */ }
  }, []);

  // Reopened the page while the server is still working on the last message (it keeps going after a refresh):
  // say so, wait for it, then show the reply that appears in the history.
  const watchBusy = useCallback(async (sid: string) => {
    try {
      if (!(await api.status(sid)).busy) return;
    } catch { return; }
    push("notice", RESUMING_NOTICE);
    busyRef.current = true;
    setBusy(true);
    try {
      await waitUntilIdle(sid);
      if (sessionRef.current !== sid) return;
      setMessages(await api.history(sid));
      await refreshPending(sid);
    } catch { /* leave what is on screen */ } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [push, refreshPending]);

  const startFresh = useCallback(async (notice?: string) => {
    const { session_id } = await api.createSession();
    adopt(session_id);
    if (notice) push("notice", notice);
    void refreshList();
    return session_id;
  }, [adopt, push, refreshList]);

  // Resume the session in the URL (or the last one), or start a new one. The id is only a pointer: the backend
  // checks that this user owns it, and a 404 means "not yours or deleted", so a new one is made.
  useEffect(() => {
    if (booted.current) return;
    booted.current = true;
    (async () => {
      try {
        let wanted: string | null = null;
        try {
          wanted = new URLSearchParams(window.location.search).get("sid") ?? localStorage.getItem(STORAGE_KEY);
        } catch { /* no storage */ }
        if (!wanted) {
          // Nothing remembered in this browser: open their latest conversation rather than starting another.
          try { wanted = (await api.listSessions()).sessions[0]?.session_id ?? null; } catch { /* start a new one */ }
        }
        if (wanted) {
          try {
            const history = await api.history(wanted);
            adopt(wanted, history);
            void refreshList();
            await refreshPending(wanted);
            await watchBusy(wanted);
            return;
          } catch (e) {
            if (!(e instanceof SessionNotFound)) throw e;
          }
        }
        const sid = await startFresh(wanted ? "Your previous conversation is no longer available, so a new one was started." : undefined);
        await refreshPending(sid);
      } catch (e) {
        if (e instanceof SignedOut) { router.replace("/login"); return; }
        setBootError(e instanceof ServiceUnavailable ? e.message : "Could not start a conversation. Please try again.");
      }
    })();
  }, [adopt, refreshList, refreshPending, router, startFresh, watchBusy]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages, pending, policyOpen, busy]);

  const handleFailure = useCallback(async (e: unknown, retry: Offer | null) => {
    if (e instanceof ServiceUnavailable) {
      // The backend rolled the turn back, so the same message can simply be sent again.
      push("notice", e.message);
      setOffer(retry);
    } else if (e instanceof SessionBusy) {
      push("notice", STILL_BUSY_NOTICE);                    // it stayed busy past our wait: they can press Resend
      setOffer(retry);
    } else if (e instanceof SessionNotFound) {
      await startFresh(GONE_NOTICE);
    } else if (e instanceof SignedOut) {
      router.replace("/login");
    } else {
      push("error", e instanceof ApiError || e instanceof Error ? e.message : "Something went wrong.");
    }
  }, [push, router, startFresh]);

  const afterTurn = useCallback(async (sid: string, documents: { type: string }[]) => {
    if (documents.some((d) => d.type === "policy")) {
      setPolicyOpen(true);
      setPolicyKey((k) => k + 1);
    }
    await refreshPending(sid);
    void refreshList();                                      // the first message becomes this conversation's card title
  }, [refreshList, refreshPending]);

  const send = useCallback(async (text: string, kind: MessageKind = "message", resend = false) => {
    const sid = sessionRef.current;
    if (!sid || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setOffer(null);
    dropNotices();
    if (!resend) push("user", text);
    try {
      let result;
      try {
        result = await api.sendMessage(sid, text, kind);
      } catch (e) {
        if (!(e instanceof SessionBusy)) throw e;
        // An earlier message is still running on the server. Wait for it to end (it always does, within its
        // deadline) and then send this one once, instead of leaving the customer with an error.
        push("notice", BUSY_NOTICE);
        const idle = await waitUntilIdle(sid);
        dropNotices();
        if (!idle) throw e;
        result = await api.sendMessage(sid, text, kind);
      }
      push("assistant", result.message);
      await afterTurn(sid, result.documents ?? []);
    } catch (e) {
      await handleFailure(e, { text, kind });
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [afterTurn, dropNotices, handleFailure, push]);

  const upload = useCallback(async (file: File) => {
    const sid = sessionRef.current;
    if (!sid || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setOffer(null);
    dropNotices();
    push("user", `📄 Uploaded: ${file.name}`);
    try {
      const result = await api.upload(sid, UPLOAD_PROMPT, file);
      push("assistant", result.message);
      await afterTurn(sid, result.documents ?? []);
    } catch (e) {
      // the document is not stored on a failed turn: the customer can attach it again
      await handleFailure(e, null);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }, [afterTurn, dropNotices, handleFailure, push]);

  const confirm = useCallback(async (payload: ConfirmPayload) => {
    const sid = sessionRef.current;
    if (!sid) return { ok: false };
    try {
      const outcome = await api.confirm(sid, payload);
      if (outcome.status === 200) {
        // Only start an assistant turn if confirming was the last thing missing (so it can finalise and quote).
        // Otherwise the customer still has details to give: a turn here would only make the assistant ask for all
        // of them again, and they could not add anything alongside the confirmation.
        const ready = (outcome.detail as { ready?: boolean } | null)?.ready === true;
        if (ready) {
          await send(FOLLOW_UP_MESSAGE, "app_confirmation");
        } else {
          push("info", CONFIRMED_NOTICE);
          await refreshPending(sid);
        }
        return { ok: true };
      }
      const { message, reload } = describeFailure(outcome.status, outcome.detail);
      if (reload) {
        push("notice", message);
        await refreshPending(sid);
        return { ok: false };
      }
      return { ok: false, message };
    } catch (e) {
      await handleFailure(e, null);
      return { ok: false };
    }
  }, [handleFailure, push, refreshPending, send]);

  // Open a conversation that already exists (loads its history, which AgentCore Memory kept).
  const openSession = useCallback(async (sid: string) => {
    const history = await api.history(sid);
    adopt(sid, history);
    void refreshList();
    await refreshPending(sid);
    await watchBusy(sid);
  }, [adopt, refreshList, refreshPending, watchBusy]);

  const switchTo = useCallback(async (sid: string) => {
    if (busyRef.current || sid === sessionRef.current) return;   // not while a reply is being written
    setDrawerOpen(false);
    try {
      await openSession(sid);
    } catch (e) {
      if (e instanceof SessionNotFound) {
        push("notice", "That conversation is no longer available.");
        await refreshList();
      } else {
        await handleFailure(e, null);
      }
    }
  }, [handleFailure, openSession, push, refreshList]);

  // Start a new conversation. The current one is kept (it stays in the list); the backend hands back an unused one if
  // they already have it, and refuses at the limit, in which case they need to delete one to make room.
  const newConversation = useCallback(async () => {
    if (busyRef.current) return;
    setDrawerOpen(false);
    try {
      const { session_id } = await api.createSession();
      if (session_id !== sessionRef.current) adopt(session_id);
      await refreshList();
    } catch (e) {
      if (e instanceof SessionLimit) {
        push("notice", e.message);
        setDrawerOpen(true);                                 // show the list so they can pick one to delete
      } else {
        await handleFailure(e, null);
      }
    }
  }, [adopt, handleFailure, push, refreshList]);

  const removeConversation = useCallback(async (sid: string) => {
    try {
      await api.deleteSession(sid);
    } catch (e) {
      if (e instanceof SessionBusy) {
        push("notice", "That conversation is still being answered. Wait for it to finish, then delete it.");
      } else if (!(e instanceof SessionNotFound)) {          // already gone is fine
        await handleFailure(e, null);
      }
      await refreshList();
      return;
    }
    if (sid !== sessionRef.current) {
      await refreshList();
      return;
    }
    // They deleted the one they were looking at: move to their latest remaining conversation, or start fresh.
    try {
      const remaining = (await api.listSessions()).sessions;
      setConversations(remaining);
      if (remaining.length > 0) await openSession(remaining[0].session_id);
      else await startFresh();
    } catch (e) {
      await handleFailure(e, null);
    }
  }, [handleFailure, openSession, push, refreshList, startFresh]);

  if (bootError) {
    return (
      <main className="mx-auto max-w-3xl p-6">
        <p role="alert" className="rounded-xl bg-error-bg px-4 py-3 text-error-fg">{bootError}</p>
        <button type="button" onClick={() => window.location.reload()} className="mt-4 rounded-lg bg-accent px-4 py-2 text-accent-foreground">
          Try again
        </button>
      </main>
    );
  }

  return (
    <div className="flex h-dvh">
      <Sidebar
        conversations={conversations}
        limit={limit}
        activeId={sessionId}
        busy={busy}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        onSelect={switchTo}
        onNew={newConversation}
        onDelete={removeConversation}
      />
      <div className="mx-auto flex h-dvh min-w-0 max-w-3xl flex-1 flex-col">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
          <div className="flex items-center gap-3">
            <button type="button" onClick={() => setDrawerOpen(true)} aria-label="Show conversations"
              className="rounded-lg border border-border px-2 py-1 text-sm md:hidden">
              ☰
            </button>
            <div>
              <h1 className="text-lg font-semibold"> FairQuote</h1>
              <p className="text-xs text-muted">Car insurance quotes you can understand · {userLabel}</p>
            </div>
          </div>
          <nav className="flex items-center gap-3 text-sm">
            <button type="button" onClick={() => { setPolicyOpen(true); setPolicyKey((k) => k + 1); }} className="text-accent underline">
              Policy document
            </button>
            <form action="/auth/signout" method="post">
              <button type="submit" className="text-muted underline">Sign out</button>
            </form>
          </nav>
        </header>

        <div className="flex-1 space-y-3 overflow-y-auto px-4 py-4" role="log" aria-live="polite" aria-label="Conversation">
          {!sessionId && <p className="text-sm text-muted">Starting your conversation…</p>}
          {messages.map((m) => <MessageView key={m.id} message={m} />)}
          {busy && <p className="text-sm text-muted" role="status">Thinking…</p>}
          {offer && !busy && (
            <button type="button" onClick={() => send(offer.text, offer.kind, true)}
              className="rounded-lg border border-border bg-card px-4 py-2 text-sm font-medium">
              🔁 Resend my last message
            </button>
          )}
          {pending && (
            <ConfirmCard key={pending.version} data={pending} onConfirm={confirm} />
          )}
          {policyOpen && sessionId && (
            <PolicyViewer key={`${sessionId}-${policyKey}`} sessionId={sessionId} onClose={() => setPolicyOpen(false)} />
          )}
          <div ref={endRef} />
        </div>

        <footer className="border-t border-border px-4 py-3">
          <Composer busy={busy || !sessionId} onSend={(t) => send(t)} onUpload={upload} />
        </footer>
      </div>
    </div>
  );
}
