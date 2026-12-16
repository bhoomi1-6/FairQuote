"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, ServiceUnavailable, SessionBusy, SessionNotFound, SignedOut, api, newId } from "@/lib/api";
import { BUSY_NOTICE, RESUMING_NOTICE, STILL_BUSY_NOTICE, waitUntilIdle } from "@/lib/idle";
import { FOLLOW_UP_MESSAGE, describeFailure } from "@/lib/intake";
import type { ChatMessage, ConfirmPayload, MessageKind, PendingResponse, Role } from "@/lib/types";
import { Composer } from "./Composer";
import { ConfirmCard } from "./ConfirmCard";
import { MessageView } from "./MessageView";
import { PolicyViewer } from "./PolicyViewer";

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
    return session_id;
  }, [adopt, push]);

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
        if (wanted) {
          try {
            const history = await api.history(wanted);
            adopt(wanted, history);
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
  }, [adopt, refreshPending, router, startFresh, watchBusy]);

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
  }, [refreshPending]);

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
        await send(FOLLOW_UP_MESSAGE, "app_confirmation");     // lets the assistant carry on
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

  const newConversation = useCallback(async () => {
    const old = sessionRef.current;
    try {
      const { session_id } = await api.createSession();      // create first: a failure leaves the current one alone
      adopt(session_id);
      if (old) void api.deleteSession(old);
    } catch (e) {
      await handleFailure(e, null);
    }
  }, [adopt, handleFailure]);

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
    <div className="mx-auto flex h-dvh max-w-3xl flex-col">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
        <div>
          <h1 className="text-lg font-semibold"> FairQuote</h1>
          <p className="text-xs text-muted">Car insurance quotes you can understand · {userLabel}</p>
        </div>
        <nav className="flex items-center gap-3 text-sm">
          <button type="button" onClick={() => { setPolicyOpen(true); setPolicyKey((k) => k + 1); }} className="text-accent underline">
            Policy document
          </button>
          <button type="button" onClick={newConversation} className="text-accent underline">New conversation</button>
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
  );
}
