"""Expose numeric progress only. No record identities, source text, URLs or errors."""
import json
from pathlib import Path
from reports import COUNTS
def safe_report(row):
    data={k:max(0,row.get(k,0)) if type(row.get(k,0)) is int else 0 for k in COUNTS}
    data['dashboard_bottom_confirmed']=row.get('dashboard_bottom_confirmed') is True
    data['reconciliation_complete']=row.get('reconciliation_complete') is True
    data['failure_count']=len(row.get('failures',[])) if isinstance(row.get('failures'),list) else 0
    return data
def main():
    p=Path('.runtime/sync_report.json')
    row=safe_report(json.loads(p.read_text()) if p.exists() else {})
    Path('public-sync-report.json').write_text(json.dumps(row,indent=2))
    print('## 8aPDF | Sync summary')
    print('| Metric | Count |')
    print('|---|---:|')
    for k,v in row.items():print(f"| {k.replace('_',' ').title()} | {v} |")
if __name__=='__main__':main()
