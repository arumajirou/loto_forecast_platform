"""Strict alignment, immutable input checks; exploratory legacy/vector imports."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from .core import digest, load_series, GAMES


def require(ok, message):
    if not ok:
        raise ValueError(message)


def align_hybrid(frame, game, pos, dates, y, columns):
    # No guessed aliases: only explicit game mapping and exact position keys.
    aliases = {'miniloto': ['miniloto', 'mini']}
    f = frame[frame.loto.isin(aliases.get(game, [game])) & (frame.unique_id == f'N{pos}')].copy()
    f['ds'] = pd.to_datetime(f.ds)
    require(not f.ds.duplicated().any(), 'duplicate hybrid date')
    f = f.set_index('ds').reindex(pd.to_datetime(dates))
    observed = f.y.notna().to_numpy()
    require(observed.any(), f'no hybrid coverage {game} N{pos}')
    require(np.array_equal(f.y.to_numpy()[observed], y[observed]), 'hybrid target mismatch')
    # Conservative one-draw lag, NOT a proof against upstream lookahead.
    return f[columns].shift(1).to_numpy(dtype=np.float32), int(observed.sum())


def validate_vectors(frame, dates, draws, game, pos, dim):
    require(list(frame.columns)==['game','unique_id','ds','draw_no','origin_ds','origin_draw_no','vector'], 'vector schema')
    idx = frame.draw_no.to_numpy(dtype=np.int64)-1
    require(len(idx)>0 and np.all((idx>=64)&(idx<len(dates))), 'vector range')
    require(np.array_equal(idx,np.arange(idx[0],idx[0]+len(idx))), 'vector order')
    require((frame.game==game).all() and (frame.unique_id==f'N{pos}').all(), 'vector identity')
    require(np.array_equal(pd.to_datetime(frame.ds).to_numpy(),pd.to_datetime(np.asarray(dates)[idx]).to_numpy()), 'target dates')
    require(np.array_equal(frame.origin_draw_no.to_numpy(),np.asarray(draws)[idx-1]), 'origin draw')
    require(np.array_equal(pd.to_datetime(frame.origin_ds).to_numpy(),pd.to_datetime(np.asarray(dates)[idx-1]).to_numpy()), 'origin dates')
    z=np.stack(frame.vector.to_numpy()).astype(np.float32)
    require(z.shape==(len(idx),dim) and np.isfinite(z).all() and np.all(np.any(z!=0,axis=1)), 'vector values')
    return idx,z


def vector_group(root, model, game, pos, dates, draws, dim):
    d=root/model/'64'/game/f'N{pos}'
    z=np.full((len(dates),dim),np.nan,np.float32); seen=np.zeros(len(dates),bool)
    hashes={}
    for p in sorted(d.glob('*.parquet')):
        m=json.loads(p.with_suffix('.json').read_text()); h=digest(p)
        require(h==m['sha256'] and m['dimension']==dim,'checkpoint hash/dim')
        f=pd.read_parquet(p); require(len(f)==m['rows'],'checkpoint rows')
        idx,v=validate_vectors(f,dates,draws,game,pos,dim)
        require(not seen[idx].any(),'duplicate vector key'); seen[idx]=True; z[idx]=v; hashes[str(p)]=h
    require(seen[64:].all() and not seen[:64].any(), 'incomplete vector coverage')
    return z,hashes


def legacy_groups(columns):
    result={}
    for i,c in enumerate(columns):
        prefix=c.split('__')[0] if '__' in c else c.split('_')[0]
        # Limit group count while keeping window/family distinction.
        if prefix.startswith('w') and prefix[1:].isdigit(): prefix='cpu_'+prefix
        result.setdefault('hybrid_'+prefix,[]).append(i)
    return result
