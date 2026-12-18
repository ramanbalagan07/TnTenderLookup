import { NextResponse } from "next/server";
import { createClient } from "@supabase/supabase-js";
export const dynamic = "force-dynamic";

function isGenericTenderTitle(value: unknown) {
  const title = String(value ?? "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  if (!title) return true;
  return [
    /^tender details?$/,
    /^tender results?$/,
    /^results? of tenders?$/,
    /^tenders? in .+$/,
    /^tenders? (list|search|portal|dashboard|notice board)$/,
    /^(chitlapakkam town panchayat|tambaram city municipal corporation|town panchayat|municipal corporation) tenders?(?: 20\d{2})?$/,
    /^eprocurement system (government of )?tamil nadu$/,
    /\btenders?\s+(details?|results?|list|search|dashboard|portal)\b/,
  ].some(pattern => pattern.test(title));
}

function isInTargetScope(t: any) {
  // Never show search pages, directory labels or tender-result pages as tenders.
  if (isGenericTenderTitle(t.title)) return false;
  const reason = String(t.match_reason ?? "").toLowerCase();
  // Archive records are inserted only after the worker has verified the target locality/zone.
  if (reason.startsWith("source: tn tender archive | scope:")) return true;
  const text = [t.title, t.location, t.department, t.match_reason].filter(Boolean).join(" ").toLowerCase();
  const zoneMentions = [...text.matchAll(/\bzone\s+(i{1,3}|iv|[1-4])\b/g)].map(m => m[1]);
  if (zoneMentions.some(zone => zone !== "iii" && zone !== "3")) return false;
  if (text.includes("chitlapakkam")) return true;
  return text.includes("tambaram") && /\bzone\s+(iii|3)\b/.test(text);
}

export async function GET() {
  const url=process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key=process.env.SUPABASE_SERVICE_ROLE_KEY;
  if(!url||!key) return NextResponse.json({error:"Supabase is not configured",tenders:[]},{status:503});
  const db=createClient(url,key);
  const {data,error}=await db.from("tenders").select("*").order("published_at",{ascending:false}).limit(500);
  if(error) return NextResponse.json({error:error.message,tenders:[]},{status:500});
  return NextResponse.json({tenders:(data??[]).filter(isInTargetScope)});
}
