/** A fake backend behind fetch: routes are "METHOD path" (path after /api/backend/). Unknown calls fail the test. */
import { vi } from "vitest";

export interface Reply { status?: number; body?: unknown; headers?: Record<string, string> }
export type Handler = Reply | ((call: Call) => Reply | Promise<Reply>);
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- test helper: the body is whatever the test sent
export interface Call { method: string; path: string; json: any; form?: FormData; init?: RequestInit }

export const SID = "11111111-2222-3333-4444-555555555555";

export function mockBackend(routes: Record<string, Handler>) {
  const calls: Call[] = [];
  const table = { ...routes };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const path = url.replace(/^\/api\/backend\//, "");
    const method = (init?.method ?? "GET").toUpperCase();
    const key = `${method} ${path}`;
    const handler = table[key];
    if (!handler) throw new Error(`Unexpected request: ${key}`);
    const body = init?.body;
    const call: Call = {
      method, path, init,
      json: typeof body === "string" ? JSON.parse(body) : undefined,
      form: body instanceof FormData ? body : undefined,
    };
    calls.push(call);
    const reply = typeof handler === "function" ? await handler(call) : handler;
    return new Response(JSON.stringify(reply.body ?? {}), {
      status: reply.status ?? 200,
      headers: { "content-type": "application/json", ...reply.headers },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    calls,
    set: (key: string, handler: Handler) => { table[key] = handler; },
    to: (key: string) => calls.filter((c) => `${c.method} ${c.path}` === key),
  };
}

export const chatReply = (message: string, extra: Record<string, unknown> = {}): Reply => ({
  body: { session_id: SID, message, tool_calls: [], documents: [], ...extra },
});

export const UNAVAILABLE = "I couldn't reach the AI service just now. Your details are saved, please send your last message again.";
