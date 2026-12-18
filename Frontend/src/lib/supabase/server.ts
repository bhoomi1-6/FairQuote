import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";

/** Supabase client for server code (route handlers, server components). It reads the logged-in user's cookies. */
export async function createClient() {
  const cookieStore = await cookies();
  return createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY!,
    {
      cookies: {
        getAll: () => cookieStore.getAll(),
        setAll: (list) => {
          try {
            list.forEach(({ name, value, options }) => cookieStore.set(name, value, options));
          } catch {
            // Called from a server component, which can't set cookies. The proxy refreshes the session instead.
          }
        },
      },
    },
  );
}
