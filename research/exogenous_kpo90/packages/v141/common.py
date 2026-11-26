"""V14 case definitions and reuse verifier, unchanged from the verified source."""
from __future__ import annotations
import hashlib
import inspect
GAMES=('numbers3','numbers4','miniloto','loto6','loto7')
BACKENDS=('optuna','ray')
SMOKE_MODELS=('AutoDLinear','AutoNBEATS','AutoNBEATSx','AutoxLSTM')

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def plan_cases(models):
    """Freeze inventory and all choices before real holdout evaluation."""
    return {
        'smoke':[{'stage':'smoke','game':'numbers3','model':m,'backend':b} for m in SMOKE_MODELS for b in BACKENDS],
        'pilot':[{'stage':'pilot','game':g,'model':'AutoDLinear','backend':b} for g in GAMES for b in BACKENDS],
        'formal':[{'stage':'formal','game':g,'model':m,'backend':b} for g in GAMES for m in sorted(models) for b in BACKENDS],
    }

def request_for(case, case_timeout):
    from loto.optimization.nf_dynamic_hpo import _classes
    from loto.optimization.nf_managed_runs import RunRequest
    stage,model=case['stage'],case['model'];_,cls=_classes(model)
    allowed=set(inspect.signature(cls).parameters)
    fixed={'max_steps':2 if stage=='smoke' else 300,'windows_batch_size':16 if stage=='smoke' else 128}
    if not set(fixed)<=allowed:raise ValueError('required model parameters unsupported')
    if stage!='formal':
        fixed.update({k:v for k,v in {'input_size':16,'batch_size':16,'scaler_type':'identity','moving_avg_window':3}.items() if k in allowed})
    space={'learning_rate':['categorical',[.0001,.001,.003,.01]]}
    if stage=='formal':space['input_size']=['categorical',[16,32,64,128,256]]
    common=dict(input_name='-'.join(case[k] for k in ('stage','game','model','backend'))+'.csv',
                game=case['game'],model=model,backend=case['backend'],device='gpu',precision='32-true',cpus=8,
                fixed=fixed,space=space,sampler='random' if stage!='formal' else 'tpe')
    config=(dict(seeds=[1],trials=2,inner_origins=1,folds=1,test_size=1,holdout=1,min_train=35,timeout_seconds=900)
            if stage=='smoke' else dict(seeds=[1,42,123],trials=2,inner_origins=1,folds=1,test_size=1,holdout=1,min_train=300,timeout_seconds=3600)
            if stage=='pilot' else dict(seeds=[1,42,123],trials=30,inner_origins=5,folds=5,test_size=10,holdout=50,min_train=300,timeout_seconds=case_timeout))
    return RunRequest(**common,**config)

def verify_reuse(store,row):
    from loto.optimization.nf_managed_runs import RunRequest,code_identity
    from loto.optimization.nf_managed_audit import audit_evaluation
    rid=row['run_id'];d=store.runs/rid
    if row['identity']!=code_identity():raise RuntimeError('REUSED_CODE_IDENTITY_CHANGED')
    if sha(d/'input.csv')!=row['input_sha256']:raise RuntimeError('REUSED_INPUT_HASH_CHANGED')
    for name,h in row['result']['artifacts'].items():
        if sha(d/name)!=h:raise RuntimeError('REUSED_ARTIFACT_HASH_CHANGED')
    audit_evaluation(d,RunRequest.model_validate(row['request']))
