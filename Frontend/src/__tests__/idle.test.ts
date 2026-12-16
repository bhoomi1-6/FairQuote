import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { SessionNotFound, SignedOut } from "@/lib/api";
import { polling, waitUntilIdle } from "@/lib/idle";
import { SID, mockBackend } from "./backend";

const defaults = { ...polling };
beforeEach(() => { polling.intervalMs = 5; polling.maxMs = 150; });
afterEach(() => { Object.assign(polling, defaults); });

const STATUS = `GET sessions/${SID}/status`;

describe("waitUntilIdle", () => {
  it("is true as soon as the session is free", async () => {
    mockBackend({ [STATUS]: { body: { busy: false } } });
    expect(await waitUntilIdle(SID)).toBe(true);
  });

  it("keeps polling while busy and is true when it frees up", async () => {
    let n = 0;
    const backend = mockBackend({ [STATUS]: () => ({ body: { busy: ++n < 4 } }) });
    expect(await waitUntilIdle(SID)).toBe(true);
    expect(backend.to(STATUS)).toHaveLength(4);
  });

  it("gives up (false) when it is still busy when the time is up", async () => {
    mockBackend({ [STATUS]: { body: { busy: true } } });
    expect(await waitUntilIdle(SID)).toBe(false);
  });

  it("keeps waiting through a failed check", async () => {
    let n = 0;
    mockBackend({ [STATUS]: () => (++n < 3 ? { status: 500, body: {} } : { body: { busy: false } }) });
    expect(await waitUntilIdle(SID)).toBe(true);
  });

  it("stops at once if the login expired or the session is gone", async () => {
    mockBackend({ [STATUS]: { status: 401, body: {} } });
    await expect(waitUntilIdle(SID)).rejects.toBeInstanceOf(SignedOut);
    mockBackend({ [STATUS]: { status: 404, body: {} } });
    await expect(waitUntilIdle(SID)).rejects.toBeInstanceOf(SessionNotFound);
  });

  it("waits longer than the backend's own per-message deadline by default", () => {
    expect(defaults.maxMs).toBeGreaterThan(50_000);       // the backend ends a message within 50 s
    expect(defaults.maxMs).toBeLessThan(120_000);
  });
});
