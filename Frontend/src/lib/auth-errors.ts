/** Plain-words errors; Supabase's own wording is not written for customers. */
export function friendlyAuthError(message: string): string {
  const m = message.toLowerCase();
  if (m.includes("invalid login credentials")) return "That email and password don't match.";
  if (m.includes("already registered") || m.includes("already been registered")) return "That email already has an account. Try signing in.";
  if (m.includes("anonymous sign-ins are disabled")) return "Guest access isn't switched on for this project yet.";
  if (m.includes("email not confirmed")) return "Please confirm your email first (check your inbox), then sign in.";
  if (m.includes("password should be at least")) return "Please choose a longer password.";
  if (m.includes("rate limit") || m.includes("too many")) return "Too many attempts. Please wait a minute and try again.";
  return "Something went wrong. Please try again.";
}
