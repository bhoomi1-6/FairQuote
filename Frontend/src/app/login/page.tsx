"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { friendlyAuthError } from "@/lib/auth-errors";
import { createClient } from "@/lib/supabase/client";

type Mode = "signin" | "signup";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<Mode>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  function done() {
    router.replace("/");
    router.refresh();
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setInfo(null);
    const supabase = createClient();
    if (mode === "signin") {
      const { error } = await supabase.auth.signInWithPassword({ email, password });
      if (error) setError(friendlyAuthError(error.message));
      else return done();
    } else {
      const { data, error } = await supabase.auth.signUp({
        email, password, options: { emailRedirectTo: `${window.location.origin}/` },
      });
      if (error) setError(friendlyAuthError(error.message));
      else if (data.session) return done();
      else setInfo("Almost there: we've sent you an email. Open the link in it to confirm your account, then sign in.");
    }
    setBusy(false);
  }

  async function guest() {
    setBusy(true);
    setError(null);
    const { error } = await createClient().auth.signInAnonymously();
    if (error) {
      setError(friendlyAuthError(error.message));
      setBusy(false);
    } else done();
  }

  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center px-6 py-10">
      <h1 className="text-2xl font-semibold">🚗 FairQuote</h1>
      <p className="mt-1 text-sm text-muted">Car insurance quotes you can understand.</p>

      <form onSubmit={submit} className="mt-8 space-y-4">
        <div>
          <label htmlFor="email" className="block text-sm font-medium">Email</label>
          <input id="email" type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)}
            className="mt-1 w-full rounded-lg border border-border bg-card px-3 py-2" />
        </div>
        <div>
          <label htmlFor="password" className="block text-sm font-medium">Password</label>
          <input id="password" type="password" required minLength={8} autoComplete={mode === "signin" ? "current-password" : "new-password"}
            value={password} onChange={(e) => setPassword(e.target.value)}
            className="mt-1 w-full rounded-lg border border-border bg-card px-3 py-2" />
        </div>
        {error && <p role="alert" className="rounded-lg bg-error-bg px-3 py-2 text-sm text-error-fg">{error}</p>}
        {info && <p role="status" className="rounded-lg bg-warn-bg px-3 py-2 text-sm text-warn-fg">{info}</p>}
        <button type="submit" disabled={busy} className="w-full rounded-lg bg-accent px-4 py-2.5 font-medium text-accent-foreground disabled:opacity-60">
          {mode === "signin" ? "Sign in" : "Create account"}
        </button>
      </form>

      <button type="button" onClick={() => { setMode(mode === "signin" ? "signup" : "signin"); setError(null); setInfo(null); }}
        className="mt-4 text-sm text-accent underline">
        {mode === "signin" ? "New here? Create an account" : "Already have an account? Sign in"}
      </button>

      <div className="my-6 flex items-center gap-3 text-xs text-muted"><span className="h-px flex-1 bg-border" />or<span className="h-px flex-1 bg-border" /></div>
      <button type="button" onClick={guest} disabled={busy} className="w-full rounded-lg border border-border bg-card px-4 py-2.5 font-medium disabled:opacity-60">
        Continue as guest
      </button>
      <p className="mt-6 text-xs text-muted">
        This is a demonstration. Please don&apos;t enter real personal or payment details.
      </p>
    </main>
  );
}
