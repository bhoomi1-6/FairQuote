import { beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => ({ token: "access-token-123" as string | null }));
vi.mock("@/lib/supabase/server", () => ({
  createClient: async () => ({
    auth: { getSession: async () => ({ data: { session: session.token ? { access_token: session.token } : null } }) },
  }),
}));

import { GET, POST } from "@/app/api/backend/[...path]/route";

const ID = "11111111-2222-3333-4444-555555555555";
const ctx = (...path: string[]) => ({ params: Promise.resolve({ path }) });

function request(path: string, init: RequestInit & { origin?: string | null } = {}) {
  const { origin = "http://localhost:3000", ...rest } = init;
  const headers = new Headers(rest.headers);
  if (origin) headers.set("origin", origin);
  return new Request(`http://localhost:3000/api/backend/${path}`, { ...rest, headers });
}

let upstream: ReturnType<typeof vi.fn>;
beforeEach(() => {
  session.token = "access-token-123";
  process.env.BACKEND_URL = "http://backend.test:8000";
  upstream = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", upstream);
});

describe("backend proxy route", () => {
  it("adds the logged-in user's token and forwards to the backend", async () => {
    const res = await POST(request("chat", { method: "POST", headers: { "content-type": "application/json" }, body: '{"message":"hi"}' }), ctx("chat"));
    expect(res.status).toBe(200);
    const [url, options] = upstream.mock.calls[0];
    expect(url).toBe("http://backend.test:8000/chat");
    expect(options.method).toBe("POST");
    expect(options.headers.get("authorization")).toBe("Bearer access-token-123");
    expect(options.headers.get("content-type")).toBe("application/json");
    expect(Buffer.from(options.body).toString()).toBe('{"message":"hi"}');
  });

  it("never forwards the browser's own authorization or cookies", async () => {
    await POST(request("chat", { method: "POST", headers: { authorization: "Bearer attacker", cookie: "sb-token=secret" }, body: "{}" }), ctx("chat"));
    const headers: Headers = upstream.mock.calls[0][1].headers;
    expect(headers.get("authorization")).toBe("Bearer access-token-123");
    expect(headers.get("cookie")).toBeNull();
  });

  it("keeps the query string (the markdown download)", async () => {
    await GET(request(`sessions/${ID}/policy?format=markdown`), ctx("sessions", ID, "policy"));
    expect(upstream.mock.calls[0][0]).toBe(`http://backend.test:8000/sessions/${ID}/policy?format=markdown`);
  });

  it("passes the status, Retry-After and download headers back, and nothing else", async () => {
    upstream.mockResolvedValue(new Response("x", { status: 503, headers: {
      "retry-after": "5", "content-type": "application/json", "set-cookie": "evil=1", "x-internal": "1", "content-disposition": 'attachment; filename="p.md"',
    } }));
    const res = await POST(request("chat", { method: "POST", body: "{}" }), ctx("chat"));
    expect(res.status).toBe(503);
    expect(res.headers.get("retry-after")).toBe("5");
    expect(res.headers.get("content-disposition")).toContain("p.md");
    expect(res.headers.get("set-cookie")).toBeNull();
    expect(res.headers.get("x-internal")).toBeNull();
  });

  it("answers 401 without calling the backend when nobody is logged in", async () => {
    session.token = null;
    const res = await POST(request("chat", { method: "POST", body: "{}" }), ctx("chat"));
    expect(res.status).toBe(401);
    expect(upstream).not.toHaveBeenCalled();
  });

  it.each([
    ["GET", ["sessions", "count"]], ["GET", ["health"]], ["GET", ["sessions", ID, "..", "count"]], ["DELETE", ["chat"]],
  ])("refuses %s %j with a 404 and never calls the backend", async (method, path) => {
    const res = await forwardAs(method, path);
    expect(res.status).toBe(404);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("refuses a cross-site post (403) before touching the backend", async () => {
    const res = await POST(request("chat", { method: "POST", body: "{}", origin: "https://evil.example" }), ctx("chat"));
    expect(res.status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("answers 503 with Retry-After when the backend can't be reached", async () => {
    upstream.mockRejectedValue(new TypeError("fetch failed"));
    const res = await POST(request("chat", { method: "POST", body: "{}" }), ctx("chat"));
    expect(res.status).toBe(503);
    expect(res.headers.get("retry-after")).toBe("5");
    expect((await res.json()).detail).toMatch(/send your last message again/);
  });

  it("answers 503 when the backend takes too long", async () => {
    upstream.mockRejectedValue(new DOMException("timed out", "TimeoutError"));
    expect((await POST(request("chat", { method: "POST", body: "{}" }), ctx("chat"))).status).toBe(503);
  });

  it("reports a missing BACKEND_URL instead of guessing", async () => {
    delete process.env.BACKEND_URL;
    const res = await POST(request("chat", { method: "POST", body: "{}" }), ctx("chat"));
    expect(res.status).toBe(500);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("does not follow redirects from the backend", async () => {
    await POST(request("chat", { method: "POST", body: "{}" }), ctx("chat"));
    expect(upstream.mock.calls[0][1].redirect).toBe("manual");
  });
});

function forwardAs(method: string, path: string[]) {
  const handler = method === "GET" ? GET : POST;      // the route exports one function under every method name
  return handler(request(path.join("/"), { method }), ctx(...path));
}
