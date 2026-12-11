import { NextResponse } from "next/server";
import { createClient } from "@supabase/supabase-js";
export const dynamic = "force-dynamic";
export async function GET() {
  const url=process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key=process.env.SUPABASE_SERVICE_ROLE_KEY;
  if(!url||!key) return NextResponse.json({error:"Supabase is not configured",tenders:[]},{status:503});
  const db=createClient(url,key);
  const {data,error}=await db.from("tenders").select("*").order("published_at",{ascending:false}).limit(200);
  if(error) return NextResponse.json({error:error.message,tenders:[]},{status:500});
  return NextResponse.json({tenders:data??[]});
}