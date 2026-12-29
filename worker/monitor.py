"""
Daily tender discovery worker for Chitlapakkam and Tambaram Corporation Zone III.

Discovery sources:
- Reclaim City public archive API, indexing Tamil Nadu e-Procurement records.
- Tambaram Corporation public notices and linked PDFs.
- Optional RSS/Atom feeds configured through RSS_FEEDS.
- Optional SerpAPI Google discovery: one rotating query per day, hard-capped
  at 50 reserved searches per India-calendar month.

The archive is a third-party index, not a government-operated API. Its
ingestion delay and completeness are not guaranteed. Tender details and
amendments must be verified against the original government notice.
This worker does not solve or bypass CAPTCHA.
"""
import os, re, json, hashlib, logging, smtplib, io
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from email.message import EmailMessage
from urllib.parse import urljoin, quote, urlsplit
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
    "bid invitation", "invitation to bid", "notice inviting tender",
    "nit", "request for proposal", "rfp", "request for quotation",
    "rfq", "expression of interest", "eoi",
]

NOISE_TERMS = [
    "skip to content", "scroll back to top", "property top defaulter list",
    "zone boundary", "city map", "stray cattle alert", "alert board",
    "public announcement", "general announcement",
]

# Portal/search/result headings are not procurement opportunities.
GENERIC_TENDER_TITLE_PATTERNS = [
    r"^tender details?$",
    r"^tender results?$",
    r"^results? of tenders?$",
    r"^tenders? in .+$",
    r"^tenders? (?:list|search|portal|dashboard|notice board)$",
    r"^(?:chitlapakkam town panchayat|tambaram city municipal corporation|town panchayat|municipal corporation) tenders?(?: \d{4})?$",
    r"^eprocurement system (?:government of )?tamil nadu$",
    r"^government tenders? across .+$",
    r"\btender analysis\b",
    r"\btender track record\b",
    r"\btenders?\s+(?:details?|results?|list|search|dashboard|portal)\b",
]

ARCHIVE_QUERY_ERRORS = []
ARCHIVE_QUERY_TOTAL = 0

# Localities printed inside the Tamil Nadu government's Tambaram Corporation
# Zone 3 map (official map PDF linked in README). These are geographic
# matches, so they can include tenders issued by PWD or other departments.
ZONE_THREE_LOCALITIES = [
    "chitlapakkam", "chitalapakkam", "hasthinapuram", "sembakkam",
    "gowriwakkam", "rajakilpakkam", "kamarajapuram", "nemilicherry",
    "bharathipuram", "subash nagar", "bavani nagar", "periyar nagar",
    "postal colony", "postal nagar", "ags colony", "senthil nagar",
    "teachers colony", "arul murugan nandavanam nagar", "muthusamy nagar",
    "kuppannaicken nagar", "muthusamy pettai", "vinobaji nagar", "bhavani nagar",
    "jain nagar", "maruthi nagar", "krishna nagar", "mgr nagar",
    "anna nagar", "ponniamman nagar", "tanikai nagar", "indira nagar",
    "kullaran camp", "mdlb colony", "kurinji nagar", "balaji nagar",
    "padmanabha neethaji nagar", "gomathy nagar", "nehru nagar",
    "sarvamangala nagar", "sadasivam nagar", "mf nagar", "kaushik avenue",
    "tellus avenue", "ptc colony", "sanatorium", "madras institute of technology",
    "kumaran kottam", "tempol"
]


def normalized_text(value):
    return re.sub(r"[^a-z0-9]+", " ", clean(value).lower()).strip()

def is_generic_tender_title(title):
    """Reject archive landing-page labels that do not identify a procurement item."""
    normal = normalized_text(title)
    return not normal or any(
        re.search(pattern, normal)
        for pattern in GENERIC_TENDER_TITLE_PATTERNS
    )

def is_official_government_url(value):
    """Only accept primary Indian government or NIC-hosted domains."""
    try:
        host = (urlsplit(str(value or "")).hostname or "").lower().rstrip(".")
        return (
            host == "gov.in" or host.endswith(".gov.in")
            or host == "nic.in" or host.endswith(".nic.in")
        )
    except Exception:
        return False


def has_conflicting_zone(text):
    """Reject Zone I, II or IV references; only Tambaram Zone III is in scope."""
    normal = normalized_text(text)
    zones = re.findall(r"\bzone\s+(i{1,3}|iv|v|[1-5])\b", normal)
    return any(zone not in ("iii", "3") for zone in zones)


def target_area_label(text):
    """Resolve Zone III from a strong locality or a mapped locality plus Tambaram context."""
    normal = normalized_text(text)
    if has_conflicting_zone(normal):
        return None
    if "chitlapakkam" in normal or "chitalapakkam" in normal:
        return "Chitlapakkam"
    has_tambaram = "tambaram" in normal
    has_zone_three = bool(re.search(r"\bzone\s+(?:iii|3)\b", normal))
    if has_tambaram and has_zone_three:
        return "Tambaram Zone III"

    # These named places are sufficiently distinctive to match on their own
    # when they appear in the archive's physical location/place field.
    strong_localities = {
        "sembakkam", "gowriwakkam", "rajakilpakkam", "hasthinapuram",
        "nemilicherry", "kamarajapuram", "ptc colony", "kaushik avenue",
        "tellus avenue", "sanatorium", "madras institute of technology"
    }
    for locality in sorted(ZONE_THREE_LOCALITIES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(locality)}\b", normal):
            if locality in strong_localities or has_tambaram:
                return "Tambaram Zone III"
    return None


def is_target_area(text):
    return target_area_label(text) is not None


def archive_value_text(value):
    """Flatten archive strings, arrays and objects into searchable text."""
    if value is None:
        return ""
    if isinstance(value, dict):
        return " ".join(
            f"{key} {archive_value_text(item_value)}"
            for key, item_value in value.items()
        )
    if isinstance(value, (list, tuple, set)):
        return " ".join(archive_value_text(item_value) for item_value in value)
    return clean(str(value))


def archive_locality_context(item, base):
    """Resolve TCMC zone first, then geographic location using the official Zone 3 map."""
    detail_fields = [
        "title", "short_name", "organisation", "organisation_path",
        "location", "pincode", "work_description", "place", "portal_fields"
    ]

    def from_hierarchy(value):
        normal = normalized_text(archive_value_text(value))
        if "tambaram city municipal corporation" not in normal:
            return None
        zones = re.findall(r"\bzone\s+(i{1,3}|iv|v|[1-5])\b", normal)
        if not zones:
            return None
        return "Tambaram Zone III" if zones[-1] in ("iii", "3") else "OUT_OF_SCOPE"

    def from_physical_location(record):
        # Prefer the archive's actual work location/place. This includes PWD
        # and other departments executing work inside Zone III.
        physical = clean(" ".join([
            archive_value_text(record.get("location")),
            archive_value_text(record.get("place"))
        ]))
        return target_area_label(physical) if physical else None

    hierarchy_area = from_hierarchy(
        item.get("organisation_path") or item.get("organisation")
    )
    parts = [archive_value_text(item.get(key)) for key in detail_fields]
    scope_text = clean(" ".join(part for part in parts if part))
    if hierarchy_area == "Tambaram Zone III":
        physical = clean(" ".join([
            archive_value_text(item.get("location")),
            archive_value_text(item.get("place"))
        ]))
        if has_conflicting_zone(physical):
            return None, scope_text
        return hierarchy_area, scope_text
    if hierarchy_area == "OUT_OF_SCOPE":
        return None, scope_text

    area = from_physical_location(item)
    if area:
        return area, scope_text

    # If physical-location fields are absent, search the remaining description
    # fields for a mapped locality. Do not override an explicit non-target place.
    physical_fields_present = bool(
        clean(archive_value_text(item.get("location")))
        or clean(archive_value_text(item.get("place")))
    )
    if not physical_fields_present:
        area = target_area_label(" ".join([
            archive_value_text(item.get("title")),
            archive_value_text(item.get("short_name")),
            archive_value_text(item.get("work_description")),
            archive_value_text(item.get("portal_fields"))
        ]))
        if area:
            return area, scope_text

    tender_id = clean(str(item.get("tender_id") or ""))
    detail_url = item.get("api_url") or (
        base.rstrip("/") + "/" + quote(tender_id, safe="")
    )
    if tender_id and detail_url:
        try:
            response = SESSION.get(detail_url, timeout=(10, 30))
            response.raise_for_status()
            detail = response.json()
            if isinstance(detail, dict):
                detail_hierarchy = from_hierarchy(
                    detail.get("organisation_path") or detail.get("organisation")
                )
                detail_parts = [archive_value_text(detail.get(key)) for key in detail_fields]
                detail_text = clean(" ".join(part for part in detail_parts if part))
                scope_text = clean(" ".join([scope_text, detail_text]))
                if detail_hierarchy == "Tambaram Zone III":
                    physical = clean(" ".join([
                        archive_value_text(detail.get("location")),
                        archive_value_text(detail.get("place"))
                    ]))
                    if has_conflicting_zone(physical):
                        return None, scope_text
                    return detail_hierarchy, scope_text
                if detail_hierarchy == "OUT_OF_SCOPE":
                    return None, scope_text
                area = from_physical_location(detail)
                if area:
                    return area, scope_text
                detail_physical_present = bool(
                    clean(archive_value_text(detail.get("location")))
                    or clean(archive_value_text(detail.get("place")))
                )
                if not physical_fields_present and not detail_physical_present:
                    area = target_area_label(" ".join([
                        archive_value_text(detail.get("title")),
                        archive_value_text(detail.get("short_name")),
                        archive_value_text(detail.get("work_description")),
                        archive_value_text(detail.get("portal_fields"))
                    ]))
                    if area:
                        return area, scope_text
        except Exception as exc:
            logging.warning(
                "Could not enrich archive locality for tender %s: %s",
                tender_id, exc
            )
    return None, scope_text


def has_tender_signal(text):
    low = normalized_text(text)
    return any(term in low for term in TENDER_TERMS)


def matches(text, title=None, allow_document_body=False):
    """Accept a local opportunity only when procurement evidence is present.

    For ordinary HTML/search results, the title itself must identify a
    procurement opportunity. PDF body text may supply that evidence because
    PDF link labels are often generic (for example, 'Download').
    """
    title_text = normalized_text(title or text)
    context_text = normalized_text(text)

    if is_generic_tender_title(title or text):
        return False
    if any(term in context_text for term in NOISE_TERMS):
        return False

    procurement_in_title = has_tender_signal(title_text)
    procurement_in_body = allow_document_body and has_tender_signal(context_text)
    if not (procurement_in_title or procurement_in_body):
        return False

    return is_target_area(context_text)


def stable_id(url, title):
    """Stable fingerprint for the same notice across URL query variants."""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit((url or "").strip())
    canonical_url = urlunsplit((parts.scheme.lower(), parts.netloc.lower(),
                                parts.path.rstrip("/"), "", ""))
    normalized_title = normalized_text(title)
    identity = f"{parts.netloc.lower()}|{normalized_title}|{canonical_url}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()

def clean(s):
    return re.sub(r"\s+"," ",(s or "")).strip()

def parse_date(s):
    # Keep original date string if parsing is uncertain; frontend displays source text.
    return clean(s) or None

def send_push(payload):
    public = os.getenv("NEXT_PUBLIC_VAPID_PUBLIC_KEY")
    private = os.getenv("VAPID_PRIVATE_KEY")
    if not public or not private:
        logging.warning("Push skipped: VAPID public/private key is not configured.")
        log_run("Web push delivery", "skipped", "VAPID keys are not configured")
        return

    subs = db.table("push_subscriptions").select("endpoint,subscription").execute().data or []
    if not subs:
        logging.warning("Push skipped: no registered subscriptions.")
        log_run("Web push delivery", "skipped", "No registered subscriptions")
        return

    accepted = 0
    failed = 0
    removed = 0
    for row in subs:
        endpoint = row.get("endpoint")
        try:
            response = webpush(
                subscription_info=row["subscription"],
                data=json.dumps(payload),
                vapid_private_key=private,
                vapid_claims={"sub": os.getenv("VAPID_SUBJECT", "mailto:admin@example.com")},
            )
            status_code = getattr(response, "status_code", None)
            accepted += 1
            logging.info("Push accepted by push service (HTTP %s).", status_code or "unknown")
        except WebPushException as exc:
            failed += 1
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            logging.warning("Push delivery rejected (HTTP %s): %s", status_code, exc)
            if status_code in (404, 410) and endpoint:
                try:
                    db.table("push_subscriptions").delete().eq("endpoint", endpoint).execute()
                    removed += 1
                    logging.info("Removed expired push subscription.")
                except Exception:
                    logging.exception("Could not remove expired push subscription.")
        except Exception:
            failed += 1
            logging.exception("Unexpected push delivery error.")

    status = "ok" if failed == 0 else ("partial" if accepted else "error")
    detail = f"Push service accepted {accepted}; failed {failed}; expired subscriptions removed {removed}."
    log_run("Web push delivery", status, detail)
    logging.info(detail)


def notify_email_digest(tenders):
    host=os.getenv("SMTP_HOST"); user=os.getenv("SMTP_USER"); password=os.getenv("SMTP_PASS")
    recipient=os.getenv("ALERT_EMAIL_TO")
    if not all([host,user,password,recipient]):
        logging.info("SMTP not configured; daily digest email skipped.")
        return
    msg=EmailMessage()
    msg["Subject"]=f"Daily local tender digest: {len(tenders)} new tender(s)"
    msg["From"]=user; msg["To"]=recipient
    lines=["New local tenders discovered in today's monitoring run.",""]
    for index,tender in enumerate(tenders,1):
        lines.extend([
            f"{index}. {tender['title']}",
            f"   Location: {tender.get('location') or 'Not stated'}",
            f"   Department: {tender.get('department') or 'Not stated'}",
            f"   Published: {tender.get('published_at') or 'Not stated'}",
            f"   Closing: {tender.get('closing_at') or 'Not stated'}",
            f"   Detail: {tender['source_url']}",
            ""
        ])
    lines.append("Please verify the tender and all amendments on the original government notice before acting.")
    msg.set_content("\n".join(lines))
    with smtplib.SMTP(host,int(os.getenv("SMTP_PORT","587")),timeout=25) as server:
        server.starttls(); server.login(user,password); server.send_message(msg)


def send_daily_digest(tenders):
    if not tenders:
        log_run("Daily tender digest", "ok", "No newly discovered tenders; no notification sent.")
        logging.info("Daily digest: no new tenders.")
        return
    count=len(tenders)
    first=clean(tenders[0]["title"])
    body=f"{count} new local tender(s). {first}"
    if count>1:
        body+=f" (+{count-1} more)"
    payload={
        "title":f"Daily tender digest: {count} new",
        "body":body[:150],
        "url":"https://tn-tender-lookup.vercel.app/"
    }
    send_push(payload)
    notify_email_digest(tenders)
    log_run("Daily tender digest", "ok", f"Digest created for {count} newly discovered tender(s).")
    logging.info("Daily tender digest sent for %d new tender(s).", count)


def store_tender(t):
    t["id"]=t.get("id") or stable_id(t["source_url"],t["title"])
    old=db.table("tenders").select("id").eq("id",t["id"]).limit(1).execute().data
    db.table("tenders").upsert(t).execute()
    if not old:
        logging.info("NEW TENDER QUEUED FOR DAILY DIGEST: %s",t["title"])
        return True
    return False

def make_tender(title,url,context="",department=None,published=None,closing=None,
                allow_document_body=False):
    # HTML, RSS and Google discovery records must link to a government/NIC
    # primary source. Third-party indexes are handled separately by the
    # archive importer, with its own tender-ID and locality validation.
    if not is_official_government_url(url):
        return None
    blob=clean(title+" "+context+" "+(department or ""))
    if not title or is_generic_tender_title(title):
        return None
    if not matches(blob, title=title, allow_document_body=allow_document_body):
        return None
    local_area = ("Chitlapakkam" if "chitlapakkam" in normalized_text(blob)
                  else "Tambaram Zone III")
    return {"title":clean(title)[:500],"department":department,
            "location":local_area,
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
                if matches(body, title=title, allow_document_body=True):
                    headline = title if has_tender_signal(title) else (body[:180] or title)
                    pdf_tender = make_tender(headline, full, body, allow_document_body=True)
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
      'site:gov.in "Chitlapakkam" (tender OR quotation OR NIT)',
      'site:gov.in "Sembakkam" (tender OR quotation OR NIT)',
      'site:gov.in "Tambaram Corporation" "Zone 3" tender',
      'site:nic.in "Chitlapakkam" tender Tamil Nadu',
      'site:nic.in "Sembakkam" tender Tamil Nadu'
    ])))
    out=[]
    # One rotating Google query per daily run: five topic queries cycle
    # across days, keeping scheduled usage near 30-31 credits per month.
    if not queries:
        return out
    ist_today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    selected_query = queries[ist_today.toordinal() % len(queries)]
    for q in [selected_query]:
        try:
            r=SESSION.get("https://serpapi.com/search.json",
                params={"engine":"google","q":q,"api_key":key,"location":"Chennai, Tamil Nadu, India","num":20},
                timeout=25)
            r.raise_for_status()
            for item in r.json().get("organic_results",[]):
                title=clean(item.get("title")); url=item.get("link","")
                context=clean(item.get("snippet"))

                # Google snippets may be generated for directory/profile pages.
                # Never ingest a search hit unless the clicked result itself is
                # hosted by an Indian government / NIC domain.
                if not is_official_government_url(url):
                    logging.info(
                        "Search candidate rejected: non-government source title=%s url=%s",
                        title, url
                    )
                    continue
                if is_generic_tender_title(title):
                    logging.info(
                        "Search candidate rejected: generic portal/page title=%s url=%s",
                        title, url
                    )
                    continue

                t=make_tender(title,url,context,published=item.get("date"))
                if t:
                    host = urlsplit(url).hostname or "government domain"
                    t["match_reason"] = (
                        "Source: Official government search result | Host: "
                        + host + ". Check the original tender notice and corrigenda."
                    )
                    out.append(t)
        except Exception as e: logging.warning("Search query failed (%s): %s",q,e)
    return out

def parse_archive_api():
    """Discover live TN e-procurement tenders through the public Reclaim City index."""
    global ARCHIVE_QUERY_ERRORS, ARCHIVE_QUERY_TOTAL
    ARCHIVE_QUERY_ERRORS = []
    base = os.getenv("TENDER_ARCHIVE_API_URL", "https://api.reclaim.city/tenders/v1/tenders")
    # The archive's q parameter searches title/description/department/reference,
    # not organisation_path. Search the exact Zone III organisation hierarchy
    # and supplement it with named localities/wards on the official Zone 3 map.
    searches = [
        ("Zone III organisation path", {
            "org": "Directorate Of Municipal Administration||Tambaram City Municipal Corporation||ZONE 3 - SEMBAKKAM"
        }),
        ("Chitlapakkam", {"q": "Chitlapakkam"}),
        ("Sembakkam", {"q": "Sembakkam"}),
        ("Gowriwakkam", {"q": "Gowriwakkam"}),
        ("Rajakilpakkam", {"q": "Rajakilpakkam"}),
        ("Hasthinapuram", {"q": "Hasthinapuram"}),
        ("Nemilicherry", {"q": "Nemilicherry"}),
        ("Bharathipuram", {"q": "Bharathipuram"}),
        ("Subash Nagar", {"q": "Subash Nagar"}),
        ("Ward 22", {"q": "Ward 22 Tambaram"}),
        ("Ward 23", {"q": "Ward 23 Tambaram"}),
        ("Ward 25", {"q": "Ward 25 Tambaram"}),
        ("Ward 34", {"q": "Ward 34 Tambaram"}),
        ("Ward 35", {"q": "Ward 35 Tambaram"}),
        ("Ward 36", {"q": "Ward 36 Tambaram"}),
        ("Ward 37", {"q": "Ward 37 Tambaram"}),
        ("Ward 38", {"q": "Ward 38 Tambaram"}),
        ("Ward 39", {"q": "Ward 39 Tambaram"}),
        ("Ward 40", {"q": "Ward 40 Tambaram"}),
        ("Ward 41", {"q": "Ward 41 Tambaram"}),
        ("Ward 42", {"q": "Ward 42 Tambaram"}),
        ("Ward 43", {"q": "Ward 43 Tambaram"}),
        ("Ward 44", {"q": "Ward 44 Tambaram"}),
        ("Anna Nagar", {"q": "Anna Nagar Tambaram"}),
        ("Bavani Nagar", {"q": "Bavani Nagar Tambaram"}),
        ("Periyar Nagar", {"q": "Periyar Nagar Tambaram"}),
        ("Postal Colony", {"q": "Postal Colony Tambaram"}),
        ("Postal Nagar", {"q": "Postal Nagar Tambaram"}),
        ("AGS Colony", {"q": "AGS Colony Tambaram"}),
        ("Senthil Nagar", {"q": "Senthil Nagar Tambaram"}),
        ("Teachers Colony", {"q": "Teachers Colony Tambaram"}),
        ("Arul Murugan Nandavanam Nagar", {"q": "Arul Murugan Nandavanam Nagar"}),
        ("Muthusamy Nagar", {"q": "Muthusamy Nagar Tambaram"}),
        ("Kuppannaicken Nagar", {"q": "Kuppannaicken Nagar"}),
        ("Muthusamy Pettai", {"q": "Muthusamy Pettai"}),
        ("Vinobaji Nagar", {"q": "Vinobaji Nagar Tambaram"}),
        ("Bhavani Nagar", {"q": "Bhavani Nagar Tambaram"}),
        ("Jain Nagar", {"q": "Jain Nagar Tambaram"}),
        ("Maruthi Nagar", {"q": "Maruthi Nagar Tambaram"}),
        ("Krishna Nagar", {"q": "Krishna Nagar Tambaram"}),
        ("MGR Nagar", {"q": "MGR Nagar Tambaram"}),
        ("Ponniamman Nagar", {"q": "Ponniamman Nagar Tambaram"}),
        ("Tanikai Nagar", {"q": "Tanikai Nagar Tambaram"}),
        ("Indira Nagar", {"q": "Indira Nagar Tambaram"}),
        ("Sarvamangala Nagar", {"q": "Sarvamangala Nagar"}),
        ("Sadasivam Nagar", {"q": "Sadasivam Nagar"}),
        ("MF Nagar", {"q": "MF Nagar Tambaram"}),
        ("Kaushik Avenue", {"q": "Kaushik Avenue"}),
        ("Tellus Avenue", {"q": "Tellus Avenue"}),
        ("PTC Colony", {"q": "PTC Colony Tambaram"}),
        ("Sanatorium", {"q": "Sanatorium Chitlapakkam"}),
        ("MIT", {"q": "Madras Institute of Technology Tambaram"}),
        ("Kumaran Kottam", {"q": "Kumaran Kottam"}),
        ("Kamarajapuram", {"q": "Kamarajapuram Tambaram"}),
        ("Tempol", {"q": "Tempol Chitlapakkam"}),
    ]
    ARCHIVE_QUERY_TOTAL = len(searches)
    out, seen = [], set()
    for query, search_filter in searches:
        try:
            params = {
                **search_filter, "limit": 100,
                "sort": "published_desc", "status": "live"
            }
            next_url = base
            page_count = 0
            while next_url and page_count < 101:
                response = SESSION.get(next_url, params=params if page_count == 0 else None, timeout=(15, 45))
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                    raise ValueError("Archive response does not contain a valid results list.")
                records = payload["results"]
                page_count += 1
                reported_count = payload.get("count")
                if page_count == 1 and reported_count is not None:
                    try:
                        reported_count = int(reported_count)
                    except (TypeError, ValueError):
                        raise ValueError("Archive response has an invalid total count.")
                    if reported_count > 0 and not records:
                        raise ValueError("Archive reported matching tenders but returned an empty first page.")
                logging.info("Tender archive query %s page %d: total=%s returned=%s", query, page_count, payload.get("count", "unknown"), len(records))
                for item in records:
                    tender_id = clean(str(item.get("tender_id") or ""))
                    title = clean(item.get("title") or "")
                    organisation = clean(item.get("organisation") or "")
                    organisation_path = item.get("organisation_path") or []
                    hierarchy = archive_value_text(organisation_path)
                    location = clean(item.get("location") or "")
                    status = clean(item.get("status") or "").lower()
                    published = clean(item.get("published_at") or "")
                    closing = clean(item.get("closing_at") or "")
                    if not tender_id or not title or tender_id in seen or status != "live":
                        continue

                    # Some archive search results are category/landing pages rather
                    # than an individual tender. Prefer a real work description if
                    # the archive supplies one; otherwise reject the generic label.
                    display_title = title
                    if is_generic_tender_title(display_title):
                        alternatives = [
                            archive_value_text(item.get("work_description")),
                            archive_value_text(item.get("short_name")),
                        ]
                        display_title = next(
                            (candidate for candidate in alternatives
                             if candidate and len(candidate) >= 12
                             and not is_generic_tender_title(candidate)),
                            ""
                        )
                        if not display_title:
                            logging.info(
                                "Archive candidate rejected: id=%s reason=generic page/result title (%s)",
                                tender_id, title
                            )
                            seen.add(tender_id)
                            continue

                    local, scope_blob = archive_locality_context(item, base)
                    # A query hit is not enough: confirm the locality from the
                    # tender's own title, organisation hierarchy, location,
                    # work description or place fields.
                    if not local:
                        reason = (
                            "conflicting non-target zone"
                            if has_conflicting_zone(scope_blob)
                            else "no Chitlapakkam / Tambaram Zone III evidence"
                        )
                        logging.info(
                            "Archive candidate rejected: id=%s query=%s reason=%s "
                            "organisation_path=%s location=%s",
                            tender_id, query, reason, hierarchy or "not provided",
                            location or "not provided"
                        )
                        seen.add(tender_id)
                        continue

                    # The archive's own status is authoritative for this import:
                    # retain every record marked live, even when the bid deadline
                    # has passed or the archive has no parseable closing date.
                    normal = normalized_text(scope_blob)
                    url = (item.get("page_url") or item.get("archive_page") or item.get("url")
                           or ("https://tenders.reclaimchennai.city/tender/" + tender_id))
                    detail_parts = [
                        archive_value_text(item.get(key))
                        for key in ["work_description", "place"]
                    ]
                    category_blob = clean(" ".join([title, organisation, hierarchy, location] + detail_parts))
                    if local == "Tambaram Zone III" and "tambaram" not in normalized_text(location):
                        display_location = f"Tambaram Zone III — {location}" if location else local
                    else:
                        display_location = location or local
                    display_department = hierarchy or organisation or None
                    logging.info(
                        "Archive candidate accepted: id=%s scope=%s organisation_path=%s location=%s",
                        tender_id, local, hierarchy or "not provided",
                        location or "not provided"
                    )
                    seen.add(tender_id)
                    out.append({
                        "id": hashlib.sha256(("tntenders|" + tender_id).encode("utf-8")).hexdigest(),
                        "title": display_title[:500], "department": display_department,
                        "location": display_location, "published_at": parse_date(published),
                        "closing_at": parse_date(closing), "estimated_value": clean(str(item.get("value_raw") or "")) or None,
                        "category": classify(category_blob), "source_url": url, "status": "Live",
                        "match_reason": ("Source: TN Tender Archive | Scope: " + local + ". Live TN e-Procurement record " + tender_id
                                         + "; locality checked against archive organisation hierarchy and tender details. Archive live status does not guarantee bidding remains open; verify original government notice.")
                    })
                next_url = payload.get("next")
            if next_url:
                ARCHIVE_QUERY_ERRORS.append(query + " (pagination exceeded API offset ceiling)")
        except Exception:
            ARCHIVE_QUERY_ERRORS.append(query)
            logging.exception("Tender archive query failed (%s)", query)
    return out

def purge_out_of_scope_tenders():
    """Remove records imported by the previous broad Tambaram locality filter."""
    try:
        records = []
        page_size = 1000
        offset = 0
        while True:
            page = (db.table("tenders")
                    .select("id,title,location,department,match_reason,source_url")
                    .range(offset, offset + page_size - 1)
                    .execute().data or [])
            records.extend(page)
            if len(page) < page_size:
                break
            offset += page_size
        stale_ids = []
        for row in records:
            reason = row.get("match_reason") or ""
            # Preserve records whose strict archive scope was verified from
            # organisation_path / tender detail fields on import.
            verified_archive_scope = (
                reason.startswith("Source: TN Tender Archive | Scope: Chitlapakkam.")
                or reason.startswith("Source: TN Tender Archive | Scope: Tambaram Zone III.")
            )
            searchable = " ".join([
                row.get("title") or "",
                row.get("location") or "",
                row.get("department") or "",
                reason,
            ])
            # Purge previously imported portal/result headings as well as
            # records outside the geographic boundary. Keep genuine historic tenders.
            if is_generic_tender_title(row.get("title") or ""):
                stale_ids.append(row["id"])
            elif not verified_archive_scope and not is_official_government_url(row.get("source_url")):
                # Remove legacy SEO directories, vendor profiles and generated
                # tender-roundup pages that entered through broad Google search.
                stale_ids.append(row["id"])
            elif not verified_archive_scope and not is_target_area(searchable):
                stale_ids.append(row["id"])
        for start in range(0, len(stale_ids), 100):
            batch = stale_ids[start:start + 100]
            if batch:
                db.table("tenders").delete().in_("id", batch).execute()
        if stale_ids:
            logging.info("Removed %d previously stored tender(s) outside Chitlapakkam / Tambaram Zone III.", len(stale_ids))
        else:
            logging.info("No out-of-scope tender records to remove.")
        return len(stale_ids)
    except Exception:
        logging.exception("Could not clean previously imported out-of-scope tenders.")
        return 0


def reconcile_archive_lifecycle(current_live_ids):
    """Mark previously imported archive tenders absent from a complete live sync."""
    records = []
    page_size = 1000
    offset = 0
    while True:
        page = (db.table("tenders")
                .select("id,status,match_reason")
                .range(offset, offset + page_size - 1)
                .execute().data or [])
        records.extend(page)
        if len(page) < page_size:
            break
        offset += page_size
    archive_records = []
    for row in records:
        reason = row.get("match_reason") or ""
        is_archive_record = (
            reason.startswith("Source: TN Tender Archive |")
            or reason.startswith("Scope:")
            or "Live TN e-Procurement record" in reason
        )
        if is_archive_record:
            archive_records.append(row)

    stale_ids = [
        row["id"] for row in archive_records
        if row.get("id") not in current_live_ids
        and row.get("status") != "No Longer Live"
    ]
    changed = 0
    for start in range(0, len(stale_ids), 100):
        batch = stale_ids[start:start + 100]
        (db.table("tenders")
         .update({"status": "No Longer Live"})
         .in_("id", batch).execute())
        changed += len(batch)
    logging.info(
        "Archive lifecycle reconciliation: %d currently live; %d marked No Longer Live.",
        len(current_live_ids), changed
    )
    return changed


def log_run(name,status,detail):
    try: db.table("source_runs").insert({"source_name":name,"status":status,"detail":str(detail)[:1500]}).execute()
    except Exception: logging.exception("Could not log source run")

def main():
    total=0
    daily_new_tenders=[]
    purge_out_of_scope_tenders()
    # Until one full archive sync succeeds, quietly baseline all discovery
    # sources so the first deployment does not send alerts for old notices.
    try:
        baseline_rows = (db.table("source_runs").select("id")
                         .eq("source_name", "TN tender archive API")
                         .eq("status", "ok").limit(1).execute().data or [])
        suppress_new_notifications = not bool(baseline_rows)
    except Exception:
        logging.exception("Could not verify initial baseline; suppressing new-record alerts.")
        suppress_new_notifications = True

    for source in json.loads(os.getenv("PUBLIC_LISTING_SOURCES","[]")):
        name=source.get("name",source.get("url","HTML source"))
        try:
            rows=parse_html_source(source)
            for row in rows:
                is_new=store_tender(row)
                if is_new and not suppress_new_notifications:
                    daily_new_tenders.append(row)
                total+=1
            log_run(name,"ok",f"{len(rows)} matching records")
        except Exception as exc:
            logging.exception("HTML source failed: %s",name); log_run(name,"error",exc)
    try:
        rows=parse_archive_api()
        # Quietly import the current live-tender set once before enabling alerts.
        # If even one locality query fails, keep baseline mode for the next run.
        baseline_mode = False
        try:
            baseline_rows = (db.table("source_runs").select("id")
                             .eq("source_name", "TN tender archive API")
                             .eq("status", "ok").limit(1).execute().data or [])
            baseline_mode = not bool(baseline_rows)
        except Exception:
            logging.exception("Could not verify tender archive baseline; suppressing first-sync alerts.")
            baseline_mode = True
        for row in rows:
            is_new=store_tender(row)
            if is_new and not baseline_mode:
                daily_new_tenders.append(row)
            total+=1

        if ARCHIVE_QUERY_ERRORS:
            # Never change stored lifecycle states on an incomplete archive sync.
            skipped_detail = (
                "Skipped because not all locality searches completed: "
                + ", ".join(ARCHIVE_QUERY_ERRORS)
            )
            log_run("TN tender archive lifecycle", "skipped", skipped_detail)
            state = "error" if len(ARCHIVE_QUERY_ERRORS) == ARCHIVE_QUERY_TOTAL else "partial"
            detail = f"{len(rows)} matching live records; failed queries: {', '.join(ARCHIVE_QUERY_ERRORS)}"
            if baseline_mode:
                detail += "; baseline not complete, notifications suppressed"
            log_run("TN tender archive API", state, detail)
        else:
            current_live_ids = {row["id"] for row in rows if row.get("id")}
            changed = reconcile_archive_lifecycle(current_live_ids)
            log_run(
                "TN tender archive lifecycle", "ok",
                f"Complete live sync: {len(current_live_ids)} currently live; "
                f"{changed} previously stored records marked No Longer Live."
            )
            detail = f"{len(rows)} matching live records; all locality searches completed"
            if baseline_mode:
                detail += "; initial baseline import, notifications suppressed"
            log_run("TN tender archive API", "ok", detail)
    except Exception as exc:
        logging.exception("TN tender archive API failed")
        log_run("TN tender archive API", "error", exc)
    try:
        rows=parse_feeds()
        for row in rows:
            is_new=store_tender(row)
            if is_new and not suppress_new_notifications:
                daily_new_tenders.append(row)
            total+=1
        log_run("RSS/Atom feeds","ok",f"{len(rows)} matching records")
    except Exception as exc:
        logging.exception("Feed source failed"); log_run("RSS/Atom feeds","error",exc)
    serpapi_name = "Google indexed public notices via SerpAPI"
    if not os.getenv("SERPAPI_API_KEY"):
        log_run(serpapi_name, "skipped", "SERPAPI_API_KEY not configured")
    else:
        # Supabase stores checked_at in UTC; compare its India-local calendar date.
        # Reserve the daily slot before calling SerpAPI so a failed run cannot
        # repeatedly consume the monthly quota on every half-hour worker cycle.
        ist_now = datetime.now(ZoneInfo("Asia/Kolkata"))
        try:
            recent = (db.table("source_runs").select("checked_at,status,detail")
                      .eq("source_name", serpapi_name)
                      .in_("status", ["running", "ok", "error", "partial"])
                      .order("checked_at", desc=True).limit(1).execute().data or [])
            already_used = False
            if recent and recent[0].get("checked_at"):
                detail = (recent[0].get("detail") or "").lower()
                was_missing_key_skip = "serpapi_api_key not configured" in detail
                if not was_missing_key_skip:
                    last = datetime.fromisoformat(recent[0]["checked_at"].replace("Z", "+00:00"))
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                    already_used = last.astimezone(ZoneInfo("Asia/Kolkata")).date() == ist_now.date()
        except Exception:
            logging.exception("Could not check SerpAPI daily quota; skipping to protect quota.")
            already_used = True

        if already_used:
            log_run(serpapi_name, "skipped", "One SerpAPI discovery search already reserved or completed today (India time).")
        else:
            # Hard monthly budget: count reservations, not successes, so failures
            # and manual retries cannot accidentally spend more than 50 credits.
            ist_zone = ZoneInfo("Asia/Kolkata")
            month_start = datetime(ist_now.year, ist_now.month, 1, tzinfo=ist_zone)
            if ist_now.month == 12:
                next_month = datetime(ist_now.year + 1, 1, 1, tzinfo=ist_zone)
            else:
                next_month = datetime(ist_now.year, ist_now.month + 1, 1, tzinfo=ist_zone)
            try:
                reservations = (db.table("source_runs").select("id")
                                .eq("source_name", "SerpAPI monthly query reservation")
                                .gte("checked_at", month_start.astimezone(timezone.utc).isoformat())
                                .lt("checked_at", next_month.astimezone(timezone.utc).isoformat())
                                .limit(51).execute().data or [])
            except Exception:
                logging.exception("Could not verify monthly SerpAPI budget; skipping to protect quota.")
                reservations = [None] * 50

            if len(reservations) >= 50:
                log_run(serpapi_name, "skipped", "Monthly cap reached: 50 SerpAPI search credits reserved this calendar month.")
            else:
                # Reserve before making the request; a failed request still counts
                # toward the cap to guarantee we never exceed the configured budget.
                log_run("SerpAPI monthly query reservation", "ok",
                        f"Reserved search {len(reservations) + 1} of 50 for {ist_now.strftime('%Y-%m')}.")
                log_run(serpapi_name, "ok", "One daily SerpAPI discovery search reserved; batch started (India time).")
                try:
                    rows=parse_search_api()
                    for row in rows:
                        is_new=store_tender(row)
                        if is_new and not suppress_new_notifications:
                            daily_new_tenders.append(row)
                        total+=1
                    log_run(serpapi_name, "ok", f"{len(rows)} matching records; one daily search completed")
                except Exception as exc:
                    logging.exception("Search discovery failed")
                    log_run(serpapi_name, "error", exc)
    send_daily_digest(daily_new_tenders)
    logging.info("Run complete. Processed %d matching records; %d new tenders queued for daily digest.",total,len(daily_new_tenders))

if __name__=="__main__": main()
