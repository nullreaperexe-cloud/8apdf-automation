# Setup required before using production

**Code is committed to the new repository; live activation is pending. The new repository has been authorized for read-only audit in the Edge gateway; write permission remains intentionally disabled until cutover.**

## 1. Make the existing repository private

Open https://github.com/nullreaperexe-cloud/8apdf-automation/settings and use Danger Zone → Change repository visibility → Make private. The workflow intentionally refuses to process authenticated school data in public repositories.

## 2. Actions repository secrets

Settings → Secrets and variables → Actions → New repository secret:

| Name | Value |
|---|---|
| EDUSECURE_USERNAME | Authorized ParentApp login |
| EDUSECURE_PASSWORD | Authorized ParentApp password |
| EDUSECURE_PRIVATE_STUDENT_NAMES | Comma-separated protected names/variants; mandatory before publishing |
| SUPABASE_URL | `https://xudhjwojgxblbsebkzso.supabase.co` (legacy verified project origin) |
| CLOUDFLARE_API_TOKEN | Workers AI API token; optional, deterministic fallback available |
| CLOUDFLARE_ACCOUNT_ID | Cloudflare account ID, required with token |
| GDRIVE_BACKUP_OAUTH_JSON | Optional OAuth credentials JSON (private) |
| GDRIVE_BACKUP_CLIENT_ID | Optional; alternative to JSON |
| GDRIVE_BACKUP_CLIENT_SECRET | Optional; alternative to JSON |
| GDRIVE_BACKUP_REFRESH_TOKEN | Optional; alternative to JSON |
| GDRIVE_BACKUP_FOLDER_ID | Optional target folder ID |

Variables (not secrets): optional `CLOUDFLARE_MODEL` = `@cf/google/gemma-4-26b-a4b-it`; `SUPABASE_OIDC_AUDIENCE` = `8apdf-supabase-sync` unless server configuration differs; `EDUSECURE_ALLOWED_HOSTS` = explicit approved attachment hosts only; `SYNC_ENABLE_PUBLISH` = leave unset until validation. Set to `1` only after approval. No public Supabase key or service role key is needed in Actions.

## 3. Backend prerequisites (administrator only)

The current Edge gateway verifies GitHub OIDC repository, branch, event and audience claims. The new repo must be explicitly authorized server-side (`nullreaperexe-cloud/8apdf-automation`, `refs/heads/main`). Do not weaken the checks or disable JWT verification merely to bypass an error. Ensure gateway inventory is complete (pagination if needed), the existing insert/publish actions return explicit booleans plus an identity or readable record, and server-side unique constraints cover material ID/canonical PDF URL and announcement source ID. For cross-URL SHA256 duplicate guarantees across cache loss, a server-managed content digest index is also needed. No schema changes or Edge deployments are included or performed. The `publishAnnouncement` legacy contract may derive source_message_id from id; verify whether it accepts the new field and handles existing legacy IDs. AI metadata update requires a separately authorized idempotent update action; this project does not invent one.

## 4. Live validation (read only)

Keep `SYNC_ENABLE_PUBLISH` unset. Run Actions → 8aPDF automation → Run workflow → `audit`. Verify section availability, every bottom confirmation, all source attachment counts, no false card detections, missing identities and private-message filtering against the authorized portal manually. Do not publish private pupil data, school records or copyrighted content without permission. Check site access controls and whether EduSecure PDF URLs can actually be accessed by intended library users. Do not bypass login or expose signed URLs. Calibrate selectors and attachment allowlist from the audit first. No screenshot or page source is automatically uploaded to GitHub; local diagnostics are explicit opt-in only.

Run `full` with publication disabled for additional dry validation. Only after comparing results and verifying backend constraints, turn on `SYNC_ENABLE_PUBLISH=1`. Disable the old worker yourself before enabling the new one: concurrency groups do not cross repositories. Start one manually dispatched `full` run if needed, then normal scheduled sync. Do not run legacy and new publisher concurrently.

### Drive and continuous workers
The existing `GDRIVE_BACKUP_*` secrets are used for per-record backups. No separate PDF-enable variable or additional API token is needed. Keep the backup folder private. Check the worker log for `[OK] DRIVE` and the summary for pending backup attempts. The workflow requests a new normal worker after the current five-hour worker exits and saves its cache; GitHub scheduling provides a fallback if dispatch fails. Do not switch this live repository to public: both GitHub workflow and server-side authorization require private visibility.

### Drive OAuth troubleshooting
The worker prefers a complete `GDRIVE_BACKUP_OAUTH_JSON` credential set, then tries a complete independent set of the three `GDRIVE_BACKUP_CLIENT_ID`, `GDRIVE_BACKUP_CLIENT_SECRET`, and `GDRIVE_BACKUP_REFRESH_TOKEN` secrets. Never mix different OAuth clients. A downloaded client JSON alone does not contain a refresh token. A separate refresh token can supplement it only when the client credentials agree or are absent. `drive_oauth_invalid_grant` means Google rejected the refresh grant; obtain a fresh refresh token for the same OAuth client and authorized Drive account (check whether the OAuth consent screen is in Testing). `drive_oauth_invalid_client` means check the client credentials. No OAuth response body or credential values are logged. Website publication remains independent and failed backups remain queued.
