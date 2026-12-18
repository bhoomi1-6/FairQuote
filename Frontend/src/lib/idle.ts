/**
 * Waiting for the backend to finish a message it is still working on.
 *
 * The backend runs one message per session at a time and answers 409 to a second one. That happens when a first
 * message is slow (the AI service is throttled) and the customer resends, or refreshes the page and sends again. The
 * backend ends every message within its own deadline, so waiting is always finite. Rather than leaving the customer
 * with an error, the app waits for the session to be free and then sends the message once.
 */
import { SessionNotFound, SignedOut, api } from "./api";

/** Mutable so tests can speed it up. */
export const polling = {
  intervalMs: 3000,
  /** A little over the backend's per-message deadline (50 s), so a stuck message has ended by then. */
  maxMs: 75_000,
};

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** Resolves true once the session is free, false if it is still busy when the time is up. */
export async function waitUntilIdle(sessionId: string): Promise<boolean> {
  const deadline = Date.now() + polling.maxMs;
  while (Date.now() < deadline) {
    await sleep(polling.intervalMs);
    try {
      if (!(await api.status(sessionId)).busy) return true;
    } catch (e) {
      if (e instanceof SignedOut || e instanceof SessionNotFound) throw e;
      // a hiccup checking: keep waiting
    }
  }
  return false;
}

export const BUSY_NOTICE = "I'm still working on your previous message. I'll send this one as soon as that finishes.";
export const STILL_BUSY_NOTICE =
  "I'm still busy with your previous message. Please give it a minute, then press Resend.";
export const RESUMING_NOTICE = "I'm still working on your last message. The reply will appear here when it's ready.";
