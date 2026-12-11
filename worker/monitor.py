"""
Scheduled tender discovery worker.

Supported source adapters:
- RSS/Atom feeds (RSS_FEEDS)
- Public HTML pages (PUBLIC_LISTING_SOURCES)
- SerpAPI Google Search (SERPAPI_API_KEY), for indexed public notices
- PDF tender notices linked from monitored public HTML pages

The Tamil Nadu e-Procurement portal's advanced/active search pages currently
display CAPTCHA. This worker does NOT solve or bypass CAPTCHA. Search-index
discovery and directly accessible public pages are used as complementary
discovery routes. Verify all notices against the original government source.
"""
import os, re, json, hashlib, logging, smtplib, io
from datetime import datetime, timezone
from email.message import EmailMessage
from urllib.parse import urljoin
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
import feedparser
from pypdf import PdfReader
from dotenv import load_dotenv
from supabase import create_client
from pywebpush import webpush, WebPushException

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
SUPABASE_URL=os.environ["NEXT_PUBLIC_SUPABASE_URL"]
SUPABASE_KEY=os.environ["SUPABASE_SERVICE_ROLE_KEY"]
db=create_client(SUPABASE_URL,SUPABASE_KEY)
UA="ChitlapakkamTenderAlert/1.0 (public tender notice monitor; configure contact email)"

KEYWORDS=[
 "chitlapakkam","anc colony","chitlapakkam lake","ward 34",
 "tambaram zone 3","tambaram zone iii","zone 3 tambaram"
]
AREA_CONTEXT=["tambaram","chitlapakkam","anc colony","zone 3","zone iii","ward 34"]
CATEGORIES={
 "Roads & footpaths":["road","street","footpath","pavement","bitumen","pothole"],
 "Drainage & water":["storm water","drain","sewer","water supply","pipeline","culvert"],
 "Street lighting":["street light","streetlight","electrical","led light"],
 "Buildings & civic works":["building","toilet","community hall","school","park"],
 "Sanitation":["sanitation","solid waste","garbage","cleaning","desilting"],
 "Other civic procurement":["tender","procurement","work"]
}
SESSION=requests.Session()

retry_strategy = Retry(
    total=3,
    connect=3,
    read=3,
    backoff_factor=2,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"]
)

adapter = HTTPAdapter(max_retries=retry_strategy)
SESSION.mount("https://", adapter)
SESSION.mount("http://", adapter)

SESSION.headers.update({"User-Agent":UA})

def classify(text):
    low=text.lower()
    for category, terms in CATEGORIES.items():
        if any(term in low for term in terms): return category
    return "Other civic procurement"


TENDER_TERMS = [
    "tender", "e-tender", "quotation", "procurement",
    "bid invitation", "invitation to bid",
    "notice inviting tender", "notice inviting",
    "nit", "request for proposal", "rfp",
    "request for quotation", "rfq",
    "expression of interest", "eoi"
]

NOISE_TERMS = [
    "skip to content",
    "scroll back to top",
    "property top defaulter list",
    "zone boundary",
    "city map"
]

def matches(text):
    low = re.sub(r"\s+", " ", text.lower())

    # Reject obvious navigation and irrelevant page content.
    if any(term in low for term in NOISE_TERMS):
        return False

    # Require actual procurement/tender language.
    has_tender_signal = any(term in low for term in TENDER_TERMS)

    if not has_tender_signal:
        return False

    # Chitlapakkam and ANC Colony.
    if any(term in low for term in [
        "chitlapakkam",
        "anc colony",
        "chitlapakkam lake",
        "ward 34"
    ]):
        return True

    # Tambaram-wide opportunities.
    if "tambaram" in low:
        return True

    return False


def stable_id(url,title):
    return hashlib.sha256((url.strip()+"|"+title.strip()).encode()).hexdigest()

def clean(s):
    return re.sub(r"\s+"," ",(s or "")).strip()

def parse_date(s):
    # Keep original date string if parsing is uncertain; frontend displays source text.
    return clean(s) or None

def send_push(payload):
    public=os.getenv("NEXT_PUBLIC_VAPID_PUBLIC_KEY"); private=os.getenv("VAPID_PRIVATE_KEY")
    if not public or not private: return
    subs=db.table("push_subscriptions").select("subscription").execute().data or []
    for row in subs:
        try:
            webpush(subscription_info=row["subscription"], data=json.dumps(payload),
                    vapid_private_key=private,
                    vapid_claims={"sub":os.getenv("VAPID_SUBJECT","mailto:admin@example.com")})
        except WebPushException as exc:
            logging.warning("Push delivery failed: %s",exc)

def notify_email(t):
    host=os.getenv("SMTP_HOST"); user=os.getenv("SMTP_USER"); password=os.getenv("SMTP_PASS")
    recipient=os.getenv("ALERT_EMAIL_TO")
    if not all([host,user,password,recipient]):
        logging.info("SMTP not configured; email skipped.")
        return
    msg=EmailMessage()
    msg["Subject"]="New local tender: "+t["title"]
    msg["From"]=user; msg["To"]=recipient
    msg.set_content(
        f"{t['title']}\n\nLocation: {t.get('location') or 'Not stated'}"
        f"\nDepartment: {t.get('department') or 'Not stated'}"
        f"\nClosing: {t.get('closing_at') or 'Not stated'}"
        f"\nSource: {t['source_url']}\n\nVerify details on the original notice.")
    with smtplib.SMTP(host,int(os.getenv("SMTP_PORT","587")),timeout=25) as server:
        server.starttls(); server.login(user,password); server.send_message(msg)

def store_tender(t):
    t["id"]=stable_id(t["source_url"],t["title"])
    old=db.table("tenders").select("id").eq("id",t["id"]).limit(1).execute().data
    db.table("tenders").upsert(t).execute()
    if not old:
        logging.info("NEW TENDER: %s",t["title"])
        payload={"title":"New local tender discovered","body":t["title"][:150],
                 "url":t["source_url"]}
        send_push(payload); notify_email(t)

def make_tender(title,url,context="",department=None,published=None,closing=None):
    blob=clean(title+" "+context)
    if not title or not matches(blob): return None
    return {"title":clean(title)[:500],"department":department,
            "location":next((k for k in ["Chitlapakkam","ANC Colony","Ward 34","Tambaram Zone 3"]
                             if k.lower() in blob.lower()),None),
            "published_at":parse_date(published),"closing_at":parse_date(closing),
            "estimated_value":None,"category":classify(blob),"source_url":url,
            "status":"Open","match_reason":"Matched locality/ward/zone text; verify notice."}

def parse_html_source(source):
    url=source["url"]
    response=SESSION.get(url,timeout=(15,60)); response.raise_for_status()
    soup=BeautifulSoup(response.text,"html.parser")
    results=[]
    for a in soup.select(source.get("link_selector","a[href]")):
        title=clean(a.get_text(" ",strip=True))
        href=a.get("href")
        if not title or not href: continue
        full=urljoin(url,href)
        # Use the nearest meaningful notice container,
        # rather than accidentally matching the entire page.
        container = a.find_parent(["li", "tr", "article"])
        
        if container is None:
            container = a.parent
        
        parent = clean(container.get_text(" ", strip=True)) if container else title
        
        # Avoid broad page-level context.
        if len(parent) > 1200:
            parent = title
        
        if len(title) < 12 or len(parent) < 20:
            continue
        
        if any(term in title.lower() for term in NOISE_TERMS):
            continue

        t = make_tender(title, full, parent)
        if t:
            results.append(t)

        if full.lower().endswith(".pdf") and (
            matches(title + " " + parent) or source.get("parse_all_pdfs")
        ):
            try:
                pdf = SESSION.get(full, timeout=(15, 60))
                pdf.raise_for_status()
                reader = PdfReader(io.BytesIO(pdf.content))
                body = " ".join(
                    (page.extract_text() or "") for page in reader.pages[:12]
                )
                if matches(body):
                    headline = title if len(title) > 15 else (body[:180] or title)
                    pdf_tender = make_tender(headline, full, body)
                    if pdf_tender:
                        results.append(pdf_tender)
            except Exception as exc:
                logging.warning("PDF parse failed %s: %s", full, exc)

    return results

def parse_feeds():
    feeds=json.loads(os.getenv("RSS_FEEDS","[]"))
    out=[]
    for feed_url in feeds:
        parsed=feedparser.parse(feed_url)
        for entry in parsed.entries:
            title=clean(entry.get("title"))
            link=entry.get("link") or feed_url
            summary=clean(entry.get("summary"))
            t=make_tender(title,link,summary,published=entry.get("published"))
            if t: out.append(t)
    return out

def parse_search_api():
    key=os.getenv("SERPAPI_API_KEY")
    if not key: return []
    queries=json.loads(os.getenv("SEARCH_QUERIES",json.dumps([
      'site:tntenders.gov.in "Chitlapakkam" tender',
      'site:tntenders.gov.in "Tambaram" "Ward 34" tender',
      'site:tnurbantree.tn.gov.in/tambaram tender',
      '"Chitlapakkam" "tender" Tamil Nadu',
      '"Tambaram Zone 3" tender'
    ])))
    out=[]
    for q in queries:
        try:
            r=SESSION.get("https://serpapi.com/search.json",
                params={"engine":"google","q":q,"api_key":key,"location":"Chennai, Tamil Nadu, India","num":20},
                timeout=25)
            r.raise_for_status()
            for item in r.json().get("organic_results",[]):
                title=clean(item.get("title")); url=item.get("link","")
                context=clean(item.get("snippet"))
                t=make_tender(title,url,context,published=item.get("date"))
                if t: out.append(t)
        except Exception as e: logging.warning("Search query failed (%s): %s",q,e)
    return out

def log_run(name,status,detail):
    try: db.table("source_runs").insert({"source_name":name,"status":status,"detail":str(detail)[:1500]}).execute()
    except Exception: logging.exception("Could not log source run")

def main():
    total=0
    for source in json.loads(os.getenv("PUBLIC_LISTING_SOURCES","[]")):
        name=source.get("name",source.get("url","HTML source"))
        try:
            rows=parse_html_source(source)
            for row in rows: store_tender(row); total+=1
            log_run(name,"ok",f"{len(rows)} matching records")
        except Exception as exc:
            logging.exception("HTML source failed: %s",name); log_run(name,"error",exc)
    try:
        rows=parse_feeds()
        for row in rows: store_tender(row); total+=1
        log_run("RSS/Atom feeds","ok",f"{len(rows)} matching records")
    except Exception as exc:
        logging.exception("Feed source failed"); log_run("RSS/Atom feeds","error",exc)
    try:
        rows=parse_search_api()
        for row in rows: store_tender(row); total+=1
        log_run("Google indexed public notices via SerpAPI","ok",f"{len(rows)} matching records" if os.getenv("SERPAPI_API_KEY") else "Skipped: SERPAPI_API_KEY not configured")
    except Exception as exc:
        logging.exception("Search discovery failed"); log_run("Google indexed public notices via SerpAPI","error",exc)
    logging.info("Run complete. Processed %d matching records.",total)

if __name__=="__main__": main()
