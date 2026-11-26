"""Bounded parallel *case* execution under one systemd GPU lease.
Each case has its own SQLite registry, process and Ray cluster (if applicable).
No parallel HPO threads, CPU fallback, DB writes or holdout-driven selection.
"""
from __future__ import annotations
import argparse
import collections
import contextlib
import csv
import fcntl
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from policy import RESERVE_MIB, fit_count, model_key, next_estimate, select_batch

PKG=Path(__file__).resolve().parent
BASE=Path('/mnt/e/env/tools')
OLD=BASE/'nf-v132-v14-campaign'


def log(*args): print(*args,flush=True)


def load(p): return json.loads(p.read_text())


def atomic(p,data):
    temp=p.with_name(p.name+'.tmp')
    with temp.open('w') as f:
        json.dump(data,f,indent=2,allow_nan=False); f.write('\n');f.flush();os.fsync(f.fileno())
    temp.replace(p)


def key(c): return '-'.join(c[k] for k in ('stage','game','model','backend'))


def gpu_sample():
    line=subprocess.check_output(['nvidia-smi','--query-gpu=memory.free,memory.used,utilization.gpu,temperature.gpu,power.draw',
        '--format=csv,noheader,nounits'],text=True,timeout=10).strip().splitlines()
    if len(line)!=1: raise RuntimeError('EXACTLY_ONE_GPU_REQUIRED')
    free,used,util,temp,power=[float(x.strip()) for x in line[0].split(',')]
    procs={}
    for l in subprocess.check_output(['nvidia-smi','--query-compute-apps=pid,used_gpu_memory',
        '--format=csv,noheader,nounits'],text=True,timeout=10).splitlines():
        if l.strip():
            pid,mem=l.split(',');procs[int(pid.strip())]=int(mem.strip())
    return {'time':time.time(),'free_mib':int(free),'used_mib':int(used),'util':util,
            'temp_c':temp,'power_w':power,'pids':procs}


def parent_pid(pid):
    try:
        s=Path(f'/proc/{pid}/stat').read_text()
        return int(s[s.rfind(')')+2:].split()[1])
    except (FileNotFoundError,ProcessLookupError,IndexError,ValueError): return None


def owner(pid, owners):
    seen=set()
    while pid and pid not in seen:
        if pid in owners: return owners[pid]
        seen.add(pid);pid=parent_pid(pid)
    return None


def ram_available_mib():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'): return int(line.split()[1])//1024
    raise RuntimeError('MEMAVAILABLE_UNKNOWN')


def tail(p,limit=65536):
    if not p.is_file(): return ''
    with p.open('rb') as f:
        f.seek(max(0,p.stat().st_size-limit));return f.read().decode(errors='replace')


def request_for(case,timeout):
    from common import request_for as legacy_request
    from loto.optimization.nf_managed_runs import RunRequest
    d=legacy_request(case,timeout).model_dump()
    # Two dedicated CPU cores per independent case; numerical libraries remain 1 thread.
    d['cpus']=2
    return RunRequest.model_validate(d)


def src_for(root,c):
    return root/'snapshot'/f"{c['game']}{'.development' if c['stage']=='pilot' else ''}.csv"


def verified_status(path,request,source):
    from common import verify_reuse,sha
    from loto.optimization.nf_managed_runs import RunStore
    d=load(path)
    if d['status']!='SUCCEEDED' or d['request']!=request.model_dump():
        raise RuntimeError('REUSE_REQUEST_OR_STATUS_MISMATCH')
    store=RunStore(Path(d['registry']))
    row=store.get(d['run_id'])
    if row['status']!='SUCCEEDED' or row['request']!=request.model_dump() or row['input_sha256']!=sha(source):
        raise RuntimeError('REUSE_REGISTRY_MISMATCH')
    verify_reuse(store,row)
    return d


def previous(root,c,req):
    for p in sorted((root/'cases'/key(c)).glob('*/status.json'),reverse=True):
        d=load(p)
        if d['status']=='SUCCEEDED':
            row=verified_status(p,req,src_for(root,c))
            evidence=p.parent/'batch-evidence.json'
            if evidence.is_file():
                ev=load(evidence)
                if any(ev.get(k)!=row.get(k) for k in ('run_id','status','request','registry')):
                    raise RuntimeError('BATCH_EVIDENCE_MISMATCH')
                row.update({k:ev[k] for k in ('sampled_peak_mib','gpu_seen','sampled_overlap','certified_overlap') if k in ev})
            return row
    return None


def cancel(item):
    from loto.optimization.nf_managed_runs import RunStore
    d=item['directory']; rid=d/'run-id.txt'
    if not rid.is_file(): return False
    store=RunStore(d/'registry');r=rid.read_text().strip()
    try:
        if store.get(r)['status']=='RUNNING':
            store.cancel(r);return True
    except (ValueError,KeyError): pass
    return False


def wait_idle():
    from loto.optimization.nf_gpu_runtime import gpu_idle
    for i in range(11):
        try: gpu_idle();return
        except RuntimeError:
            if i==10: raise RuntimeError('GPU_NOT_QUIESCENT_AFTER_BATCH')
            time.sleep(2)


def launch_case(root,attempt,c,req,affinity):
    d=root/'cases'/key(c)/(attempt.name+'-'+str(time.time_ns()))
    d.mkdir(parents=True,exist_ok=False)
    spec={'case':c,'directory':str(d),'input':str(src_for(root,c)),
          'request':req.model_dump(),'affinity':affinity}
    atomic(d/'spec.json',spec)
    env=os.environ.copy();env['LOTO_NF_PARALLEL_OWNER']=str(os.getpid())
    env['PYTHONPATH']=str(root/'work/src')
    # Direct child of this controller; no shell, no password arguments.
    with (d/'worker.log').open('xb') as f:
        p=subprocess.Popen([sys.executable,'-u',str(PKG/'worker.py'),str(d/'spec.json')],
            cwd=root/'work',env=env,stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
    log('CASE_START=',key(c),'PID=',p.pid,'CPUS=',affinity,'DIR=',d)
    return {'case':c,'request':req,'directory':d,'process':p,'peak':0,'gpu_seen':False}


def batch_run(root,attempt,batch,requests,cpu_list,deadline):
    from loto.optimization.nf_gpu_guard import watchdog
    active=[];overlap=0;pressure=False;low=0;cancelled=set();started=time.monotonic()
    try:
        for i,c in enumerate(batch):
            active.append(launch_case(root,attempt,c,requests[key(c)],cpu_list[2*i:2*i+2]))
        with (attempt/'gpu-samples.jsonl').open('a') as samples:
            while any(a['process'].poll() is None for a in active):
                watchdog()
                s=gpu_sample(); mapping={a['process'].pid:key(a['case']) for a in active}
                used=collections.Counter()
                for pid,mem in s['pids'].items():
                    k=owner(pid,mapping)
                    if k: used[k]+=mem
                for a in active:
                    n=used[key(a['case'])]
                    a['peak']=max(a['peak'],n);a['gpu_seen']|=n>0
                count=sum(n>0 for n in used.values());overlap=max(overlap,count)
                s.update(case_mib=dict(used),overlap=count,ram_available_mib=ram_available_mib())
                samples.write(json.dumps(s)+'\n');samples.flush()
                low=low+1 if s['free_mib']<1536 or s['ram_available_mib']<8192 else 0
                if low>=2 or time.monotonic()>=deadline: pressure=True
                if pressure:
                    for a in active:
                        k=key(a['case'])
                        if a['process'].poll() is None and k not in cancelled and cancel(a):
                            cancelled.add(k);log('CANCEL_RESOURCE_OR_DEADLINE=',k)
                if time.monotonic()>started+max(a['request'].timeout_seconds for a in active)+180:
                    raise RuntimeError('BATCH_HARD_TIMEOUT')
                time.sleep(2)
    except BaseException:
        for a in active:
            with contextlib.suppress(Exception): cancel(a)
        end=time.monotonic()+30
        for a in active:
            p=a['process']
            try:p.wait(timeout=max(0.1,end-time.monotonic()))
            except subprocess.TimeoutExpired:p.terminate()
        # Any detached children remain in the systemd service cgroup (KillMode=control-group).
        raise
    wait_idle()
    results=[]
    for a in active:
        d=a['directory'];p=a['process'];c=a['case'];status_path=d/'status.json'
        if status_path.is_file():
            state=load(status_path)
            if p.returncode==0 and state['status']=='SUCCEEDED':
                state=verified_status(status_path,a['request'],src_for(root,c))
            elif state['status']=='SUCCEEDED':
                raise RuntimeError('WORKER_EXIT_STATUS_MISMATCH')
        else:
            state={'case':c,'status':'FAILED','returncode':p.returncode,'registry':str(d/'registry')}
        r=state.get('run_id');text=tail(d/'worker.log')
        if r:
            for name in ('stderr.log','stdout.log'):
                text+=tail(d/'registry/runs'/r/name)
        oom=any(x in text.lower() for x in ('out of memory','outofmemoryerror','cuda_error_out_of_memory','cuda out of memory'))
        state.update(case=c,directory=str(d),sampled_peak_mib=a['peak'],gpu_seen=a['gpu_seen'],
            sampled_overlap=overlap,oom=oom,resource_pressure=pressure,worker_returncode=p.returncode)
        results.append(state);log('CASE_RESULT=',key(c),state['status'],'PEAK_MIB=',a['peak'],'OVERLAP=',overlap)
    certified=overlap if (not pressure and all(r['status']=='SUCCEEDED' and r['gpu_seen'] and not r['oom'] for r in results)) else 0
    for r in results:
        r['certified_overlap']=certified
        atomic(Path(r['directory'])/'batch-evidence.json',r)
    with (attempt/'batches.jsonl').open('a') as f:
        f.write(json.dumps({'cases':[key(c) for c in batch],'wall_seconds':time.monotonic()-started,
            'sampled_overlap':overlap,'certified_overlap':certified,'resource_pressure':pressure,
            'statuses':[r['status'] for r in results]})+'\n')
    return results,certified,pressure


def write_reports(root,attempt,states,plan,profile):
    from loto.optimization.nf_managed_runs import RunStore
    counts={}
    for stage in ('pilot','formal'):
        rs=[r for r in states.values() if r['case']['stage']==stage]
        counts[stage]={'expected':len(plan[stage]),'counts':dict(collections.Counter(r['status'] for r in rs))}
    atomic(attempt/'progress.json',{'profile':profile,'stages':counts,'cases':list(states.values())})
    rows=[]
    for r in states.values():
        if r['status']!='SUCCEEDED':continue
        result=RunStore(Path(r['registry'])).get(r['run_id'])['result']['summary']
        for phase,aggregate in result.get('all_seed_summary',{}).items():
            for name,values in [(r['case']['model'],aggregate),*aggregate['baselines'].items()]:
                for metric in ('hit_at_1','mae','mse','rmse','all_positions_hit_at_1'):
                    v=values[metric];rows.append({**r['case'],'run_id':r['run_id'],'phase':phase,'candidate':name,
                        'metric':metric,'mean':v['mean'],'variance':v['population_variance'],'worst':v['worst_value'],'seeds':v['count']})
            for i,v in enumerate(aggregate.get('position_hit_at_1',[]),1):
                rows.append({**r['case'],'run_id':r['run_id'],'phase':phase,'candidate':r['case']['model'],
                    'metric':f'position_{i}_hit_at_1','mean':v['mean'],'variance':v['population_variance'],
                    'worst':v['worst_value'],'seeds':v['count']})
    if rows:
        dest=attempt/'metrics.csv';tmp=dest.with_suffix('.tmp')
        with tmp.open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        tmp.replace(dest)
    validation=[r for r in rows if r['stage']=='formal' and r['phase']=='validation' and r['candidate']==r['model'] and r['metric']=='hit_at_1']
    validation.sort(key=lambda r:(r['game'],-r['mean'],r['model'],r['backend']))
    atomic(attempt/'validation-ranking.json',{'scope':'formal validation only; no holdout selection',
        'expected':len(plan['formal']),'completed':len(validation),
        'status':'COMPLETE' if len(validation)==len(plan['formal']) else 'PARTIAL_NOT_FINAL',
        'rows':validation})
    return counts


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--attempt',type=Path,required=True)
    p.add_argument('--max-parallel',type=int,default=8);p.add_argument('--hours',type=int,default=12)
    p.add_argument('--case-timeout',type=int,default=14400);p.add_argument('--profile',choices=('pilot','formal'),default='formal')
    a=p.parse_args();root=a.root.resolve();attempt=a.attempt.resolve()
    if not 2<=a.max_parallel<=8 or not 1<=a.hours<=72 or not 600<=a.case_timeout<=86400:raise ValueError('invalid budget')
    if not attempt.is_relative_to(root/'attempts'):raise ValueError('unsafe attempt')
    from loto.optimization.nf_gpu_guard import check_router,check_foreign_gpu,GPU_LOCK
    from loto.optimization.nf_gpu_runtime import gpu_idle
    from loto.optimization.nf_managed_runs import DEFAULT_LOCK,code_identity
    from loto.optimization.nf_dynamic_hpo import UNIVARIATE
    from common import plan_cases
    from prepare import inventory
    cpus=sorted(os.sched_getaffinity(0));max_parallel=min(a.max_parallel,len(cpus)//2)
    if max_parallel<2:raise RuntimeError('FOUR_CPU_CORES_REQUIRED')
    cpus=cpus[:2*max_parallel]
    deadline=time.monotonic()+3600*a.hours
    states={};rc=1;measured={};cap=2;verified_overlap=0;pressure_seen=False
    plan=plan_cases(UNIVARIATE)
    plan['formal'].sort(key=lambda c:(c['model'],c['backend'],c['game']))
    requests={};blocker=None
    with contextlib.ExitStack() as stack:
        for path in (root/'campaign.lock',OLD/'campaign.lock',DEFAULT_LOCK,GPU_LOCK):
            h=stack.enter_context(path.open('a'));fcntl.flock(h.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            if os.environ.get('LOTO_NF_GPU_ENABLE')!='1' or '.service' not in Path('/proc/self/cgroup').read_text():raise RuntimeError('SYSTEMD_GPU_AUTH_REQUIRED')
            check_router();check_foreign_gpu();gpu_idle()
            if inventory(root/'work/src')!=load(root/'source-manifest.json')['parallel_python_files']:raise RuntimeError('SOURCE_HASH_CHANGED')
            subprocess.run(['sha256sum','-c','--quiet','SHA256SUMS'],cwd=root/'snapshot',check=True)
            old_identity=load(root/'source-manifest.json')['original_v14_identity']
            identity=code_identity()
            if identity['versions']!=old_identity['versions'] or identity['python']!=old_identity['python']:raise RuntimeError('V14_RUNTIME_IDENTITY_CHANGED')
            freeze={'identity':identity,'snapshot_sha256':__import__('hashlib').sha256((root/'snapshot/SHA256SUMS').read_bytes()).hexdigest(),
                'plan':plan,'package_sha256':__import__('hashlib').sha256((PKG/'SHA256SUMS').read_bytes()).hexdigest(),'case_timeout':a.case_timeout,'cpus_per_case':2,'hpo_parallelism':1,'precision':'32-true'}
            fp=root/'plan.json'
            if fp.exists() and load(fp)!=freeze:raise RuntimeError('PARALLEL_PLAN_CHANGED')
            if not fp.exists():atomic(fp,freeze)
            atomic(attempt/'execution-policy.json',{'requested_max':a.max_parallel,'effective_max':max_parallel,'initial':2,
                'cpu_ids':cpus,'reserve_mib':RESERVE_MIB,'model_parallelism':'case only','hours':a.hours})
            log('PARALLEL_START=2 MAX=',max_parallel,'FORMAL_FITS=',2*len(UNIVARIATE)*sum(fit_count(n) for n in (3,4,5,6,7)))
            for stage in ('pilot','formal'):
                if stage=='formal' and a.profile!='formal':break
                pending=[]
                for c in plan[stage]:
                    k=key(c)
                    try: req=request_for(c,a.case_timeout)
                    except Exception as exc:
                        states[k]={'case':c,'status':'BLOCKED_PLAN','error':type(exc).__name__};continue
                    requests[k]=req
                    prior=previous(root,c,req)
                    if prior:
                        states[k]=prior;log('CASE_REUSED=',k,prior['run_id'])
                        verified_overlap=max(verified_overlap,prior.get('certified_overlap',0))
                        bp=Path(prior['registry']).parent/'batch-evidence.json'
                        if bp.exists():
                            ev=load(bp);peak=ev.get('sampled_peak_mib',0)
                            if peak:measured[model_key(c)]=max(measured.get(model_key(c),0),next_estimate(peak))
                        continue
                    if len(list((root/'cases'/k).glob('*/spec.json')))>=3:
                        states[k]={'case':c,'status':'BLOCKED_RETRY_LIMIT'};continue
                    pending.append(c)
                while pending:
                    eligible=[]
                    for c in pending:
                        if deadline-time.monotonic()<requests[key(c)].timeout_seconds+60:
                            states[key(c)]={'case':c,'status':'BLOCKED_BUDGET'}
                        else:eligible.append(c)
                    pending=eligible
                    if not pending:break
                    if ram_available_mib()<12288:raise RuntimeError('INSUFFICIENT_RAM_AVAILABLE')
                    free=gpu_sample()['free_mib']
                    batch=select_batch(pending,measured,cap,free)
                    if not batch:raise RuntimeError('INSUFFICIENT_GPU_MEMORY_FOR_BATCH')
                    log('BATCH_START=',[key(c) for c in batch],'CAP=',cap,'FREE_MIB=',free)
                    results,overlap,pressure=batch_run(root,attempt,batch,requests,cpus,deadline)
                    verified_overlap=max(verified_overlap,overlap)
                    problem=pressure or any(r['oom'] for r in results)
                    for r in results:
                        c=r['case'];k=key(c);pending.remove(c);states[k]=r
                        if r['status']=='SUCCEEDED' and r['sampled_peak_mib']:
                            mk=model_key(c);measured[mk]=max(measured.get(mk,0),next_estimate(r['sampled_peak_mib']))
                    if problem:
                        cap=1;pressure_seen=True;log('PARALLEL_CAP_REDUCED_TO_ONE')
                        for r in results:
                            c=r['case'];k=key(c)
                            if r['status']!='SUCCEEDED' and len(list((root/'cases'/k).glob('*/spec.json')))<3 and deadline-time.monotonic()>requests[k].timeout_seconds+60:
                                pending.append(c);log('RESOURCE_RETRY_SERIAL=',k)
                    elif not pressure_seen and len(batch)==cap and overlap>=cap and all(r['status']=='SUCCEEDED' for r in results):
                        cap=min(max_parallel,cap+1)
                    counts=write_reports(root,attempt,states,plan,a.profile);log('PROGRESS=',counts)
                if stage=='pilot' and any(states.get(key(c),{}).get('status')!='SUCCEEDED' for c in plan[stage]):
                    raise RuntimeError('PILOT_INCOMPLETE')
                if stage=='pilot' and verified_overlap<2:
                    # A completed matrix without sampled cross-case overlap is not a parallel certification.
                    raise RuntimeError('PARALLEL_OVERLAP_NOT_OBSERVED')
            expected=plan['pilot']+(plan['formal'] if a.profile=='formal' else [])
            rc=0 if all(states.get(key(c),{}).get('status')=='SUCCEEDED' for c in expected) and verified_overlap>=2 else 1
        except BaseException as exc:
            blocker=type(exc).__name__+': '+str(exc);traceback.print_exc();log('BLOCKER=',blocker)
        finally:
            counts=write_reports(root,attempt,states,plan,a.profile)
            atomic(attempt/'summary.json',{'status':'PARALLEL_PROFILE_COMPLETED' if rc==0 else 'PARTIALLY_VERIFIED',
                'stages':counts,'max_observed_case_overlap':verified_overlap,'resource_pressure_seen':pressure_seen,
                'blocker':blocker,'final_quality':'NOT_RUN','production_db_write':'NOT_RUN','prospective':'NOT_RUN','github_ci':'NOT_RUN','exit_code':rc})
            import hashlib
            with (attempt/'SHA256SUMS').open('x') as f:
                for path in sorted(attempt.iterdir()):
                    if path.is_file() and path.name not in {'SHA256SUMS','run.log','exitcode.txt','launcher.log','launcher-exitcode.txt'}:
                        h=hashlib.sha256()
                        with path.open('rb') as data:
                            for chunk in iter(lambda:data.read(1024*1024),b''):h.update(chunk)
                        f.write(f'{h.hexdigest()}  {path.name}\n')
            subprocess.run(['sha256sum','-c','--quiet','SHA256SUMS'],cwd=attempt,check=True)
            (attempt/'exitcode.txt').write_text(str(rc)+'\n');log('CAMPAIGN_EXIT_CODE=',rc,'OUT=',attempt)
    return rc

if __name__=='__main__':sys.exit(main())
