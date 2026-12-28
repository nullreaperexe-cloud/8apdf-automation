"""Only known operational messages may reach public Actions logs.

Reject arbitrary subprocess output (including exception messages, URLs, tokens,
student names, attachment names, HTML, ANSI escapes and workflow commands).
"""
import re
from reports import COUNTS
CODES=frozenset("""RuntimeError ValueError TypeError KeyError IndexError OSError Timeout TimeoutError TimeoutException ConnectionError ReadTimeout ConnectTimeout HTTPError RequestException WebDriverException NoSuchElementException StaleElementReferenceException InvalidPDF UnsafeURL ScanIncomplete OpenFailed Pending BackupError JSONDecodeError
attachment_url_unresolved_or_unapproved html_or_non_pdf_response promised_attachment_missing drive_confirmed_record_unavailable detail_unverified detail_not_verified detail_open_failed detail_navigation_unverified
attachment_host_not_approved unexpected_http_status attachment_size_limit redirect_limit pdf_signature_missing pdf_text_unavailable_manual_review
drive_oauth_credentials_incomplete drive_folder_id_invalid drive_oauth_token_missing drive_record_metadata_missing drive_private_or_unpublished_record drive_folder_not_writable drive_folder_not_confirmed drive_name_content_conflict drive_file_not_confirmed drive_pdf_session_required drive_pdf_host_not_approved drive_pdf_requires_privacy_review drive_source_record_missing drive_supabase_pdf_download_blocked drive_pdf_size_unknown_or_too_large drive_pdf_size_changed drive_pdf_attempt_limit drive_pdf_cycle_budget drive_pdf_month_budget drive_pdf_budget_unverified drive_pdf_checksum_changed drive_dry_run_folder_missing drive_dry_run_write_blocked drive_dry_run_planned drive_dry_run_metadata_only drive_oauth_invalid_grant drive_oauth_invalid_client drive_oauth_unauthorized_client drive_oauth_invalid_request drive_oauth_access_denied drive_oauth_temporarily_unavailable drive_oauth_unsupported_grant_type drive_oauth_invalid_scope
Section_missing Section_restoration_failed""".split())
def safe_code(value):
    if value in CODES or re.fullmatch(r'(?:http|drive_http|drive_oauth_http)_[1-5]\d{2}',value):return value
    return 'operation_failed'
EXACT=frozenset((
    '[02] Connecting to EduSecure...','Login confirmed',
    '[03] Checking website records against Google Drive (no AI)',
    '[04] Recovering Dashboard message retries',
    '[05] Scanning Dashboard only (archive sections disabled)',
    '--- DASHBOARD ---','OPEN confirmed; scanning attachment elements',
    'Resolving attachment link','Preparing announcement metadata',
    'Returning to section and restoring scroll position',
    '[PRIVATE] protected notice | not published','Browser tab cleanup deferred',
    'OPEN fallback: exact source detail URL','========== CYCLE SUMMARY ==========',
    'Chrome closed','RETRY deferred: pending message','Recovering persisted discovery',
    'SECTION unavailable: Dashboard',
))
PATTERNS=tuple(re.compile(p) for p in (
    r'========== 8aPDF SYNC \| (?:NORMAL|FULL|RETRY|AUDIT|DRIVE-DRY-RUN|DRIVE-BACKUP) \| (?:PUBLISH ON|READ ONLY) ==========',
    r'\[01\] Library connected \| PDFs \d{1,9} \| Announcements \d{1,9}',
    r'\[\d{1,9}\] Dashboard \| (?:\d{4}-\d{2}-\d{2}|unknown) \| opening message',
    r'Scan\s+\d{1,3}% \| \d{1,9} new cards \| \d{1,9} found',
    r'BOTTOM CONFIRMED \[Dashboard\] unique=\d{1,9}',
    r'ATTACHMENTS detected: \d{1,9}',
    r'Validating attachment \d{1,9}/\d{1,9}',
    r'PDF metadata: (?:complete|pending)',
    r'\[AUDIT\] (?:PDF|ANNOUNCEMENT) \| (?:missing \| no write|missing -> uploading now)',
    r'\[OK\] (?:PDF|ANNOUNCEMENT) \| (?:uploaded|already on website) \| Supabase confirmed',
    r'\[OK\] DRIVE \| (?:PDF|ANNOUNCEMENT) backed up',
    r'\[SKIP\] DRIVE \| (?:PDF|ANNOUNCEMENT) already present',
    r'Google Drive OAuth verified \| (?:packed|separate|client_json_and_token)',
    r'\[DRIVE\] PDF bytes downloaded: \d{1,12} \| downloads \d{1,9} \| planned \d{1,9} \| planned bytes \d{1,12} \| guard stops \d{1,9} \| unknown version \d{1,9}',
    r'\[DRIVE\] Website inventory checked: \d{1,9}/\d{1,9} \| present \d{1,9} \| restored \d{1,9} \| pending \d{1,9}',
    r'Missing records \(audit\): \d{1,9}; Dashboard bottom confirmed: (?:True|False)',
    r'Cycle: (?:normal|full|retry|audit|drive-dry-run|drive-backup) discovered \d{1,9} failures \d{1,9}',
))
RETRY=re.compile(r'(\[RETRY\] (?:DRIVE|attachment link|PDF \d{1,9}/\d{1,9}|announcement|message|AI metadata) \| )(.+?)( \| retained for recovery)?')
def safe_line(raw):
    if not isinstance(raw,str) or len(raw)>512:return None
    line=raw.rstrip('\r\n')
    clean=line.strip()
    if not clean or not clean.isascii() or any(ord(c)<32 for c in clean):return None
    if clean in EXACT or any(p.fullmatch(clean) for p in PATTERNS):
        return line
    m=RETRY.fullmatch(clean)
    if m:return '    '+m[1]+safe_code(m[2])+(m[3] or '')
    m=re.fullmatch(r'\[DRIVE\] Inventory unavailable \| (.+)',clean)
    if m:return '[DRIVE] Inventory unavailable | '+safe_code(m[1])
    m=re.fullmatch(r'SECTION incomplete \[Dashboard\]: (.+)',clean)
    if m:return 'SECTION incomplete [Dashboard]: '+safe_code(m[1])
    m=re.fullmatch(r'([a-z_]+): (\d{1,9})',clean)
    if m and m[1] in COUNTS:return clean
    return None

def forward(stream,emit):
    # Bound untrusted lines, discard an entire overlong line (not its tail).
    while True:
        data=stream.readline(514)
        if not data:break
        if len(data)>512:
            while data and not data.endswith(b'\n'):data=stream.readline(514)
            continue
        line=safe_line(data.decode('utf-8',errors='replace'))
        if line is not None:emit(line)
