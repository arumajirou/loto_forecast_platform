import csv
import hashlib
import json
from pathlib import Path

import numpy as np

GAMES = {"numbers3": 3, "numbers4": 4, "miniloto": 5, "loto6": 6, "loto7": 7}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def atomic_json(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True))
    tmp.replace(path)


def load_series(root, game):
    path = root / f'{game}.dates.csv'
    with path.open(newline='', encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    n = GAMES[game]
    dates = [r['ds'] for r in rows]
    draws = [int(r['draw_no']) for r in rows]
    if dates != sorted(set(dates)) or draws != list(range(1, len(rows)+1)):
        raise ValueError('invalid date/draw order')
    y = np.array([[int(r[f'N{i}']) for i in range(1, n+1)] for r in rows], dtype=np.float32)
    lo, hi = (0, 9) if game.startswith('numbers') else (1, {'miniloto':31,'loto6':43,'loto7':37}[game])
    if not ((y >= lo) & (y <= hi)).all() or (lo == 1 and not (np.diff(y,axis=1)>0).all()):
        raise ValueError('invalid targets')
    return dates, draws, y


def batches(y, window, batch, stop):
    if not 0 < window < stop <= len(y) or batch < 1:
        raise ValueError('invalid window/stop/batch')
    for start in range(window, stop, batch):
        idx = np.arange(start, min(start+batch, stop))
        yield idx, np.stack([y[i-window:i] for i in idx])


def pool(x, mode):
    if x.ndim != 3 or x.shape[1] == 0:
        raise ValueError('invalid hidden shape')
    if mode == 'mean':
        out = x.mean(axis=1)
    elif mode == 'last':
        out = x[:, -1, :]
    else:
        raise ValueError('unsupported pooling')
    if not np.isfinite(out).all():
        raise ValueError('nonfinite vector')
    return out.astype(np.float32)


def check_batch(extract, x):
    a = extract(x)
    b = np.concatenate([extract(row[None,:]) for row in x])
    c = extract(x[::-1].copy())[::-1]
    if a.ndim != 2 or a.shape[0] != len(x) or not np.isfinite(a).all():
        raise ValueError('invalid vector')
    np.testing.assert_allclose(a,b,rtol=1e-4,atol=1e-4)
    np.testing.assert_allclose(a,c,rtol=1e-4,atol=1e-4)
    return a.shape[1]
