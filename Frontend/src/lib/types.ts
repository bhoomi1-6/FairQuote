export type Role = "user" | "assistant" | "notice" | "info" | "error";

export interface ChatMessage {
  id: string;
  role: Role;
  content: string;
}

export type MessageKind = "message" | "app_confirmation";

export interface ChatDocument {
  type: string;
  url: string;
  policy_type?: string;
}

export interface ChatResult {
  session_id: string;
  message: string;
  tool_calls: { name: string; calls: number; succeeded: number; failed: number }[];
  documents: ChatDocument[];
  intake_pending?: string[];
}

/** One entry in the conversation list. preview is the first thing the customer typed (null if they haven't yet). */
export interface SessionSummary {
  session_id: string;
  created_at: number;          // seconds since 1970
  preview: string | null;
}

export interface SessionList {
  sessions: SessionSummary[];
  limit: number;
}

export type FieldValue = string | number | boolean | null;

export interface PendingItem {
  field: string;
  value: FieldValue;
  source: string;
}

export interface PendingResponse {
  version: string;
  pending: PendingItem[];
}

export interface ConfirmPayload {
  version: string;
  confirm: string[];
  corrections: Record<string, FieldValue>;
}

export interface Problem {
  field: string;
  kind: string;
  reason: string;
}

/** What the confirm endpoint answered. 409 and 422 are normal answers here, not exceptions. */
export interface ConfirmOutcome {
  status: number;
  detail: unknown;
}

export interface PolicyDocument {
  markdown: string;
  policy_type: string;
  generated_at: number;
}

export type PolicyOutcome =
  | { status: 200; document: PolicyDocument }
  | { status: 404 | 409 | number; document?: undefined };
