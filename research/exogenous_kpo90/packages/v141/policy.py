"""Conservative case-level GPU scheduler. A sampled peak is not a hard GPU quota."""
from __future__ import annotations

RESERVE_MIB=3840
INITIAL_MIB=4096
LIGHT_MODELS={'AutoDLinear','AutoNHITS'}


def model_key(case):
    return (case['stage'],case['model'],case['backend'])


def estimate(case, measured):
    return measured.get(model_key(case), INITIAL_MIB if case['model'] in LIGHT_MODELS else None)


def select_batch(pending, measured, cap, free_mib):
    if not pending or cap<1 or free_mib<12000:
        return []
    first=pending[0]
    need=estimate(first,measured)
    if need is None:
        return [first]
    batch=[]; budget=free_mib-RESERVE_MIB
    for case in pending:
        n=estimate(case,measured)
        if n is not None and n<=budget:
            batch.append(case);budget-=n
        if len(batch)>=cap:break
    return batch


def next_estimate(peak):
    return max(1536, 2*int(peak)+768)


def fit_count(positions, *, seeds=3, blocks=6, trials=30, inner=5, targets=100):
    return positions*seeds*(blocks*trials*inner+targets)
