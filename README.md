# Chitlapakkam Tender Alert — deployable starter

A Next.js web dashboard, Supabase database, Python discovery worker, browser push and optional email alerts.

## Coverage
- Chitlapakkam and ANC Colony
- Chitlapakkam Lake
- Tambaram Zone 3 / Zone III
- Ward 34 when the notice also identifies Tambaram
- Wider Tambaram notices only when locality/zone context supports a match

## What this package does and does not do
- The dashboard reads saved tender records from Supabase.
- The worker checks configured public HTML notice pages, RSS/Atom feeds, PDF notices linked from those pages, and (optionally) Google-indexed public notices via SerpAPI.
- It de-duplicates notices and sends Web Push and optional SMTP email for newly discovered records.
- It does **not** solve, bypass, or automate CAPTCHA. Tamil Nadu e-Procurement's advanced/active tender search and tender status pages currently show CAPTCHA. Its homepage exposes a latest-tenders section in its public web presentation, but the page is a JavaScript application and must be validated with an approved data route before relying on it.
- A source is only as complete as its public pages, indexing and configured adapters. The application must not be treated as an official government feed or as a substitute for checking the original tender notice.

## Verified starting sources
1. Tamil Nadu e-Procurement: https://tntenders.gov.in/ — primary official source. Latest tenders/corrigenda are presented on the homepage; advanced search is CAPTCHA-protected.
2. Tambaram City Municipal Corporation: https://www.tnurbantree.tn.gov.in/tambaram/ — official local-body notices and downloads.
3. Central Public Procurement Portal: https://eprocure.gov.in/eprocure/app — supplementary central procurement.
4. GeM: https://gem.gov.in/ — supplementary government marketplace.
5. Tamil Nadu Government: https://www.tn.gov.in/ — department notice discovery.

A public Tambaram Corporation notice has directed bidders to the Tamil Nadu portal and the corporation website for tender documents. Validate source availability and terms before scheduling crawls.

## Fastest deployment path

### A. Create Supabase database
1. Create a project at https://supabase.com/.
2. Open SQL Editor and run `supabase/schema.sql`.
3. Copy Project URL and `service_role` key from Project Settings → API.
4. Keep the service role key secret. Never place it in a `NEXT_PUBLIC_` variable.

### B. Deploy the website to Vercel
1. Create a GitHub repository and upload this project.
2. Import the repository into https://vercel.com/ and deploy as a Next.js app.
3. Set these Vercel environment variables:
   - `NEXT_PUBLIC_SUPABASE_URL`
   - `SUPABASE_SERVICE_ROLE_KEY`
   - `NEXT_PUBLIC_VAPID_PUBLIC_KEY`
4. Redeploy after setting variables.

### C. Configure browser push
1. Generate a VAPID key pair on a trusted local machine: `npx web-push generate-vapid-keys`.
2. Add the public key to Vercel as `NEXT_PUBLIC_VAPID_PUBLIC_KEY`.
3. Add the same public key and the private key as GitHub repository Actions secrets:
   - `NEXT_PUBLIC_VAPID_PUBLIC_KEY`
   - `VAPID_PRIVATE_KEY`
   - `VAPID_SUBJECT` (e.g. `mailto:you@example.com`)
4. The user opens the HTTPS website and chooses **Enable browser alerts**. Permission must be granted on each browser/device.

### D. Configure the scheduled monitor
A GitHub Actions workflow is included at `.github/workflows/tender-monitor.yml`. It runs at minute 7 and 37 each hour and can also be started manually from Actions → Tender monitor → Run workflow.

Add these GitHub repository Actions secrets:
- `NEXT_PUBLIC_SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `NEXT_PUBLIC_VAPID_PUBLIC_KEY`
- `VAPID_PRIVATE_KEY`
- `VAPID_SUBJECT`
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `ALERT_EMAIL_TO` (optional email fallback)
- `SERPAPI_API_KEY` (optional; enables Google-indexed tender discovery via SerpAPI)

The workflow already checks the official Tambaram Corporation page and parses linked PDFs for locality references. The page structure can change; check the worker logs after the first manual run.

### E. Optional indexed discovery
Create a SerpAPI account/key and add `SERPAPI_API_KEY` in GitHub Actions secrets. Default queries look for:
- `site:tntenders.gov.in "Chitlapakkam" tender`
- `site:tntenders.gov.in "Tambaram" "Ward 34" tender`
- Tambaram Corporation notices
- Chitlapakkam and Tambaram Zone 3 tender mentions

SerpAPI is a third-party paid service; check its current pricing and usage limits. Search-index results can be delayed or incomplete. Verify every result against its official source.

### F. Optional email alerts
Configure SMTP details in GitHub Actions secrets. Email is sent only for newly stored tender IDs. Test with a controlled record before relying on production notifications.

## Local development
- Node.js 20+
- `npm install`
- Copy `.env.example` to `.env.local` and configure Supabase/VAPID.
- `npm run dev`
- Worker: `python -m venv .venv`, activate it, `pip install -r worker/requirements.txt`, configure worker environment, then `python worker/monitor.py`.

## Important operational safeguards
- No CAPTCHA solving or access-control circumvention.
- Keep request rates modest and obey each source's terms and robots guidance.
- Confirm dates, values, ward/zone references, tender IDs and source URLs against the official notice.
- The current generic HTML/PDF parser is a starter adapter. A production-grade Tamil Nadu e-Procurement adapter requires an approved, stable, non-CAPTCHA data feed or documented API. Do not assume a search-engine result captures every tender.
- Before multi-user use, add authentication, user-specific push subscription ownership, unsubscribe controls, retention policy and monitoring/alerting for failed scheduled runs.
