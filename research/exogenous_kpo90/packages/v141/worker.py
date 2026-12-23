"""One independent managed GPU case. Parent owns global GPU/development leases."""
from __future__ import annotations
import json
import os
import shutil
import sys
import time
from pathlib import Path


def main():
    spec = json.loads(Path(sys.argv[1]).read_text())
    case_dir = Path(spec['directory'])
    os.sched_setaffinity(0,set(spec['affinity']))
    from loto.optimization.nf_managed_runs import RunRequest, RunStore, work_once
    from loto.optimization.nf_gpu_guard import parallel_owner
    if not parallel_owner(): raise RuntimeError('PARALLEL_OWNER_REQUIRED')
    req=RunRequest.model_validate(spec['request'])
    store=RunStore(case_dir/'registry')
    shutil.copyfile(spec['input'],store.inbox/req.input_name)
    rid=store.submit(req)
    (case_dir/'run-id.txt').write_text(rid+'\n')
    print('CASE_RUN_ID=',rid,flush=True)
    started=time.monotonic()
    result=work_once(store,lock_path=store.root/'case.lock')
    if result is None or result['run_id']!=rid: raise RuntimeError('CASE_QUEUE_MISMATCH')
    status={'run_id':rid,'status':result['status'],'request':req.model_dump(),
            'elapsed_seconds':time.monotonic()-started,'registry':str(store.root),
            'case':spec['case']}
    with (case_dir/'status.json').open('x') as f: json.dump(status,f,indent=2,allow_nan=False)
    print('CASE_RESULT=',json.dumps(status),flush=True)
    return 0 if status['status']=='SUCCEEDED' else 1

if __name__=='__main__':sys.exit(main())
