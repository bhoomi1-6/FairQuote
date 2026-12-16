"use client";

import { useState, type FormEvent } from "react";
import { buildPayload, label, sourceLabel } from "@/lib/intake";
import type { ConfirmPayload, PendingResponse } from "@/lib/types";

interface Props {
  data: PendingResponse;
  /** Resolves ok:true when confirmed; otherwise a message to show in the card. */
  onConfirm: (payload: ConfirmPayload) => Promise<{ ok: boolean; message?: string }>;
}

/**
 * DVLA and document values only count once the customer confirms them here. Render it with key={data.version}
 * so a changed set starts a fresh form instead of carrying edits over.
 */
export function ConfirmCard({ data, onConfirm }: Props) {
  const [values, setValues] = useState<Record<string, string>>(
    () => Object.fromEntries(data.pending.map((row) => [row.field, String(row.value ?? "")])),
  );
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const result = await onConfirm(buildPayload(data.version, data.pending, values));
      if (!result.ok && result.message) setError(result.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={submit} aria-labelledby="confirm-title" className="rounded-2xl border border-border bg-card p-4 shadow-sm">
      <h2 id="confirm-title" className="text-base font-semibold">Confirm these details</h2>
      <p className="mt-1 text-sm text-muted">
        Check each value and correct anything that is wrong. We only use these details once you confirm them.
      </p>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {data.pending.map((row) => (
          <div key={row.field}>
            <label htmlFor={`pending-${row.field}`} className="block text-sm font-medium">{label(row.field)}</label>
            <input
              id={`pending-${row.field}`}
              value={values[row.field] ?? ""}
              onChange={(e) => setValues((v) => ({ ...v, [row.field]: e.target.value }))}
              className="mt-1 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
            />
            <p className="mt-1 text-xs text-muted">{sourceLabel(row.source)}</p>
          </div>
        ))}
      </div>
      {error && <p role="alert" className="mt-3 whitespace-pre-line rounded-lg bg-error-bg px-3 py-2 text-sm text-error-fg">{error}</p>}
      <button
        type="submit"
        disabled={submitting}
        className="mt-4 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-accent-foreground disabled:opacity-60"
      >
        {submitting ? "Confirming…" : "Confirm these details"}
      </button>
    </form>
  );
}
