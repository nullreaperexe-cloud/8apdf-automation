# 8aPDF automation

A fresh Python/Selenium synchronization implementation for authorized EduSecure class-wide resources and the existing 8aPDF Supabase Edge gateway. **Pre-production candidate**: offline tests passed; live selectors, OIDC allowlisting, backend idempotency and real history coverage require audit before activation. See [SETUP_REQUIRED.md](SETUP_REQUIRED.md).

## Architecture

`worker_loop.py` → isolated subprocess `runner.py` → `sync.py` → fresh browser (`browser.py`) → adaptive scanner (`message_scanner.py`) → complete-detail attachment discovery (`attachment_extractor.py`) → validated PDF or deterministic announcement pipeline → `supabase_gateway.py` → confirmed publication → local state/report → optional append-only Drive backup. Discovery, opening and attachment scan state are independent of final publication. Each attempted message is reported or left discoverable/retryable. Existing legacy gateway actions are reused, not Firebase transports or hardcoded credentials.

## Local setup

Use Linux/WSL with Python 3.12 and installed Chrome. `python -m venv .venv`, `source .venv/bin/activate`, `python -m pip install -r requirements.txt`. `python -m unittest discover -v` and `python -m py_compile *.py` are offline, no real portal or database writes. Run the real integration via GitHub Actions OIDC; a plain local shell cannot request an Actions OIDC token. Do not export a service-role key to work around this. For an authorized local diagnostic environment only, `LOCAL_SENSITIVE_DIAGNOSTICS=1` enables screenshots and HTML on failed opens; treat them as sensitive and delete when done.

## Environment

See SETUP_REQUIRED.md for all required/optional GitHub secrets and OIDC setup. Other configuration: `SYNC_MODE` (default audit), `SYNC_ENABLE_PUBLISH` (default off), `SYNC_RUNTIME` (default .runtime), `RECOVERY_DAYS` (7), `MAX_PDF_BYTES` (12 MiB), `EDUSECURE_ALLOWED_HOSTS` (explicit allowlist), `CLOUDFLARE_MODEL`, `WORKER_DURATION_MINUTES` (300), `WORKER_INTERVAL_SECONDS` (300), `WORKER_CYCLE_TIMEOUT_SECONDS` (1080), `GDRIVE_BACKUP_PDFS` (off). Use secrets only for credentials. Never log raw exceptions or tokens; cache only minimal source locators and hashes.

## Supabase contract

`POST /functions/v1/edusecure-sync` with short-lived GitHub OIDC bearer, audience `8apdf-supabase-sync`. Supported actions verified in legacy client: `health`, `listMaterials`, `listAnnouncements`, `insertMaterial`, `publishAnnouncement`. Reads and writes require `ok: true`; writes require `inserted` or `duplicate` plus an identity match (response record or read-back). Ambiguous HTTP timeouts cause an inventory read before another cycle may retry. Deterministic canonical URL IDs retain legacy material compatibility; exact detail identifiers or full-detail evidence yield announcement IDs. Legacy preview IDs are checked with original-message evidence. Same content hash under different URLs is locally tracked, but cross-run SHA guarantees after cache loss require a backend digest index. No data deletion, schema alteration or public-key write authorization occurs. Verify database-side uniqueness and source ID mapping before activation.

## Modes

* `audit`: scan sections/history and compare with inventory; no writes or Cloudflare Workers AI calls; isolated state; report missing identities. Unverified sections or failed opens make the audit incomplete.
* `normal`: scan available sections, open new/unresolved messages plus a seven-day recovery window; process due retries; every 24 cycles attempt full reconciliation. The five-minute interval is best effort, not a promise when a cycle is slow.
* `full`: reopen all available messages regardless of age and publish only missing identities if enabled. Scroll caps, missing sections, unresolved attachments or timeouts are failures, not successful reconciliations.
* `retry`: process due queued items without starting a history scan. Backoff is exponential with jitter. Eight failed attempts put the item in permanently_failed for manual review; nothing is discarded. AI retries obtain metadata from already-published approved messages; validated updates stay pending_backend_update because the legacy gateway has no verified update action.

The workflow has manual dispatch, relevant push validation and independent five-minute scheduled watchdog. Normal worker duration is roughly five hours. GitHub schedule is best effort, and cache durability is not guaranteed after abrupt runner loss. Concurrency prevents overlapping new-repo jobs, not overlapping legacy jobs. A workflow cannot guarantee exactly five-minute coverage.

## Recovery and reports

Runtime files: message_state.json, attachment_state.json, retry_queue.json, sync_cursor.json, sync_report.json, failed_items.json, locks/sync.lock. Atomic temp write, flush, fsync and replace. State corruption fails closed rather than silently resetting. Retry locator deliberately stores source hashes and exact detail URL, not raw unreviewed student text. Failed/ambiguous messages remain pending; permanent entries need a human to correct the underlying cause, then reset status/attempt count/next_attempt in a securely restored queue. Unfinished discovered items are reprocessed. Browser crashes/timeouts do not advance unconfirmed records; next cycle starts a fresh browser. If cache is lost, full reconciliation against Supabase recovers discoverable records, not necessarily historical messages removed from the portal.

Inspect Actions step summary and seven-day JSON report artifact; local `.runtime/sync_report.json` includes counters, failures, warnings, bottom state and missing identities. The worker aggregates per-cycle counts (not globally unique record counts). No raw message text, credentials or screenshots are in report artifacts. The workflow summary truncates long lists; artifact retains complete lists. Optional Drive backup only follows confirmed insertions, appends snapshots and never replaces/deletes an existing backup. Binary backup is opt-in and revalidates approved host, redirects, size and PDF signature. Drive failure does not undo database inserts.

## Manual dispatch

Actions → 8aPDF automation → Run workflow → select mode, or `gh workflow run sync.yml --repo nullreaperexe-cloud/8apdf-automation -f mode=audit`. Read SETUP_REQUIRED.md before toggling publishing. Workflow runs validation on push/schedule until explicitly enabled; a synthetic Cloudflare check uses no school data. Live sync requires a private repository. All discovered messages are rechecked against authoritative inventory regardless of date; transient message retries remain pending with capped backoff.

## Troubleshooting

* Login: confirm authorized credentials in repository secrets, Chrome availability, page layout and login selectors. Do not print credentials, cookies or page HTML. If MFA or CAPTCHA is present, stop and use an approved login integration.
* Missing PDFs: examine section_not_verified, incomplete bottom, open failures and attachment errors; compare exact card and attachment counts to EduSecure in audit. Add only approved hosts; check actual redirect behavior, attachment click selectors and whether the source PDF URL is usable by the library. Scanned/image-only or oversized PDF files require manual review; they are not silently published. Data/blob-only attachments without a verified durable HTTP URL stay pending. No OCR or private file hosting was added.
* Duplicate safety: compare audit against inventory, verify Edge unique constraints and ID mapping; mocked timeout test confirms no blind repeated POST. Content hashes only cover verified fetched bytes and are not authoritative across lost cache. Identical no-ID cards with identical detail and attachments cannot be distinguished without an additional source identifier. Legacy-ID collisions must be reviewed.
* AI: fallback titles preserve school evidence; no new chapter names are invented. No verified backend AI-update action exists; pending suggestions remain in local state until such a contract is implemented.

## Verification status

Offline tests cover IDs, same-date distinction, multiple attachment extraction, URL canonicalization, invalid PDFs, confirmed duplicates/timeouts, Cloudflare Workers AI fallback, privacy filters, atomic state, backoff, scrolling, same-URL detail detection, failed opening, full/audit modes and reporting. Compilation and YAML parsing passed locally on Python 3.13; Python 3.12 and Selenium/Chrome integration are configured for CI but not executed in this environment. Complete legacy cloning and production integration were unavailable; the legacy gateway and selected source files/functions were inspected through GitHub. No production data was touched.

### Live progress
The worker logs login, scroll position, each message identity/date, verified opening, attachment validation, duplicate/missing/publication status, and section failures. It processes each visible batch before advancing. Logs omit raw school text and credentials. Pushes supersede the old run; schedules never cancel a running worker. Audit remains read-only. A long historical audit can exceed a five-minute interval; it is serialized, not overlapped.

### Live audit → immediate publication
With `SYNC_ENABLE_PUBLISH=1`, push and scheduled runs select normal mode. Each eligible record is compared with the Supabase inventory; only missing records are enhanced and immediately submitted through the authenticated gateway, without waiting for the whole history scan. The backend refreshes the duplicate check before writes. Explicit `audit` mode never writes, even with publication enabled. Actual PDF validation, privacy and retry gates remain in force. A scan can take longer than five minutes; overlapping cycles are not launched.

### Task-specific AI editor v3
The model weights are unchanged. `metadata_examples.py` defines 12 synthetic demonstrations, an editorial policy and six separate holdout cases. Relevant examples are selected dynamically per request. Output checks reject date-only titles, phone numbers, navigation, unsupported numbers and several meaning reversals. Alternate models get explicit correction instructions if a response fails. `evaluate_metadata.py` measures actual provider quality without reading school records or writing to production. Clean curated historical cards are protected from unnecessary rewrites. A failed AI call uses a deterministic fallback and remains eligible for later review; the tests do not guarantee factual or grammatical perfection.

### Immediate Google Drive backup and worker handover
With existing Drive OAuth credentials and folder ID, every confirmed new publication (and recovered existing record) is backed up individually. Validated PDF bytes are stored in `PDFs`, with versioned JSON card metadata in `Material metadata`; announcements use `Announcements`. No raw authenticated pages are archived. Existing snapshots are not overwritten. Drive failures are independent and retryable, and a successful Supabase write is never rolled back. Keep the folder and repository private. Five-hour normal runs save progress before requesting a successor via workflow_dispatch; scheduled runs remain a watchdog, and concurrency prevents overlap. The successor has a job-scoped Actions write token; no new personal access token is needed. Public repositories run only offline validation; authenticated sync and Drive/AI secrets are intentionally not used there.

### AI subject classification
New PDF and announcement records use the AI editor's validated subject along with title and description. Canonical labels match existing library categories; clear contradictions are rejected and safe deterministic classification is used if AI is unavailable. General school announcements remain General; administrative PDF circulars use Circular. Historical subject values are curated separately and the metadata repair endpoint does not overwrite them.

### Public repository safety
See [PUBLIC_SETUP.md](PUBLIC_SETUP.md). Public sync is separate, opt-in, protected-environment based, and never exports plaintext state or raw detailed logs. Existing private workflow remains available. Do not switch visibility until historical Git data, logs, caches and artifacts are reviewed and cleaned, and server authorization is explicitly enabled.

### Dashboard-only source scope
All modes, including full and audit, scan only the configured EduSecure Dashboard.aspx feed. Circular, School Diary and homework cards visible in that feed are still processed individually. Standalone archive tabs are disabled. Cached message retries/discoveries from those tabs are parked, not deleted, and cannot open or publish new records. Existing confirmed records may still receive metadata repair or Drive backup; no new archive discovery is performed. Full reconciliation now means the entire available Dashboard feed, not the historical Circular archive. No existing database rows are deleted by this change.

### Drive reconciliation (website-authoritative)
Each publishing cycle checks the existing Supabase inventory against actual paginated Google Drive folder listings. Existing metadata is copied exactly (title, description, subject and allowed fields), never passed to Cloudflare again. Missing PDF binaries or metadata manifests are restored independently; cached confirmation is only trusted when both remote files still exist with the expected identity/checksum. Existing v1 manifests are recognized, and deleted files are recreated without duplicating present files. Reconciliation is time-bounded and resumes from a rotating cursor next cycle. No archive tabs are opened; older records already in Supabase can be backed up without discovering historical school messages. Privacy/unpublished checks and approved download hosts remain enforced. Previous AI repair retries are parked; newly missing website records still use AI once before publication. Audit remains read-only.

### Unified public/private worker
Use the main Library Sync workflow for either visibility. It authenticates with repository-scoped signed GitHub OIDC, like the legacy worker, and exports only numeric reports. Plaintext runtime caches are not used. Optional SYNC_STATE_KEY enables encrypted cross-worker recovery; otherwise Supabase and Drive are the source of truth. See PUBLIC_SETUP.md for historical exposure review and main-branch security. Existing cards retain their exact stored metadata; Drive reconciliation and Dashboard-only scan are unchanged.

Public worker live logs now forward only allowlisted operational lines (dashboard progress, attachment count, duplicate/upload results, Drive backup status and known error codes). Raw subprocess stderr, unrecognized output, record IDs, message text, and URLs are not forwarded. Reports remain count-only; encrypted checkpoints are unchanged.
