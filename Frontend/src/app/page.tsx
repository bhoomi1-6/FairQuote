import { redirect } from "next/navigation";
import Chat from "@/components/Chat";
import { createClient } from "@/lib/supabase/server";

export default async function Home() {
  const supabase = await createClient();
  const { data } = await supabase.auth.getUser();       // asks Supabase, so a revoked login is noticed
  if (!data.user) redirect("/login");
  return <Chat userLabel={data.user.is_anonymous ? "Guest" : (data.user.email ?? "Signed in")} />;
}
