/**
 * Rules for the server-side proxy to the FastAPI backend (src/app/api/backend/[...path]/route.ts).
 *
 * The browser only ever talks to Next.js. Next.js adds the logged-in user's token and forwards the request, so the
 * backend address stays private and no CORS setup is needed. These helpers are plain functions so they can be tested.
 */

const ID = "[0-9a-fA-F-]{36}";

// The only calls the app makes. Anything else is refused, whoever is logged in.
const ALLOWED: ReadonlyArray<readonly [string, RegExp]> = [
  ["GET", /^sessions$/],                      // the conversation list (NOT sessions/count: that is a global number)
  ["POST", /^sessions\/create$/],
  ["GET", new RegExp(`^sessions/${ID}/(history|status|policy|intake/pending)$`)],
  ["POST", new RegExp(`^sessions/${ID}/intake/confirm$`)],
  ["DELETE", new RegExp(`^sessions/${ID}$`)],
  ["POST", /^chat$/],
  ["POST", /^chat\/upload$/],
];

export function isAllowedCall(method: string, path: string[]): boolean {
  if (path.some((part) => part === "" || part === "." || part === ".." || part.includes("/") || part.includes("\\"))) {
    return false;
  }
  const joined = path.join("/");
  return ALLOWED.some(([m, pattern]) => m === method.toUpperCase() && pattern.test(joined));
}

/** A request that changes things must come from this site: the proxy authenticates with cookies. */
export function isSameOrigin(method: string, origin: string | null, host: string | null): boolean {
  if (["GET", "HEAD", "OPTIONS"].includes(method.toUpperCase())) return true;
  if (!origin) return true;                      // not a browser request (browsers always send Origin on POST)
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

export function upstreamUrl(base: string, path: string[], search: string): string {
  return `${base.replace(/\/+$/, "")}/${path.map(encodeURIComponent).join("/")}${search}`;
}

/** Response headers worth passing back to the browser (everything else is dropped). */
export const PASS_HEADERS = ["content-type", "content-disposition", "retry-after"] as const;

export const UNREACHABLE_DETAIL =
  "I couldn't reach the quote service just now. Your details are saved, please send your last message again.";

// Keep this ABOVE the backend's TURN_TIMEOUT_SECONDS (50 s). The backend ends a slow message itself, rolls it back and
// frees the session; if this proxy gave up first, the customer would be told to resend while the backend was still
// working, and the resend would be refused (409).
export const REQUEST_TIMEOUT_MS = 58_000;
