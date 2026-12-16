import { NextResponse } from "next/server";
import { isSameOrigin } from "@/lib/backend-proxy";
import { createClient } from "@/lib/supabase/server";

export async function POST(request: Request) {
  if (!isSameOrigin("POST", request.headers.get("origin"), new URL(request.url).host)) {
    return new NextResponse("Cross-site requests are not allowed", { status: 403 });
  }
  const supabase = await createClient();
  await supabase.auth.signOut();
  return NextResponse.redirect(new URL("/login", request.url), 303);
}
