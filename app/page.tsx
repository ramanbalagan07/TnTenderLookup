 "use client";
import { useEffect, useMemo, useState } from "react";

type Tender = {
  id: string; title: string; department?: string; location?: string;
  published_at?: string; closing_at?: string; estimated_value?: string;
  category?: string; source_url: string; status?: string; match_reason?: string;
};
export default function Home() {
  const [items,setItems] = useState<Tender[]>([]);
  const [query,setQuery] = useState("");
  const [filter,setFilter] = useState("All");
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState("");
  useEffect(() => {
    fetch("/api/tenders").then(async r => {
      if (!r.ok) throw new Error("Tender API is not configured yet.");
      return r.json();
    }).then(d => setItems(d.tenders ?? [])).catch(e => setError(e.message)).finally(()=>setLoading(false));
  },[]);
  const shown = useMemo(()=>items.filter(t => {
    const hay = [t.title,t.department,t.location,t.category].join(" ").toLowerCase();
    return hay.includes(query.toLowerCase()) && (filter==="All" || (t.status??"Open")===filter);
  }),[items,query,filter]);
  const stats = {total:items.length,closing:items.filter(t=>t.closing_at && new Date(t.closing_at).getTime()-Date.now()<7*86400000 && new Date(t.closing_at).getTime()>Date.now()).length};
  async function enablePush() {
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) { alert("Push notifications are not supported by this browser."); return; }
    const permission = await Notification.requestPermission();
    if (permission !== "granted") { alert("Please allow notifications in browser settings."); return; }
    const reg = await navigator.serviceWorker.register("/sw.js");
    const key = process.env.NEXT_PUBLIC_VAPID_PUBLIC_KEY;
    if (!key) { alert("Push service needs VAPID keys. Configure the deployment environment first."); return; }
    const sub = await reg.pushManager.subscribe({userVisibleOnly:true, applicationServerKey: urlBase64ToUint8Array(key)});
    const response = await fetch("/api/subscribe",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(sub)});
    if (!response.ok) { alert("Subscription could not be saved. Check Supabase configuration."); return; }
    alert("Browser notifications enabled on this device.");
  }
  return <main className="shell">
    <header className="top"><div className="brandmark">CT</div><div><div className="eyebrow">LOCAL PROCUREMENT INTELLIGENCE</div><h1>Chitlapakkam <span>Tender Alert</span></h1><p>Chitlapakkam · Tambaram Corporation Zone III</p></div><span className="live">WEB APP</span></header>
    <section className="hero"><div><div className="eyebrow light">TENDER WATCH</div><h2>Local tenders.<br/>Without the daily search.</h2><p>Track public works and procurement notices specifically for Chitlapakkam and Tambaram Corporation Zone III.</p><button onClick={enablePush}>Enable browser alerts <b>↗</b></button></div><div className="hero-art"><div className="ring r1"/><div className="ring r2"/><div className="pin">⌖</div><small>CHITLAPAKKAM<br/>TAMBARAM · TN</small></div></section>
    <section className="stats"><article><small>TRACKED TENDERS</small><strong>{stats.total}</strong><span>Matching notices</span></article><article><small>CLOSING IN 7 DAYS</small><strong>{stats.closing}</strong><span>Upcoming deadlines</span></article><article><small>MONITORING AREA</small><strong>2</strong><span>Monitoring areas</span></article></section>
    <section className="content"><div className="sectionhead"><div><div className="eyebrow">DISCOVERY FEED</div><h2>Tender inbox</h2></div><span className="updated">Archive-live records · One daily digest</span></div>
      <div className="tools"><input value={query} onChange={e=>setQuery(e.target.value)} placeholder="Search title, ward, department…"/><select value={filter} onChange={e=>setFilter(e.target.value)}><option>All</option><option>Live</option><option>No Longer Live</option><option>Open</option><option>Closed</option></select></div>
      {loading ? <div className="empty">Loading tender records…</div> : error ? <div className="notice"><b>Backend setup required</b><p>{error} Follow the README to connect Supabase and the monitoring worker.</p></div> : shown.length===0 ? <div className="empty"><div className="emptyicon">⌕</div><b>No matching tenders found</b><p>New notices will appear here after the monitoring sources are connected.</p></div> : <div className="cards">{shown.map(t=><article className="tender" key={t.id}><div className="row"><span className="tag">{t.category??"Public procurement"}</span><span className="status">{t.status??"Open"}</span></div><h3>{t.title}</h3><p>{t.department??"Department not specified"} · {t.location??"Location not specified"}</p><div className="meta"><span>Published: {t.published_at??"—"}</span><span>Closes: {t.closing_at??"—"}</span><span>Value: {t.estimated_value??"Not stated"}</span></div><a href={t.source_url} target="_blank" rel="noreferrer">Open archived tender record ↗</a></article>)}</div>}
    </section>
    <footer>CHITLAPAKKAM TENDER ALERT <span>Independent monitoring tool · Verify every notice on its original source.</span></footer>
  </main>;
}
function urlBase64ToUint8Array(base64String:string) {
  const padding="=".repeat((4-base64String.length%4)%4);
  const raw=atob((base64String+padding).replace(/-/g,"+").replace(/_/g,"/"));
  return Uint8Array.from([...raw].map(c=>c.charCodeAt(0)));
}