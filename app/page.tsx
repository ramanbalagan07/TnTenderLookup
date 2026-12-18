"use client";
import { useEffect, useMemo, useState } from "react";

type Tender = {
  id: string; title: string; department?: string; location?: string;
  published_at?: string; closing_at?: string; estimated_value?: string;
  category?: string; source_url: string; status?: string; match_reason?: string;
  first_seen_at?: string; updated_at?: string;
};
type AlertState = "checking" | "enabled" | "needs-setup" | "blocked" | "unsupported" | "error";
const READ_KEY = "chitlapakkam-tender-alert-read-v1";

export default function Home() {
  const [items,setItems] = useState<Tender[]>([]);
  const [query,setQuery] = useState("");
  const [filter,setFilter] = useState("All");
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState("");
  const [alertState,setAlertState] = useState<AlertState>("checking");
  const [notificationsOpen,setNotificationsOpen] = useState(false);
  const [readIds,setReadIds] = useState<string[]>([]);
  const [readStateReady,setReadStateReady] = useState(false);
  const [enabling,setEnabling] = useState(false);

  useEffect(() => {
    let mounted = true;
    fetch("/api/tenders").then(async r => {
      if (!r.ok) throw new Error("Tender service is temporarily unavailable.");
      return r.json();
    }).then(d => {
      if (!mounted) return;
      const tenders: Tender[] = d.tenders ?? [];
      setItems(tenders);
      try {
        const saved = localStorage.getItem(READ_KEY);
        if (saved === null) {
          // Existing records are treated as history; only future discoveries show as unread.
          const initialIds = tenders.map(t => t.id);
          localStorage.setItem(READ_KEY, JSON.stringify(initialIds));
          setReadIds(initialIds);
        } else {
          const parsed = JSON.parse(saved);
          setReadIds(Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : []);
        }
      } catch {
        setReadIds([]);
      }
      setReadStateReady(true);
    }).catch(e => { if (mounted) setError(e.message); }).finally(()=>{ if (mounted) setLoading(false); });
    return () => { mounted = false; };
  },[]);

  useEffect(() => {
    let mounted = true;
    const clearDeviceNotifications = async () => {
      try {
        if ("serviceWorker" in navigator) {
          const registration = await navigator.serviceWorker.getRegistration("/");
          if (registration) {
            const notifications = await registration.getNotifications();
            notifications.forEach(notification => notification.close());
            registration.active?.postMessage({type:"CLEAR_TENDER_NOTIFICATIONS"});
          }
        }
        const badgeNavigator = navigator as Navigator & { clearAppBadge?: () => Promise<void> };
        await badgeNavigator.clearAppBadge?.();
      } catch {
        // Clearing a browser badge/notification is best-effort and must not affect the tender feed.
      }
    };
    const syncAlertState = async () => {
      if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
        if (mounted) setAlertState("unsupported");
        return;
      }
      if (Notification.permission === "denied") {
        if (mounted) setAlertState("blocked");
        return;
      }
      if (Notification.permission !== "granted") {
        if (mounted) setAlertState("needs-setup");
        return;
      }
      try {
        const registration = await navigator.serviceWorker.register("/sw.js");
        const subscription = await registration.pushManager.getSubscription();
        if (!subscription) {
          if (mounted) setAlertState("needs-setup");
          return;
        }
        const response = await fetch("/api/subscribe", {
          method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(subscription)
        });
        if (!response.ok) throw new Error("Could not confirm this device's subscription.");
        if (mounted) setAlertState("enabled");
      } catch {
        if (mounted) setAlertState("error");
      }
    };
    void clearDeviceNotifications();
    void syncAlertState();
    const onFocus = () => { void clearDeviceNotifications(); };
    const onVisibility = () => { if (document.visibilityState === "visible") void clearDeviceNotifications(); };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      mounted = false;
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  },[]);

  const shown = useMemo(()=>items.filter(t => {
    const hay = [t.title,t.department,t.location,t.category].join(" ").toLowerCase();
    return hay.includes(query.toLowerCase()) && (filter==="All" || (t.status??"Open")===filter);
  }),[items,query,filter]);
  const notificationItems = useMemo(() => [...items].sort((a,b) =>
    new Date(b.first_seen_at ?? b.updated_at ?? b.published_at ?? 0).getTime() -
    new Date(a.first_seen_at ?? a.updated_at ?? a.published_at ?? 0).getTime()
  ),[items]);
  const unreadCount = readStateReady ? notificationItems.filter(t => !readIds.includes(t.id)).length : 0;
  const liveCount = items.filter(t => ["Live","Open"].includes(t.status ?? "Open")).length;
  const stats = {
    total:items.length,
    live:liveCount,
    inactive:items.length-liveCount,
    closing:items.filter(t=>t.closing_at && new Date(t.closing_at).getTime()-Date.now()<7*86400000 && new Date(t.closing_at).getTime()>Date.now()).length
  };

  async function enablePush() {
    if (enabling) return;
    setEnabling(true);
    try {
      if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
        setAlertState("unsupported"); return;
      }
      let permission = Notification.permission;
      if (permission === "default") permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setAlertState(permission === "denied" ? "blocked" : "needs-setup");
        return;
      }
      const key = process.env.NEXT_PUBLIC_VAPID_PUBLIC_KEY;
      if (!key) throw new Error("Push configuration is missing.");
      const registration = await navigator.serviceWorker.register("/sw.js");
      let subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly:true, applicationServerKey:urlBase64ToUint8Array(key)
        });
      }
      const response = await fetch("/api/subscribe", {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(subscription)
      });
      if (!response.ok) throw new Error("Could not save this device's subscription. Please try again.");
      setAlertState("enabled");
    } catch (e) {
      setAlertState("error");
      alert(e instanceof Error ? e.message : "Could not enable browser alerts.");
    } finally {
      setEnabling(false);
    }
  }

  function toggleNotifications() {
    const opening = !notificationsOpen;
    setNotificationsOpen(opening);
    if (opening) {
      const ids = notificationItems.map(t => t.id);
      setReadIds(current => {
        const next = Array.from(new Set([...current,...ids]));
        try { localStorage.setItem(READ_KEY, JSON.stringify(next)); } catch {}
        return next;
      });
      const badgeNavigator = navigator as Navigator & { clearAppBadge?: () => Promise<void> };
      void badgeNavigator.clearAppBadge?.();
    }
  }

  return <main className="shell">
    <header className="top">
      <div className="brandmark" aria-hidden="true">
        <svg viewBox="0 0 48 48" role="img"><path d="M13 7h15l8 8v26H13z" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinejoin="round"/><path d="M28 7v9h8M18 23h13M18 29h10" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round"/><path d="M24 35l4-4 4 4" fill="none" stroke="#d7ef9b" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"/></svg>
      </div>
      <div className="brandcopy"><div className="eyebrow">LOCAL PROCUREMENT INTELLIGENCE</div><h1>Chitlapakkam <span>Tender Alert</span></h1><p>Chitlapakkam · Tambaram Corporation Zone III</p></div>
      <div className="top-actions">
        <button className="notification-button" onClick={toggleNotifications} aria-expanded={notificationsOpen} aria-label={unreadCount ? `Notifications, ${unreadCount} unread` : "Notifications"}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 9a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/></svg>
          <span>Notifications</span>{unreadCount > 0 && <b className="notification-count">{unreadCount > 99 ? "99+" : unreadCount}</b>}
        </button>
        <span className="live">WEB APP</span>
      </div>
    </header>

    <section className="hero">
      <div>
        <div className="eyebrow light">TENDER WATCH</div>
        <h2>Local tenders.<br/>Without the daily search.</h2>
        <p>Track public works and procurement notices specifically for Chitlapakkam and Tambaram Corporation Zone III.</p>
        {alertState === "enabled" ? <div className="alert-enabled"><span className="checkmark">✓</span><span><b>Browser alerts are on</b><small>This device is ready for tender notifications.</small></span></div> :
          alertState === "blocked" ? <div className="alert-note">Browser alerts are blocked in this browser’s site settings.</div> :
          alertState === "unsupported" ? <div className="alert-note">This browser does not support push alerts. You can still check the tender inbox here.</div> :
          <button className="enable-button" onClick={enablePush} disabled={enabling || alertState === "checking"}>{enabling ? "Setting up…" : alertState === "error" ? "Retry alerts" : "Enable alerts"} <b>↗</b></button>}
      </div>
      <div className="hero-art"><div className="ring r1"/><div className="ring r2"/><div className="pin"><svg viewBox="0 0 48 48"><path d="M24 42s15-14 15-25a15 15 0 1 0-30 0c0 11 15 25 15 25Z" fill="none" stroke="currentColor" strokeWidth="2.4"/><path d="M18 24V15h12v9M21 24v-5h6v5M16 30h16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"/></svg></div><small>CHITLAPAKKAM<br/>TAMBARAM · TN</small></div>
    </section>

    {notificationsOpen && <section className="notifications-panel" aria-label="Tender notifications">
      <div className="notification-panel-head"><div><div className="eyebrow">YOUR ALERT HISTORY</div><h2>Notifications</h2><p>New tenders captured by the daily monitor.</p></div><button className="close-panel" onClick={()=>setNotificationsOpen(false)}>Close ×</button></div>
      {loading ? <div className="notification-empty">Loading notifications…</div> : notificationItems.length === 0 ? <div className="notification-empty"><span className="empty-bell">♧</span><b>You’re all caught up</b><p>New matching tenders will appear here when the monitor finds them.</p></div> :
        <div className="notification-list">{notificationItems.map(t=><article className="notification-item" key={t.id}>
          <div className="notification-symbol"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 3h10l4 4v14H5zM15 3v5h4M8 12h8M8 16h6" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"/></svg></div>
          <div className="notification-detail"><div className="notification-meta"><span>{readIds.includes(t.id) ? "TENDER CAPTURED" : "NEW TENDER"}</span><time>{formatDate(t.first_seen_at ?? t.updated_at ?? t.published_at)}</time></div><h3>{t.title}</h3><p>{t.department ?? "Department not specified"} · {t.location ?? "Location not specified"}</p><a href={t.source_url} target="_blank" rel="noreferrer">Review tender notice ↗</a></div>
          {!readIds.includes(t.id) && <span className="unread-dot" aria-label="Unread"/>}
        </article>)}</div>}
    </section>}

    <section className="stats">
      <article><small>TRACKED TENDERS</small><strong>{stats.total}</strong><span>All matching records</span></article>
      <article><small>CURRENTLY LIVE</small><strong>{stats.live}</strong><span>Live or open notices</span></article>
      <article><small>HISTORICAL / INACTIVE</small><strong>{stats.inactive}</strong><span>No longer live or closed</span></article>
      <article><small>CLOSING IN 7 DAYS</small><strong>{stats.closing}</strong><span>Upcoming deadlines</span></article>
    </section>
    <div className="coverage-note"><span className="coverage-label">COVERAGE</span><span>Chitlapakkam and Tambaram Corporation Zone III</span></div>
    <section className="content"><div className="sectionhead"><div><div className="eyebrow">DISCOVERY FEED</div><h2>Tender inbox</h2></div><span className="updated">Archive-live records · One daily digest</span></div>
      <div className="tools"><input value={query} onChange={e=>setQuery(e.target.value)} placeholder="Search title, ward, department…"/><select value={filter} onChange={e=>setFilter(e.target.value)}><option>All</option><option>Live</option><option>No Longer Live</option><option>Open</option><option>Closed</option></select></div>
      {loading ? <div className="empty">Loading tender records…</div> : error ? <div className="notice"><b>Unable to load tenders</b><p>{error} Please refresh the page shortly.</p></div> : shown.length===0 ? <div className="empty"><div className="emptyicon">⌕</div><b>No matching tenders found</b><p>New notices will appear here after the monitoring source finds them.</p></div> : <div className="cards">{shown.map(t=><article className="tender" key={t.id}><div className="row"><span className="tag">{t.category??"Public procurement"}</span><span className="status">{t.status??"Open"}</span></div><h3>{t.title}</h3><p>{t.department??"Department not specified"} · {t.location??"Location not specified"}</p><div className="meta"><span>Published: {t.published_at??"—"}</span><span>Closes: {t.closing_at??"—"}</span><span>Value: {t.estimated_value??"Not stated"}</span></div><a href={t.source_url} target="_blank" rel="noreferrer">Open archived tender record ↗</a></article>)}</div>}
    </section>
    <footer>CHITLAPAKKAM TENDER ALERT <span>Independent monitoring tool · Verify every notice on its original source.</span></footer>
  </main>;
}

function formatDate(value?: string) {
  if (!value) return "Date not available";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Date not available";
  return date.toLocaleString("en-IN", {day:"numeric",month:"short",hour:"numeric",minute:"2-digit"});
}

function urlBase64ToUint8Array(base64String:string) {
  const padding="=".repeat((4-base64String.length%4)%4);
  const raw=atob((base64String+padding).replace(/-/g,"+").replace(/_/g,"/"));
  return Uint8Array.from([...raw].map(c=>c.charCodeAt(0)));
}
