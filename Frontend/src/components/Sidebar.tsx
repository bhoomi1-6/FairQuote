"use client";

import { useState } from "react";
import { cardTitle, formatWhen } from "@/lib/conversations";
import type { SessionSummary } from "@/lib/types";

interface Props {
  conversations: SessionSummary[];
  /** The most conversations one person may keep. */
  limit: number;
  activeId: string | null;
  /** A reply is being written for the open conversation: don't switch away from it or delete it. */
  busy: boolean;
  /** Mobile only: whether the slide-out is showing. On wider screens the sidebar is always visible. */
  open: boolean;
  onClose: () => void;
  onSelect: (sessionId: string) => void;
  onNew: () => void;
  onDelete: (sessionId: string) => Promise<void>;
}

/** The customer's conversations as cards: the first message and when it started, with a delete button on each. */
export function Sidebar({ conversations, limit, activeId, busy, open, onClose, onSelect, onNew, onDelete }: Props) {
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  async function confirmDelete(sessionId: string) {
    setDeleting(true);
    try {
      await onDelete(sessionId);
    } finally {
      setDeleting(false);
      setConfirming(null);
    }
  }

  return (
    <>
      {open && <div className="fixed inset-0 z-20 bg-black/40 md:hidden" onClick={onClose} aria-hidden="true" />}
      <aside
        aria-label="Conversations"
        className={`fixed inset-y-0 left-0 z-30 flex w-72 shrink-0 flex-col border-r border-border bg-card transition-transform md:static md:translate-x-0 ${
          open ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="border-b border-border p-3">
          <button type="button" onClick={onNew} disabled={busy}
            className="w-full rounded-lg bg-accent px-3 py-2 text-sm font-medium text-accent-foreground disabled:opacity-50">
            + New conversation
          </button>
          <p className="mt-2 text-xs text-muted">{conversations.length} of {limit} conversations</p>
        </div>

        <ul className="flex-1 space-y-2 overflow-y-auto p-2">
          {conversations.length === 0 && <li className="p-2 text-sm text-muted">No conversations yet.</li>}
          {conversations.map((c) => {
            const active = c.session_id === activeId;
            const title = cardTitle(c.preview);
            return (
              <li key={c.session_id}
                className={`rounded-xl border bg-background ${active ? "border-accent" : "border-border"}`}>
                {confirming === c.session_id ? (
                  <div className="p-3 text-sm">
                    <p>Delete this conversation? This can&apos;t be undone.</p>
                    <div className="mt-2 flex gap-2">
                      <button type="button" onClick={() => confirmDelete(c.session_id)} disabled={deleting}
                        className="rounded-lg bg-error-fg px-3 py-1 text-background disabled:opacity-60">
                        Yes, delete
                      </button>
                      <button type="button" onClick={() => setConfirming(null)} disabled={deleting}
                        className="rounded-lg border border-border px-3 py-1">
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-start">
                    <button type="button" onClick={() => onSelect(c.session_id)} disabled={busy && !active}
                      aria-current={active ? "true" : undefined}
                      className="min-w-0 flex-1 p-3 text-left disabled:opacity-60">
                      <span className={`line-clamp-2 block break-words text-sm font-medium ${c.preview ? "" : "text-muted"}`}>
                        {title}
                      </span>
                      <span className="mt-1 block text-xs text-muted">{formatWhen(c.created_at)}</span>
                    </button>
                    <button type="button" onClick={() => setConfirming(c.session_id)} disabled={active && busy}
                      aria-label={`Delete conversation: ${title}`} title="Delete this conversation"
                      className="m-2 rounded px-1.5 text-sm text-muted hover:text-error-fg disabled:opacity-40">
                      ✕
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </aside>
    </>
  );
}
