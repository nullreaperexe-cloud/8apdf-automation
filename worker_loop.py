import os,time,subprocess,sys,signal,json
from pathlib import Path
from config import ROOT,MODE
from reports import Report,COUNTS,now
from state_store import atomic_write
STOP=False

def stop(*args):
    global STOP;STOP=True

def main():
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    duration=int(os.getenv('WORKER_DURATION_MINUTES','300'))*60
    interval=int(os.getenv('WORKER_INTERVAL_SECONDS','300')); timeout=int(os.getenv('WORKER_CYCLE_TIMEOUT_SECONDS','1080'))
    deadline=time.monotonic()+duration; total=Report(MODE).data; total['cycle_reports']=[];successful=0
    while not STOP and time.monotonic()<deadline:
        started=time.monotonic(); env=os.environ.copy();p=ROOT/'sync_report.json'
        print(f'=== WORKER CYCLE {total["cycles"]+1} | {now()} ===',flush=True)
        # Preserve aggregate separately from per-cycle report.
        if p.exists():p.unlink()
        if MODE=='normal' and total['cycles']%24==0:env['SYNC_MODE']='full'
        try:
            child=subprocess.Popen([sys.executable,'runner.py'],env=env,start_new_session=True)
            try:rc=child.wait(timeout=max(1,min(timeout,deadline-time.monotonic())))
            except subprocess.TimeoutExpired:
                os.killpg(child.pid,signal.SIGTERM)
                try:child.wait(timeout=10)
                except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
                rc=124
            successful+=rc==0
        except Exception:rc=1
        row=json.loads(p.read_text()) if p.exists() else {}
        total['cycles']+=1
        for k in COUNTS:
            if k not in ('cycles','remaining_retry_items'):total[k]+=row.get(k,0)
        for k in ('dashboard_bottom_confirmed','reconciliation_complete','remaining_retry_items'):total[k]=row.get(k,total[k])
        for k in ('failures','warnings','missing_items'):total[k].extend(row.get(k,[]))
        if rc:total['warnings'].append('cycle_exit_'+str(rc))
        total['cycle_reports'].append({'cycle':total['cycles'],'exit':rc,'mode':env.get('SYNC_MODE',MODE),'finished_at':now()})
        total['finished_at']=now();atomic_write(ROOT/'worker_report.json',total)
        print(f'Cycle exit={rc}; discovered={row.get("source_messages_discovered",0)} opened={row.get("source_messages_opened",0)} failures={len(row.get("failures",[]))}',flush=True)
        if MODE!='normal':break
        until=min(deadline,started+interval)
        while not STOP and time.monotonic()<until:time.sleep(min(2,max(0,until-time.monotonic())))
    atomic_write(ROOT/'sync_report.json',total)
    return 0 if successful else 1
if __name__=='__main__':raise SystemExit(main())
