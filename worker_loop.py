import os,time,subprocess,sys,signal,json,threading
from pathlib import Path
from config import ROOT,MODE
from reports import Report,COUNTS,now
from state_store import atomic_write
STOP=False
PUBLIC_SAFE=os.getenv('PUBLIC_SAFE_LOGS')=='1'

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
            child=subprocess.Popen([sys.executable,'runner.py'],env=env,start_new_session=True,stdout=subprocess.PIPE if PUBLIC_SAFE else None,stderr=subprocess.DEVNULL if PUBLIC_SAFE else None)
            reader=None;last_event=[time.monotonic()]
            if PUBLIC_SAFE:
                from safe_logs import forward
                def emit(line):
                    last_event[0]=time.monotonic()
                    print(line,flush=True)
                reader=threading.Thread(target=forward,args=(child.stdout,emit),daemon=True)
                reader.start()
            try:
                limit=time.monotonic()+max(1,min(timeout,deadline-time.monotonic()))
                if PUBLIC_SAFE:
                    from public_report import safe_report
                    while child.poll() is None:
                        remaining=limit-time.monotonic()
                        if remaining<=0:raise subprocess.TimeoutExpired('runner',timeout)
                        try:child.wait(timeout=min(60,remaining))
                        except subprocess.TimeoutExpired:
                            if time.monotonic()-last_event[0]<60:continue
                            try:current=safe_report(json.loads(p.read_text()))
                            except (OSError,ValueError):current=safe_report({})
                            print(f"Progress | opened {current['source_messages_opened']} | PDFs {current['pdf_uploaded']} | announcements {current['announcements_created']} | Drive {current['drive_backed_up']} | failures {current['source_messages_failed']}",flush=True)
                    rc=child.returncode
                else:rc=child.wait(timeout=max(1,limit-time.monotonic()))
            except subprocess.TimeoutExpired:
                os.killpg(child.pid,signal.SIGTERM)
                try:child.wait(timeout=10)
                except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
                rc=124
            if reader is not None:reader.join(timeout=3)
            successful+=rc==0
        except Exception:rc=1
        try:row=json.loads(p.read_text()) if p.exists() else {}
        except (OSError,ValueError):row={}
        total['cycles']+=1
        for k in COUNTS:
            if k not in ('cycles','remaining_retry_items'):total[k]+=row.get(k,0)
        for k in ('dashboard_bottom_confirmed','reconciliation_complete','remaining_retry_items'):total[k]=row.get(k,total[k])
        for k in ('failures','warnings','missing_items'):total[k].extend(row.get(k,[]))
        if rc:total['warnings'].append('cycle_exit_'+str(rc))
        total['cycle_reports'].append({'cycle':total['cycles'],'exit':rc,'mode':env.get('SYNC_MODE',MODE),'finished_at':now()})
        total['finished_at']=now();atomic_write(ROOT/'worker_report.json',total)
        if PUBLIC_SAFE:
            from public_report import safe_report
            counts=safe_report(row)
            print(f"Cycle exit={rc}; discovered={counts['source_messages_discovered']} opened={counts['source_messages_opened']} failures={counts['failure_count']}",flush=True)
        else:print(f'Cycle exit={rc}; discovered={row.get("source_messages_discovered",0)} opened={row.get("source_messages_opened",0)} failures={len(row.get("failures",[]))}',flush=True)
        if MODE!='normal':break
        until=min(deadline,started+interval)
        while not STOP and time.monotonic()<until:time.sleep(min(2,max(0,until-time.monotonic())))
    atomic_write(ROOT/'sync_report.json',total)
    return 0 if successful else 1
if __name__=='__main__':raise SystemExit(main())
