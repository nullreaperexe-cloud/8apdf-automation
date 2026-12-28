"""Configuration only; no credentials are embedded."""
import os
from pathlib import Path
from urllib.parse import urlsplit

START_URL = 'https://edusecure.org/ManavMangal88/ParentApp/Dashboard.aspx'
ROOT = Path(os.environ.get('SYNC_RUNTIME', '.runtime'))
MODE = os.getenv('SYNC_MODE', 'audit')
MODES = {'normal', 'full', 'retry', 'audit', 'drive-dry-run','drive-backup'}
MAX_BYTES = int(os.getenv('MAX_PDF_BYTES', str(12*1024*1024)))
RECOVERY_DAYS = int(os.getenv('RECOVERY_DAYS', '7'))
ALLOWED_HOSTS = frozenset(x.strip().lower() for x in os.getenv('EDUSECURE_ALLOWED_HOSTS', 'edusecure.org,www.edusecure.org').split(',') if x.strip())
SUPABASE_HOST = 'xudhjwojgxblbsebkzso.supabase.co'

def allowed_url(url):
    try:
        p = urlsplit(url)
        return p.scheme in ('http','https') and p.hostname in ALLOWED_HOSTS and not p.username and not p.password and p.port in (None,80,443)
    except ValueError:
        return False

def publishing(mode):
    return mode not in ('audit','drive-dry-run','drive-backup') and os.getenv('SYNC_ENABLE_PUBLISH') == '1'
