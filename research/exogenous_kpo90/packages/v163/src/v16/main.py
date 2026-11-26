import argparse,json,os,math
from pathlib import Path
import numpy as np
import pandas as pd
import optuna
from .core import GAMES,load_series,digest,atomic_json
from .integrate import require,align_hybrid,vector_group,legacy_groups
from .search import features,nested,metrics


def main():
    p=argparse.ArgumentParser(); p.add_argument('--snapshot',type=Path,required=True);p.add_argument('--chronos',type=Path,required=True);p.add_argument('--inputs',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--games',nargs='+',choices=list(GAMES),default=list(GAMES));p.add_argument('--trials',type=int,default=30);p.add_argument('--folds',type=int,default=5);p.add_argument('--size',type=int,default=10);p.add_argument('--seeds',nargs='+',type=int,default=[1,42,123]);p.add_argument('--exploratory',action='store_true');a=p.parse_args()
    require(a.folds>=2 and a.size>=1 and a.trials>=1,'budget'); require(a.exploratory,'external sources not causally certified; explicit exploratory mode required')
    a.out.mkdir(parents=True,exist_ok=False)
    spec=json.loads(a.inputs.read_text()); h=spec['hybrid']; hp=Path(h['path']); require(digest(hp)==h['sha256'],'hybrid hash')
    frame=pd.read_parquet(hp); require(list(frame.columns)==h['columns'] and len(frame)==h['rows'],'hybrid schema')
    columns=[c for c in h['columns'] if c not in {'loto','unique_id','ds','y'}]; require(len(columns)==1847,'hybrid feature count')
    plan=json.loads((a.chronos/'plan.json').read_text()); require(plan['limit']==0 and plan['windows']==[64] and plan['holdout_excluded']==50 and plan['device']=='cpu' and plan['pooling']=='mean','chronos plan')
    registered={r['model_id'].replace('/','__') for r in plan['models']}; require(set(spec['models'])<=registered,'model identity')
    data={g:digest(a.snapshot/f'{g}.dates.csv') for g in a.games}; require(all(plan['data'][g]==v for g,v in data.items()),'snapshot mismatch')
    atomic_json(a.out/'plan.json',{'status':'EXPLORATORY_ONLY','data':data,'hybrid':h['sha256'],'chronos_plan':digest(a.chronos/'plan.json'),'models':spec['models'],'trials':a.trials,'folds':a.folds,'size':a.size,'seeds':a.seeds,'holdout':50,'code':{f.name:digest(f) for f in Path(__file__).parent.glob('*.py')}})
    storage='sqlite:///'+str((a.out/'optuna.sqlite').resolve()); all_results=[]
    for g in a.games:
        dates,draws,values=load_series(a.snapshot,g);dates=dates[:-50];draws=draws[:-50];values=values[:-50];lo,hi=(0,9) if g.startswith('numbers') else (1,{'miniloto':31,'loto6':43,'loto7':37}[g])
        for j in range(values.shape[1]):
            y=values[:,j].astype(int); base=features(y,dates); groups=dict(base); X,coverage=align_hybrid(frame,g,j+1,dates,y,columns)
            for name,idx in legacy_groups(columns).items(): groups[name]=X[:,idx]
            hashes={}
            for model,dim in spec['models'].items():
                v,hh=vector_group(a.chronos,model,g,j+1,dates,draws,dim);groups['embedding_'+model]=v;hashes.update(hh)
            atomic_json(a.out/f'{g}-N{j+1}-inputs.json',{'hashes':hashes,'hybrid_coverage':coverage,'groups':{k:v.shape[1] for k,v in groups.items()},'causality':'UNVERIFIED'})
            for seed in a.seeds:
                for mode,gg in [('base',base),('external',groups)]:
                    name=f'{g}-N{j+1}-{seed}-{mode}';r,pred=nested(gg,y,lo,hi,a.trials,a.folds,a.size,seed,storage,name)
                    for row in pred: row['ds']=dates[row['index']];row['draw_no']=draws[row['index']]
                    atomic_json(a.out/f'{name}.json',{'folds':r,'predictions':pred,'status':'EXPLORATORY_ONLY' if mode=='external' else 'DEVELOPMENT_ONLY'})
                    all_results.append({'game':g,'pos':j+1,'seed':seed,'mode':mode,'predictions':pred});print('COMPLETE',name,flush=True)
    summary=[]
    for g in a.games:
        for seed in a.seeds:
            for mode in ('base','external'):
                rr=[r for r in all_results if (r['game'],r['seed'],r['mode'])==(g,seed,mode)]; rows=[x for r in rr for x in r['predictions']]; hits={}
                for x in rows: hits.setdefault(x['draw_no'],[]).append(abs(x['actual']-x['prediction'])<=1)
                require(all(len(v)==GAMES[g] for v in hits.values()),'all position coverage')
                summary.append({'game':g,'seed':seed,'mode':mode,**metrics([x['actual'] for x in rows],[x['prediction'] for x in rows]),'all_position_hit1':float(np.mean([all(v) for v in hits.values()])),'n':len(rows)})
    atomic_json(a.out/'summary.json',{'status':'EXPLORATORY_ONLY','metrics':summary,'holdout_scored':False,'prospective':False,'champion_eligible':False})
if __name__=='__main__': main()
