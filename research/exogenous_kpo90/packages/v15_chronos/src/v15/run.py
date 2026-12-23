import argparse
import csv
import fcntl
import importlib.metadata as md
import json
import os
import re
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import numpy as np
from .core import GAMES, atomic_json, batches, check_batch, digest, load_series, pool


def cmd(*args):
    return subprocess.check_output(args, text=True, timeout=15).strip()


def gpu_guard(stack):
    if '.service' not in Path('/proc/self/cgroup').read_text():
        raise RuntimeError('GPU requires systemd service')
    for name in ('nf-supervisor-development.lock','nf-v13-gpu.lock'):
        f = stack.enter_context(open('/mnt/e/env/tools/'+name,'a'))
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    state = cmd('systemctl','--user','show','llama-swap-hermes.service','-p','ActiveState','--value')
    if state not in ('inactive','failed'):
        raise RuntimeError('LLM router not inactive')
    if cmd('nvidia-smi','--query-compute-apps=pid','--format=csv,noheader,nounits'):
        raise RuntimeError('GPU compute already active')


def adapter(record, device, mode, offline):
    import torch
    from chronos import ChronosPipeline, ChronosBoltPipeline, Chronos2Pipeline
    model_id = record['model_id']
    revision = record['revision']
    if not re.fullmatch('[0-9a-f]{40}',revision):
        raise ValueError('revision not fixed')
    is2 = 'chronos-2' in model_id
    cls = Chronos2Pipeline if is2 else ChronosBoltPipeline if 'bolt' in model_id else ChronosPipeline
    p = cls.from_pretrained(model_id, revision=revision, device_map=device,
                            torch_dtype=torch.float32, local_files_only=offline, use_safetensors=True)
    p.model.eval()
    devices = {v.device.type for v in p.model.parameters()}
    if devices != {device}:
        raise RuntimeError(f'Unexpected model devices {devices}')
    max_context = getattr(p,'model_context_length',None)
    if max_context is None:
        max_context = p.tokenizer.config.context_length

    @torch.inference_mode()
    def extract(x):
        if x.shape[1] > max_context:
            raise ValueError('context truncation forbidden')
        inp = torch.from_numpy(np.ascontiguousarray(x,dtype=np.float32))
        if is2:
            z,_ = p.embed(inp[:,None,:])
            if not isinstance(z,list) or len(z)!=len(x) or any(t.ndim!=3 or t.shape[0]!=1 for t in z):
                raise ValueError('unexpected Chronos2 embedding contract')
            h = torch.cat(z,dim=0)
        else:
            h,_ = p.embed(inp)
        # Pool ALL returned tokens, including documented special tokens.
        return pool(h.detach().float().cpu().numpy(),mode)
    return extract


def run(a):
    import pyarrow as pa
    import pyarrow.parquet as pq
    catalog = list(csv.DictReader(a.catalog.open(encoding='utf-8-sig')))
    records = [r for r in catalog if r['family_candidate']=='Chronos' and r['model_id'] in a.models]
    if len(records)!=len(set(a.models)):
        raise ValueError('only registered Chronos models are implemented')
    a.out.mkdir(parents=True,exist_ok=True)
    with ExitStack() as stack:
        lock = stack.enter_context((a.out/'run.lock').open('a'))
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if a.device=='cuda':
            gpu_guard(stack)
        if a.device=='cpu':
            os.environ['CUDA_VISIBLE_DEVICES']=''
        import torch
        if a.device=='cuda' and not torch.cuda.is_available():
            raise RuntimeError('CUDA unavailable')
        torch.set_num_threads(1)
        torch.manual_seed(42)
        torch.backends.cuda.matmul.allow_tf32=False
        versions = {k:md.version(k) for k in ('torch','chronos-forecasting','transformers','numpy','pyarrow')}
        identity = {'models':records,'windows':a.windows,'games':a.games,'device':a.device,
                    'pooling':a.pooling,'batch':a.batch,'limit':a.limit,'holdout_excluded':50,
                    'versions':versions,'code':{p.name:digest(p) for p in Path(__file__).parent.glob('*.py')},
                    'data':{g:digest(a.snapshot/f'{g}.dates.csv') for g in a.games}}
        manifest=a.out/'plan.json'
        if manifest.exists() and json.loads(manifest.read_text())!=identity:
            raise RuntimeError('resume identity mismatch')
        if not manifest.exists(): atomic_json(manifest,identity)
        for r in records:
            start=time.monotonic()
            if a.device=='cuda': torch.cuda.reset_peak_memory_stats()
            extract=adapter(r,a.device,a.pooling,not a.download)
            for w in a.windows:
                x=np.stack([np.arange(w)%10,np.arange(w)[::-1]%7]).astype(np.float32)
                dim=check_batch(extract,x)
                print('API_CHECK_PASS',r['model_id'],w,dim,flush=True)
                for g in a.games:
                    dates,draws,y=load_series(a.snapshot,g)
                    if digest(a.snapshot/f'{g}.dates.csv')!=identity['data'][g]:
                        raise RuntimeError('snapshot changed')
                    stop=len(y)-50
                    for pos in range(y.shape[1]):
                        dest=a.out/r['model_id'].replace('/','__')/str(w)/g/f'N{pos+1}'
                        dest.mkdir(parents=True,exist_ok=True)
                        for idx,arr in batches(y[:,pos],w,a.batch,min(stop,w+a.limit) if a.limit else stop):
                            f=dest/f'{idx[0]:08d}.parquet'; m=f.with_suffix('.json')
                            if m.exists():
                                meta=json.loads(m.read_text())
                                if not f.exists() or digest(f)!=meta['sha256'] or meta['rows']!=len(idx):
                                    raise RuntimeError('corrupt checkpoint')
                                continue
                            z=extract(arr)
                            if z.shape!=(len(idx),dim) or not np.isfinite(z).all():
                                raise ValueError('invalid vector shape/values')
                            table=pa.table({'game':[g]*len(idx),'unique_id':[f'N{pos+1}']*len(idx),
                                'ds':[dates[i] for i in idx], 'draw_no':[draws[i] for i in idx],
                                'origin_ds':[dates[i-1] for i in idx], 'origin_draw_no':[draws[i-1] for i in idx],
                                'vector':pa.FixedSizeListArray.from_arrays(pa.array(z.ravel()),dim)})
                            tmp=f.with_suffix('.tmp'); pq.write_table(table,tmp,compression='zstd'); tmp.replace(f)
                            atomic_json(m,{'sha256':digest(f),'rows':len(idx),'dimension':dim})
            del extract
            if a.device=='cuda':
                torch.cuda.synchronize(); peak=torch.cuda.max_memory_allocated(); torch.cuda.empty_cache()
            else: peak=0
            print('MODEL_COMPLETE',r['model_id'],'seconds',time.monotonic()-start,'peak_allocated',peak,flush=True)
        atomic_json(a.out/'summary.json',{'status':'EXECUTED','models':len(records),'holdout_scored':False,
                   'runtime_certification':'PARTIALLY_VERIFIED','prospective':False})


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--catalog',type=Path,required=True);p.add_argument('--snapshot',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--models',nargs='+',required=True)
    p.add_argument('--games',nargs='+',choices=GAMES,default=list(GAMES));p.add_argument('--windows',nargs='+',type=int,default=[64])
    p.add_argument('--batch',type=int,default=32);p.add_argument('--limit',type=int,default=16)
    p.add_argument('--device',choices=['cpu','cuda'],default='cpu');p.add_argument('--pooling',choices=['mean','last'],default='mean')
    p.add_argument('--download',action='store_true');a=p.parse_args()
    if a.batch<1 or a.limit<0 or min(a.windows)<1: p.error('invalid budget')
    run(a)

if __name__=='__main__': main()
