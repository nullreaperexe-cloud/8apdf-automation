# Setup required before using production

**This source package is not deployed.** The GitHub connector can read/write files in existing repositories but cannot create a new repository. Direct GitHub network access from the build environment was unavailable. No existing repo or Supabase data was modified.

## 1. Create the new private GitHub repository

Visit https://github.com/new. Owner: `nullreaperexe-cloud`; repository: `8apdf-automation`; select **Private**; do not initialize with a README if pushing the included local history. Do not make the repository public: it processes authenticated school material and Actions cache may contain source identifiers. Install/authorize the GitHub connection for this repo if using ChatGPT to help later.

Extract the ZIP, enter its directory, and run:

```bash
git init -b main
git add .
git commit -m "Initial 8aPDF automation rebuild"
git remote add origin https://github.com/nullreaperexe-cloud/8apdf-automation.git
git push -u origin main
```

Alternatively clone the supplied Git bundle (`git clone 8apdf-automation.bundle 8apdf-automation`), then set the GitHub origin and push. Never paste credentials into terminal commands, source or chats.

## 2. Actions repository secrets

Settings → Secrets and variables → Actions → New repository secret:

| Name | Value |
|---|---|
| EDUSECURE_USERNAME | Authorized ParentApp login |
| EDUSECURE_PASSWORD | Authorized ParentApp password |
| EDUSECURE_PRIVATE_STUDENT_NAMES | Comma-separated protected names/variants; mandatory before publishing |
| SUPABASE_URL | `https://xudhjwojgxblbsebkzso.supabase.co` (legacy verified project origin) |
| GROQ_API_KEY | Optional; enables announcement titles only |
| GDRIVE_BACKUP_OAUTH_JSON | Optional OAuth credentials JSON (private) |
| GDRIVE_BACKUP_CLIENT_ID | Optional; alternative to JSON |
| GDRIVE_BACKUP_CLIENT_SECRET | Optional; alternative to JSON |
| GDRIVE_BACKUP_REFRESH_TOKEN | Optional; alternative to JSON |
| GDRIVE_BACKUP_FOLDER_ID | Optional target folder ID |

Variables (not secrets): `SUPABASE_OIDC_AUDIENCE` = `8apdf-supabase-sync` unless server configuration differs; `EDUSECURE_ALLOWED_HOSTS` = explicit approved attachment hosts only; `SYNC_ENABLE_PUBLISH` = leave unset until validation. Set to `1` only after approval. No public Supabase key or service role key is needed in Actions.

## 3. Backend prerequisites (administrator only)

The current Edge gateway verifies GitHub OIDC repository, branch, event and audience claims. The new repo must be explicitly authorized server-side (`nullreaperexe-cloud/8apdf-automation`, `refs/heads/main`). Do not weaken the checks or disable JWT verification merely to bypass an error. Ensure gateway inventory is complete (pagination if needed), the existing insert/publish actions return explicit booleans plus an identity or readable record, and server-side unique constraints cover material ID/canonical PDF URL and announcement source ID. For cross-URL SHA256 duplicate guarantees across cache loss, a server-managed content digest index is also needed. No schema changes or Edge deployments are included or performed. The `publishAnnouncement` legacy contract may derive source_message_id from id; verify whether it accepts the new field and handles existing legacy IDs. AI metadata update requires a separately authorized idempotent update action; this project does not invent one.

## 4. Live validation (read only)

Keep `SYNC_ENABLE_PUBLISH` unset. Run Actions → 8aPDF automation → Run workflow → `audit`. Verify section availability, every bottom confirmation, all source attachment counts, no false card detections, missing identities and private-message filtering against the authorized portal manually. Do not publish private pupil data, school records or copyrighted content without permission. Check site access controls and whether EduSecure PDF URLs can actually be accessed by intended library users. Do not bypass login or expose signed URLs. Calibrate selectors and attachment allowlist from the audit first. No screenshot or page source is automatically uploaded to GitHub; local diagnostics are explicit opt-in only.

Run `full` with publication disabled for additional dry validation. Only after comparing results and verifying backend constraints, turn on `SYNC_ENABLE_PUBLISH=1`. Disable the old worker yourself before enabling the new one: concurrency groups do not cross repositories. Start one manually dispatched `full` run if needed, then normal scheduled sync. Do not run legacy and new publisher concurrently.
