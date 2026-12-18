import { describe, expect, it } from "vitest";
import { isAllowedCall, isSameOrigin, upstreamUrl } from "@/lib/backend-proxy";
import { isPublicPath } from "@/lib/supabase/proxy";
import { friendlyAuthError } from "@/lib/auth-errors";

const ID = "11111111-2222-3333-4444-555555555555";

describe("which backend calls the proxy forwards", () => {
  it.each([
    ["POST", ["sessions", "create"]], ["GET", ["sessions"]],
    ["GET", ["sessions", ID, "history"]], ["GET", ["sessions", ID, "status"]], ["GET", ["sessions", ID, "policy"]],
    ["GET", ["sessions", ID, "intake", "pending"]], ["POST", ["sessions", ID, "intake", "confirm"]],
    ["DELETE", ["sessions", ID]], ["POST", ["chat"]], ["POST", ["chat", "upload"]],
  ])("allows %s %j", (method, path) => {
    expect(isAllowedCall(method, path)).toBe(true);
  });

  it.each([
    ["GET", ["sessions", "count"]],                        // global numbers: not for customers
    ["POST", ["sessions"]], ["DELETE", ["sessions"]], ["PUT", ["sessions"]],
    ["GET", ["health"]], ["GET", ["docs"]], ["GET", ["openapi.json"]],
    ["GET", ["chat"]], ["PUT", ["chat"]], ["DELETE", ["chat"]],
    ["POST", ["sessions", ID, "history"]],
    ["GET", ["sessions", "not-an-id", "history"]],
    ["GET", ["sessions", ID, "history", "extra"]],
    ["GET", ["sessions", ID, "..", "count"]], ["GET", ["sessions", ID, "intake", "..", "history"]],
    ["GET", ["sessions", "", "history"]], ["GET", ["sessions", `${ID}/history`]], ["GET", []],
    ["GET", ["sessions", "%2e%2e", "count"]],
  ])("refuses %s %j", (method, path) => {
    expect(isAllowedCall(method, path)).toBe(false);
  });

  it("matches the method case-insensitively", () => {
    expect(isAllowedCall("post", ["chat"])).toBe(true);
  });
});

describe("same-origin check for requests that change things", () => {
  it("lets reads through whatever the origin", () => {
    expect(isSameOrigin("GET", "https://evil.example", "app.example")).toBe(true);
  });
  it("accepts a post from this site", () => {
    expect(isSameOrigin("POST", "https://app.example", "app.example")).toBe(true);
    expect(isSameOrigin("POST", "http://localhost:3000", "localhost:3000")).toBe(true);
  });
  it.each(["https://evil.example", "https://app.example.evil.com", "null", "not a url"])("refuses a post from %s", (origin) => {
    expect(isSameOrigin("POST", origin, "app.example")).toBe(false);
  });
  it("allows a post with no Origin (not a browser, so no cookies to abuse)", () => {
    expect(isSameOrigin("POST", null, "app.example")).toBe(true);
  });
});

describe("upstreamUrl", () => {
  it("joins the base, the encoded path and the query string", () => {
    expect(upstreamUrl("http://localhost:8000/", ["sessions", ID, "policy"], "?format=markdown"))
      .toBe(`http://localhost:8000/sessions/${ID}/policy?format=markdown`);
    expect(upstreamUrl("http://x", ["a b"], "")).toBe("http://x/a%20b");
  });
});

describe("which pages need a login", () => {
  it("only /login and the API routes (which answer 401 themselves) are public", () => {
    expect(isPublicPath("/login")).toBe(true);
    expect(isPublicPath("/api/backend/chat")).toBe(true);
    expect(isPublicPath("/")).toBe(false);
    expect(isPublicPath("/login/extra")).toBe(false);
    expect(isPublicPath("/auth/signout")).toBe(false);
  });
});

describe("friendlyAuthError", () => {
  it.each([
    ["Invalid login credentials", /don't match/], ["User already registered", /already has an account/],
    ["Anonymous sign-ins are disabled", /Guest access/], ["Email not confirmed", /confirm your email/],
    ["Password should be at least 6 characters", /longer password/], ["email rate limit exceeded", /Too many/],
    ["something odd from the server", /Something went wrong/],
  ])("%s", (raw, expected) => {
    expect(friendlyAuthError(raw)).toMatch(expected);
  });
  it("never shows Supabase's own wording", () => {
    expect(friendlyAuthError("AuthApiError: database error saving new user")).not.toContain("database");
  });
});
