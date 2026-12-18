/**
 * Logic behind the "Confirm these details" card. The backend holds DVLA and document values as pending until the
 * logged-in customer confirms them (docs/INTAKE_CONFIRMATION_API.md). This app never decides what is valid: it sends
 * what the customer saw and edited, and shows the backend's reasons if it refuses.
 */
import type { ConfirmPayload, FieldValue, PendingItem, Problem } from "./types";

export const FIELD_LABELS: Record<string, string> = {
  age: "Age",
  postcode: "Postcode",
  year: "Vehicle year",
  engine_size: "Engine size (litres)",
  insurance_grade: "Insurance group (1-50)",
};

export const SOURCE_LABELS: Record<string, string> = {
  dvla: "From your DVLA lookup",
  document: "From your uploaded document",
};

/** Sent to the assistant after the customer confirms, so it carries on. Marked as the app's own message. */
export const FOLLOW_UP_MESSAGE = "I've confirmed my details in the app.";

/** Shown after a confirmation when more details are still needed: no assistant turn, so it doesn't ask for them all again. */
export const CONFIRMED_NOTICE =
  "Thanks, those details are confirmed. Send the rest of your details in the chat whenever you're ready.";

export const UNAVAILABLE_FALLBACK =
  "I couldn't reach the AI service just now. Your details are saved, please send your last message again.";

export function label(field: string): string {
  if (field in FIELD_LABELS) return FIELD_LABELS[field];
  const plain = field.replace(/_/g, " ");
  return plain.charAt(0).toUpperCase() + plain.slice(1);
}

export function sourceLabel(source: string): string {
  return SOURCE_LABELS[source] ?? `From ${source}`;
}

/** The text left in the box as the same type as the original value if it fits; otherwise the text (the backend explains). */
export function parseEdit(original: FieldValue, text: string): FieldValue {
  const trimmed = text.trim();
  if (typeof original === "number") {
    const n = Number(trimmed);
    return trimmed !== "" && Number.isFinite(n) ? n : trimmed;
  }
  return trimmed;
}

/** Unchanged rows are confirmed as shown; edited rows are sent as corrections. */
export function buildPayload(version: string, pending: PendingItem[], edited: Record<string, string>): ConfirmPayload {
  const confirm: string[] = [];
  const corrections: Record<string, FieldValue> = {};
  for (const row of pending) {
    const value = parseEdit(row.value, edited[row.field] ?? String(row.value));
    if (value === row.value) confirm.push(row.field);
    else corrections[row.field] = value;
  }
  return { version, confirm, corrections };
}

/** The message for the customer, and whether the card must be reloaded from the backend. */
export function describeFailure(status: number, detail: unknown): { message: string; reload: boolean } {
  if (status === 409) {
    return {
      message: "Your details changed while you were reviewing them. They have been reloaded; please check them and confirm again.",
      reload: true,
    };
  }
  if (status === 422) {
    const problems = (detail as { problems?: Problem[] } | null)?.problems;
    if (Array.isArray(problems) && problems.length > 0) {
      const lines = problems.map((p) => `${label(p.field ?? "")}: ${p.reason ?? "not accepted"}`);
      return { message: `Please check these details:\n${lines.join("\n")}`, reload: false };
    }
    return { message: "Those details could not be confirmed. Please check them and try again.", reload: false };
  }
  return { message: "Something went wrong confirming your details. Please try again.", reload: false };
}

/** The backend's own 503 wording (it is written to be shown as is), or a safe default. */
export function unavailableNotice(detail: unknown): string {
  return typeof detail === "string" && detail.trim() ? detail : UNAVAILABLE_FALLBACK;
}
