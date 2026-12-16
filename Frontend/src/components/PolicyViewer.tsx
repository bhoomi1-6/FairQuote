"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { PolicyDocument } from "@/lib/types";
import { Markdown } from "./MessageView";

type State =
  | { kind: "loading" }
  | { kind: "ok"; doc: PolicyDocument }
  | { kind: "none" }
  | { kind: "stale" }
  | { kind: "error" };

interface Props {
  sessionId: string;
  onClose: () => void;
}

/**
 * The document comes from the backend's store, never from the assistant's chat text. It loads once when mounted:
 * the parent gives it a new `key` to load a freshly generated document.
 */
export function PolicyViewer({ sessionId, onClose }: Props) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    api.policy(sessionId)
      .then((out) => {
        if (cancelled) return;
        if (out.status === 200 && out.document) setState({ kind: "ok", doc: out.document });
        else if (out.status === 409) setState({ kind: "stale" });
        else if (out.status === 404) setState({ kind: "none" });
        else setState({ kind: "error" });
      })
      .catch(() => !cancelled && setState({ kind: "error" }));
    return () => { cancelled = true; };
  }, [sessionId]);

  return (
    <section aria-labelledby="policy-title" className="rounded-2xl border border-border bg-card p-4 shadow-sm">
      <div className="flex items-center justify-between gap-3">
        <h2 id="policy-title" className="text-base font-semibold">Your policy document</h2>
        <div className="flex items-center gap-3 text-sm">
          {state.kind === "ok" && (
            <a className="font-medium text-accent underline" href={api.policyDownloadUrl(sessionId)} download>
              Download (Markdown)
            </a>
          )}
          <button type="button" onClick={onClose} className="text-muted underline">Close</button>
        </div>
      </div>
      <div className="mt-3">
        {state.kind === "loading" && <p className="text-sm text-muted">Loading…</p>}
        {state.kind === "ok" && <Markdown>{state.doc.markdown}</Markdown>}
        {state.kind === "none" && <p className="text-sm text-muted">No policy document has been generated yet.</p>}
        {state.kind === "stale" && (
          <p role="status" className="rounded-lg bg-warn-bg px-3 py-2 text-sm text-warn-fg">
            Your details changed after this policy was generated. Ask for a new policy document.
          </p>
        )}
        {state.kind === "error" && <p role="alert" className="text-sm text-error-fg">Could not load your policy document.</p>}
      </div>
    </section>
  );
}
