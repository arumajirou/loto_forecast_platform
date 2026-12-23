from __future__ import annotations
import os
import pytest
from policy import select_batch, next_estimate, model_key, fit_count


def case(model='AutoDLinear',backend='optuna',game='numbers3',stage='pilot'):
    return dict(stage=stage,game=game,model=model,backend=backend)


def test_initial_two_and_reserve():
    a,b,c=[case(game=g) for g in ('numbers3','numbers4','loto7')]
    assert select_batch([a,b,c],{},2,16301)==[a,b]
    assert select_batch([a,b,c],{},8,12000)==[a]
    assert select_batch([a,b,c],{},8,11000)==[]


def test_unknown_model_is_exclusive_until_observed():
    a=case('AutoxLSTM'); b=case('AutoNHITS'); c=case('AutoxLSTM',game='loto6')
    assert select_batch([a,b,c],{},8,16301)==[a]
    assert select_batch([a,b,c],{model_key(a):next_estimate(500)},2,16301)==[a,b]


def test_memory_ramp():
    a=[case(game=str(i)) for i in range(8)]
    assert len(select_batch(a,{model_key(a[0]):next_estimate(400)},8,16301))==7
    assert next_estimate(6000)==12768
    assert len(select_batch(a,{model_key(a[0]):next_estimate(300)},8,16301))==8


def test_fit_count():
    assert fit_count(3)==9000
    assert 2*23*sum(fit_count(x) for x in (3,4,5,6,7))==3450000


def test_parallel_owner_fails_closed(monkeypatch):
    from loto.optimization.nf_gpu_guard import parallel_owner
    monkeypatch.delenv('LOTO_NF_PARALLEL_OWNER',raising=False)
    assert parallel_owner() is False
    monkeypatch.setenv('LOTO_NF_PARALLEL_OWNER',str(os.getpid()))
    with pytest.raises(RuntimeError,match='NOT_PARENT'):parallel_owner()


def test_lease_requires_explicit_gpu(monkeypatch):
    from loto.optimization.nf_gpu_guard import gpu_lease
    monkeypatch.delenv('LOTO_NF_GPU_ENABLE',raising=False)
    with pytest.raises(RuntimeError,match='NOT_AUTHORIZED'):
        with gpu_lease():pytest.fail('unauthorized GPU lease')


def test_case_local_lock_not_allowed_without_controller(tmp_path,monkeypatch):
    from loto.optimization import nf_managed_runs as m
    monkeypatch.delenv('LOTO_NF_PARALLEL_OWNER',raising=False)
    store=m.RunStore(tmp_path/'case')
    (store.inbox/'data.csv').write_text('draw_no,d1,d2,d3\n1,1,2,3\n')
    req=m.RunRequest(input_name='data.csv',game='numbers3',model='AutoDLinear',device='gpu')
    rid=store.submit(req)
    monkeypatch.setattr(m,'_execute',lambda *args:pytest.fail('GPU ran without controller'))
    result=m.work_once(store,store.root/'case.lock')
    assert result['run_id']==rid and result['status']=='FAILED'


def test_owner_with_both_locks_and_same_cgroup(tmp_path,monkeypatch):
    import fcntl
    from pathlib import Path
    from loto.optimization import nf_gpu_guard as g
    gpu=tmp_path/'gpu.lock';dev=tmp_path/'dev.lock'
    gpu.touch();dev.touch()
    monkeypatch.setattr(g,'GPU_LOCK',gpu)
    monkeypatch.setattr(g,'DEVELOPMENT_LOCK',dev)
    monkeypatch.setenv('LOTO_NF_PARALLEL_OWNER',str(os.getppid()))
    original=Path.read_text
    def text(self,*args,**kwargs):
        if str(self).startswith('/proc/') and self.name=='cgroup':return '0::/user.slice/test.service\n'
        return original(self,*args,**kwargs)
    monkeypatch.setattr(Path,'read_text',text)
    with pytest.raises(RuntimeError,match='GLOBAL_LOCK_NOT_HELD'):g.parallel_owner()
    with gpu.open('r') as f,dev.open('r') as h:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        fcntl.flock(h,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert g.parallel_owner()
        monkeypatch.setenv('LOTO_NF_GPU_ENABLE','1')
        calls=[]
        monkeypatch.setattr(g,'watchdog',lambda:calls.append('watchdog'))
        monkeypatch.setattr(g,'gpu_idle',lambda:pytest.fail('shared lease must not require idle'))
        with g.gpu_lease():calls.append('work')
        assert calls==['watchdog','work','watchdog']


def test_process_ancestry(monkeypatch):
    from controller import owner
    parents={20:10,30:20,40:50,50:40}
    monkeypatch.setattr('controller.parent_pid',parents.get)
    assert owner(30,{10:'case-a'})=='case-a'
    assert owner(40,{10:'case-a'}) is None
    assert owner(30,{}) is None


def test_batch_runs_independent_processes_and_records_overlap(tmp_path,monkeypatch):
    import json
    import subprocess
    import sys
    from types import SimpleNamespace
    import controller as ctl
    from loto.optimization import nf_gpu_guard as guard
    a=case(game='numbers3');b=case(game='numbers4',backend='ray')
    req=SimpleNamespace(timeout_seconds=60)
    workers=[]
    def launch(root,attempt,c,request,affinity):
        d=tmp_path/ctl.key(c);d.mkdir()
        p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(0.15)'])
        workers.append(p)
        (d/'status.json').write_text(json.dumps({'run_id':ctl.key(c),'status':'SUCCEEDED','registry':str(d/'registry')}))
        return {'case':c,'request':request,'directory':d,'process':p,'peak':0,'gpu_seen':False}
    def sample():
        assert len(workers)==2
        return {'free_mib':15000,'used_mib':800,'pids':{p.pid:400 for p in workers},'util':30,'temp_c':45,'power_w':70}
    monkeypatch.setattr(ctl,'launch_case',launch)
    monkeypatch.setattr(ctl,'gpu_sample',sample)
    monkeypatch.setattr(ctl,'ram_available_mib',lambda:60000)
    monkeypatch.setattr(ctl,'wait_idle',lambda:None)
    monkeypatch.setattr(guard,'watchdog',lambda:None)
    monkeypatch.setattr(ctl,'verified_status',lambda p,*args:ctl.load(p))
    result,overlap,pressure=ctl.batch_run(tmp_path,tmp_path,[a,b],{ctl.key(a):req,ctl.key(b):req},[0,1,2,3],ctl.time.monotonic()+60)
    assert len(result)==2 and overlap==2 and not pressure
    assert all(x['status']=='SUCCEEDED' and x['certified_overlap']==2 and x['sampled_peak_mib']==400 for x in result)
    assert all(p.poll()==0 for p in workers)
    assert json.loads((tmp_path/'batches.jsonl').read_text())['certified_overlap']==2
