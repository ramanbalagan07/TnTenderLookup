# Chitlapakkam Tender Alert

A daily tender discovery dashboard strictly for Chitlapakkam and Tambaram Corporation Zone III.

## Production architecture

- **Dashboard:** Next.js application deployed on Vercel.
- **Database:** Supabase (\`tenders\`, \`push_subscriptions\`, \`source_runs\`).
- **Scheduler:** GitHub Actions, daily at 7:00 AM India Standard Time.
- **Primary discovery:** Reclaim City public archive API, which indexes Tamil Nadu e-Procurement (\`tntenders.gov.in\`) records.
- **Supplementary discovery:** Tambaram Corporation public notice page and linked PDFs.
- **Optional backup discovery:** SerpAPI, one rotating Google search per daily run and a hard limit of 50 reserved search credits per India-calendar month.
- **Notifications:** One consolidated Android/browser push digest after each daily run. An email digest is also sent when SMTP settings are configured.

## Important source limitation

The Reclaim City API is a third-party, read-only archive/index. It is **not** a government-operated TN e-Procurement API. It exposes tender IDs, departments, locations, dates, status and archive detail pages, but it does not guarantee that every government tender is indexed immediately or completely.

The worker requests records marked live and accepts only records whose title, organisation hierarchy, location, work description or place identifies Chitlapakkam or Tambaram Corporation Zone III. It uses the archive's `organisation_path` and fetches full tender details when the list fields do not establish locality. Every decision is logged with the tender ID and the reason for rejection. It retains every archive-live record even when the bid closing date has passed or is missing; the source's live status does not guarantee that bidding remains open, so check the published closing date and original notice. A generic mention of Tambaram, other corporation zones, nearby localities and multi-area matches without the target locality are excluded. It follows API pagination. The dashboard links to the archive detail page; use that page to find the notice documents and verify the tender, original government publication, dates and corrigenda before taking action.

After a complete archive sync, previously imported archive tenders that are no longer returned by the archive's live searches are marked **No Longer Live**. This is a source-listing status only; it does not tell us whether the tender was awarded, cancelled, withdrawn or simply removed from the live index. The old tender record is retained. Status reconciliation is skipped whenever any locality search or pagination fails, preventing an incomplete search from incorrectly changing existing records. If a tender later appears live again, its record is updated back to **Live**.

A successful archive API request does not prove that every tender on the government portal has been discovered. The schedule is daily, so notices first published after the daily check will normally be found on the next successful check, subject to the archive's own ingestion delay.

The worker does **not** solve or bypass CAPTCHA on the government portal.

## Monitoring coverage

The archive worker queries the Tambaram City Municipal Corporation organisation and searches the localities and wards shown on the Tamil Nadu government's official Zone 3 ward map. It verifies a Tambaram Corporation result against its structured `organisation_path`; a non-Zone III organisation chain is rejected. For tenders issued by other departments (for example, PWD), the actual `location` or `place` is checked against the mapped Zone III localities. This allows geographically local government works without accepting unrelated tenders merely because a keyword appeared in their description. The archive's `q` parameter searches title, description, department and reference, not the organisation hierarchy.

Official boundary reference: [Tambaram City Municipal Corporation Zone 3 ward map (Tamil Nadu government PDF)](https://www.tnurbantree.tn.gov.in/tambaram/wp-content/uploads/sites/19/2024/09/Tambaram-Municipal-Corporation-Ward-Map_Zone-3.pdf).

The Tambaram Corporation public notice page and optional SerpAPI searches are subject to the same strict locality check. RSS/Atom support remains available, but no feeds are currently configured.

## Scheduled monitoring

The workflow is \`.github/workflows/tender-monitor.yml\`.

- Scheduled at **7:00 AM IST every day**.
- Can be started manually from GitHub → Actions → **Tender monitor** → Run workflow.
- Overlapping runs are prevented.
- A first successful archive sync quietly establishes the database baseline. It imports matching current live records without sending a bulk notification.
- Later runs add newly discovered tender IDs to the daily digest. One push is sent if new tenders were found; no push is sent when there are no new records.

## SerpAPI usage control

SerpAPI is optional. Add \`SERPAPI_API_KEY\` as a GitHub repository Actions secret to enable it.

- One of the configured search topics is selected in rotation per day.
- A separate Supabase reservation log enforces a **hard maximum of 50 SerpAPI search requests per calendar month (India time)**.
- Failed requests and manual runs still consume a reservation once the request has been reserved, to avoid exceeding the budget.
- The usual scheduled usage is approximately 30–31 searches per month. Manual runs can use additional daily/monthly capacity.
- The usage history is stored in \`source_runs\`; do not clear this table if the monthly cap is to remain accurate.

Check SerpAPI's current pricing and account quota separately. Search results are discovery leads, not authoritative tender notices.

## Required GitHub Actions secrets

- \`NEXT_PUBLIC_SUPABASE_URL\`
- \`SUPABASE_SERVICE_ROLE_KEY\`
- \`NEXT_PUBLIC_VAPID_PUBLIC_KEY\`
- \`VAPID_PRIVATE_KEY\`
- \`VAPID_SUBJECT\`

Optional:
- \`SERPAPI_API_KEY\`
- \`SMTP_HOST\`, \`SMTP_PORT\`, \`SMTP_USER\`, \`SMTP_PASS\`, \`ALERT_EMAIL_TO\`

Keep service-role and VAPID private keys in GitHub/Vercel environment settings only. Never commit or paste secrets into source files.

## Supabase tables

- \`tenders\`: discovered tender records. It can be cleared to restart the tender feed.
- \`push_subscriptions\`: registered browser/device push endpoints. Keep this table to retain Android notification registration.
- \`source_runs\`: monitoring status, failures, daily digest records and SerpAPI monthly reservation history. Keep this table to preserve operational history and the 50-search limit.

## Local development

Requirements: Node.js 20+ and Python 3.11+.

Website:

\`\`\`bash
npm install
npm run dev
\`\`\`

Worker:

\`\`\`bash
python -m venv .venv
# Activate the virtual environment, then:
pip install -r worker/requirements.txt
python worker/monitor.py
\`\`\`

Configure the required environment variables before running the worker locally.

## Operational safeguards

- Keep request rates modest and follow the source provider's terms.
- Confirm tender ID, publication date, closing date, status, location, value and all amendments against the original government notice.
- Third-party archive indexing delays or omissions can cause missed or late alerts.
- The application is an independent discovery aid, not an official government feed or a substitute for checking the original tender notice.
- Before multi-user use, add authentication, user-specific subscription ownership, unsubscribe controls, retention policy and failure alerting.
