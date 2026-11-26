"""Development-only nested screening; no holdout scoring."""
import numpy as np
import optuna
from sklearn.ensemble import ExtraTreesClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.decomposition import PCA
from sklearn.model_selection import TimeSeriesSplit

def features(y, dates):
    import pandas as pd
    s=pd.Series(y); p=s.shift(1); d=pd.DatetimeIndex(pd.to_datetime(dates)); groups={}
    groups['calendar']=np.column_stack([np.sin(2*np.pi*d.dayofweek/7),np.cos(2*np.pi*d.dayofweek/7),np.sin(2*np.pi*d.month/12),np.cos(2*np.pi*d.month/12)])
    groups['lags']=np.column_stack([s.shift(k) for k in [1,2,3,7,14,30]])
    for k in [8,16,32,64,128,256]:
        r=p.rolling(k);groups[f'rolling_{k}']=np.column_stack([r.mean(),r.std(),r.min(),r.max(),r.median()])
    return groups

def decision(prob, classes, lo, hi):
    candidates=np.arange(lo,hi+1); return candidates[np.argmax(prob @ (np.abs(np.asarray(classes)[:,None]-candidates[None,:])<=1),axis=1)]

def metrics(y,p):
    e=np.asarray(y)-np.asarray(p);return {'hit1':float(np.mean(abs(e)<=1)), 'mae':float(np.mean(abs(e))), 'mse':float(np.mean(e**2)), 'rmse':float(np.sqrt(np.mean(e**2)))}

def splits(n, folds, size):
    if n-folds*size<300: raise ValueError('insufficient history')
    return list(TimeSeriesSplit(n_splits=folds,test_size=size).split(np.arange(n)))

def fit_predict(groups,y,tr,te,cfg,seed,lo,hi):
    names=cfg['groups']; candidates=np.arange(lo,hi+1)
    if not names:
        counts=np.bincount(y[tr].astype(int),minlength=hi+1)[lo:hi+1];return np.repeat(decision(counts[None,:]/counts.sum(),candidates,lo,hi),len(te))
    Xtr=np.column_stack([groups[n][tr] for n in names]); Xte=np.column_stack([groups[n][te] for n in names]); Xtr=np.where(np.isfinite(Xtr),Xtr,np.nan); Xte=np.where(np.isfinite(Xte),Xte,np.nan)
    keep=np.nanstd(Xtr,axis=0)>0
    Xtr=Xtr[:,keep]; Xte=Xte[:,keep]
    if not Xtr.shape[1]: return fit_predict(groups,y,tr,te,{'groups':[]},seed,lo,hi)
    steps=[SimpleImputer(strategy='median'),StandardScaler()]
    k=min(cfg['k'],Xtr.shape[1],len(tr)-1)
    if cfg['reduce']=='pca': steps.append(PCA(n_components=k,random_state=seed,svd_solver="randomized"))
    elif cfg['reduce']=='topk': steps.append(SelectKBest(f_classif,k=k))
    if cfg['model']=='trees': steps.append(ExtraTreesClassifier(n_estimators=cfg['trees'],min_samples_leaf=cfg['leaf'],n_jobs=1,random_state=seed))
    else: steps.append(LogisticRegression(C=cfg['C'],max_iter=500,random_state=seed))
    if len(np.unique(y[tr]))==1:return np.repeat(y[tr][0],len(te))
    model=make_pipeline(*steps);model.fit(Xtr,y[tr]);return decision(model.predict_proba(Xte),model.classes_,lo,hi)

def suggest(t,names):
    return {'groups':[n for n in names if t.suggest_categorical('use_'+n,[False,True])], 'reduce':t.suggest_categorical('reduce',['none','topk','pca']), 'k':t.suggest_categorical('k',[8,16,32,64,128]), 'model':t.suggest_categorical('model',['trees','logistic']), 'trees':t.suggest_categorical('trees',[64,128]),'leaf':t.suggest_int('leaf',2,16),'C':t.suggest_float('C',.01,10,log=True)}

def nested(groups,y,lo,hi,trials,folds,size,seed,storage,name):
    results=[]; preds=[]
    for fold,(tr,te) in enumerate(splits(len(y),folds,size)):
        inner=splits(len(tr),folds,size)
        study=optuna.create_study(direction='maximize',sampler=optuna.samplers.TPESampler(seed=seed),storage=storage,study_name=f'{name}-{seed}-{fold}')
        def objective(t):
            cfg=suggest(t,sorted(groups));t.set_user_attr('config',cfg)
            return float(np.mean([metrics(y[tr[b]],fit_predict(groups,y,tr[a],tr[b],cfg,seed,lo,hi))['hit1'] for a,b in inner]))
        names=sorted(groups)
        # Mandatory coverage: each group alone and all groups, both model families.
        presets=[([],"logistic"),(names,"logistic"),(names,"trees")]+[([n],"logistic") for n in names]
        for selected,model in presets:
            study.enqueue_trial({**{"use_"+n:n in selected for n in names},"reduce":"topk","k":32,"model":model,"trees":64,"leaf":5,"C":0.1})
        study.optimize(objective,n_trials=max(trials,len(presets)))
        cfg=study.best_trial.user_attrs['config']; p=fit_predict(groups,y,tr,te,cfg,seed,lo,hi)
        # Rolling one-step evaluation: previous test outcomes are observed before next target.
        baseline={ 'random':np.random.default_rng(seed+fold).integers(lo,hi+1,len(te)), 'fixed':np.repeat((lo+hi)//2,len(te)), 'mean':np.repeat(np.rint(y[tr].mean()),len(te)), 'median':np.repeat(np.rint(np.median(y[tr])),len(te)), 'last':y[te-1], 'frequency':fit_predict(groups,y,tr,te,{'groups':[]},seed,lo,hi)}
        x=y[tr[:-1]]; z=y[tr[1:]]; slope=float(np.cov(x,z,ddof=0)[0,1]/np.var(x)) if np.var(x)>0 else 0.; intercept=float(z.mean()-slope*x.mean()); baseline['ar1']=np.clip(np.rint(intercept+slope*y[te-1]),lo,hi)
        results.append({'fold':fold,'config':cfg,'inner_hit1':study.best_value,'metrics':metrics(y[te],p),'baselines':{k:metrics(y[te],v) for k,v in baseline.items()}})
        preds.extend({'index':int(i),'actual':int(y[i]),'prediction':int(v),'fold':fold} for i,v in zip(te,p))
    return results,preds
