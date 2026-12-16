import { createClient } from "@/lib/supabase/server";
import {
  PASS_HEADERS, REQUEST_TIMEOUT_MS, UNREACHABLE_DETAIL, isAllowedCall, isSameOrigin, upstreamUrl,
} from "@/lib/backend-proxy";

// A model turn can take a while. (Vercel limits how long a function may run; keep this at or under your plan's limit.)
export const maxDuration = 60;

const json = (status: number, detail: string, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify({ detail }), {
    status, headers: { "content-type": "application/json", ...headers },
  });

async function forward(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const method = request.method.toUpperCase();

  if (!isAllowedCall(method, path)) return json(404, "Not found");
  if (!isSameOrigin(method, request.headers.get("origin"), new URL(request.url).host)) {
    return json(403, "Cross-site requests are not allowed");
  }

  const base = process.env.BACKEND_URL;
  if (!base) return json(500, "The backend address is not configured");

  const supabase = await createClient();
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) return json(401, "Please sign in again");

  const headers = new Headers({ authorization: `Bearer ${token}` });
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);

  const hasBody = !["GET", "HEAD"].includes(method);
  try {
    const upstream = await fetch(upstreamUrl(base, path, new URL(request.url).search), {
      method,
      headers,
      body: hasBody ? await request.arrayBuffer() : undefined,
      redirect: "manual",
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    const out = new Headers();
    PASS_HEADERS.forEach((name) => {
      const value = upstream.headers.get(name);
      if (value) out.set(name, value);
    });
    return new Response(upstream.body, { status: upstream.status, headers: out });
  } catch {
    // backend down, DNS failure, or the request timed out: the customer's saved details are untouched
    return json(503, UNREACHABLE_DETAIL, { "retry-after": "5" });
  }
}

export { forward as GET, forward as POST, forward as DELETE };
