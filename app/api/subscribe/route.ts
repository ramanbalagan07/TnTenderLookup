import { NextResponse } from "next/server";
import { createClient } from "@supabase/supabase-js";
export async function POST(req:Request) {
  const url=process.env.NEXT_PUBLIC_SUPABASE_URL, key=process.env.SUPABASE_SERVICE_ROLE_KEY;
  if(!url||!key) return NextResponse.json({error:"Database not configured"},{status:503});
  const subscription=await req.json();
  if(!subscription?.endpoint) return NextResponse.json({error:"Invalid subscription"},{status:400});
  const db=createClient(url,key);
  const {error}=await db.from("push_subscriptions").upsert({endpoint:subscription.endpoint,subscription},{onConflict:"endpoint"});
  if(error) return NextResponse.json({error:error.message},{status:500});
  return NextResponse.json({ok:true});
}