"""Create a separate immutable V14.1 source and snapshot, without changing V14."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent
BASE = Path('/mnt/e/env/tools')
OLD = BASE / 'nf-v132-v14-campaign'
ORIGINAL = Path('/mnt/e/env/ts/nf-adapter-worktree-20261125-223030')


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def inventory(src):
    return {str(p.relative_to(src)): sha(p) for p in sorted(src.rglob('*.py')) if p.is_file()}


def prepare(root: Path):
    root = root.resolve()
    manifest = json.loads((PKG/'v14-manifest.json').read_text())
    source = root/'work'; freeze = root/'source-manifest.json'
    old_plan = json.loads((OLD/'campaign-plan.json').read_text())
    # Original source must still match V14's recorded base and applied changes.
    expected = dict(manifest['requires'])
    expected.update({k: v['after'] for k,v in manifest['changes'].items()})
    for name,h in expected.items():
        if sha(ORIGINAL/name) != h:
            raise RuntimeError('V14_SOURCE_HASH_MISMATCH='+name)
    for path in (ORIGINAL/'src').rglob('*'):
        if path.is_symlink(): raise RuntimeError('SOURCE_SYMLINK='+str(path))
    head = subprocess.check_output(['git','-C',str(ORIGINAL),'rev-parse','HEAD'],text=True).strip()
    if head != manifest['head']:
        raise RuntimeError('ORIGINAL_HEAD_CHANGED')
    original_hashes = inventory(ORIGINAL/'src')
    # Recompute the exact V14 source identity, not merely selected file hashes.
    digest = hashlib.sha256()
    for name,h in sorted(original_hashes.items(), key=lambda item: Path(item[0]).parts):
        if name.startswith('loto/'):
            payload = json.dumps([name[5:],h],sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)+'\n'
            digest.update(payload.encode('utf-8'))
    if digest.hexdigest() != old_plan['code_identity']['source_sha256']:
        raise RuntimeError('V14_FULL_SOURCE_IDENTITY_CHANGED')
    # Compare full inventory of the copy, and preserve original V14 identity as metadata.
    patch_files = [p for p in sorted((PKG/'new').rglob('*.py'))]
    desired = dict(original_hashes)
    for p in patch_files:
        rel = p.relative_to(PKG/'new')
        if sha(ORIGINAL/rel) != sha(PKG/'before'/rel):
            raise RuntimeError('PATCH_BASE_MISMATCH='+str(rel))
        desired[str(rel.relative_to('src'))] = sha(p)
    record = {'original_git_head':head,'original_v14_identity':old_plan['code_identity'],
              'original_python_files':original_hashes,'parallel_python_files':desired}
    if source.exists() or freeze.exists():
        if not source.is_dir() or not freeze.is_file(): raise RuntimeError('PARTIAL_SOURCE_COPY')
        if json.loads(freeze.read_text()) != record or inventory(source/'src') != desired:
            raise RuntimeError('PARALLEL_SOURCE_IDENTITY_CHANGED')
    else:
        temp = root/f'.work-{os.getpid()}'
        temp.mkdir(parents=True,exist_ok=False)
        shutil.copytree(ORIGINAL/'src',temp/'src',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        shutil.copytree(ORIGINAL/'tests',temp/'tests',ignore=shutil.ignore_patterns('__pycache__','*.pyc','.pytest_cache'),symlinks=True)
        shutil.copy2(ORIGINAL/'pyproject.toml',temp/'pyproject.toml')
        for p in patch_files:
            shutil.copy2(p,temp/p.relative_to(PKG/'new'))
        if inventory(ORIGINAL/'src') != original_hashes or inventory(temp/'src') != desired:
            raise RuntimeError('SOURCE_COPY_HASH_MISMATCH')
        temp.rename(source)
        with freeze.open('x') as f: json.dump(record,f,indent=2)
    # Reuse exact frozen raw and all canonical/development data. No DB access.
    snapshot = root/'snapshot'
    subprocess.run(['sha256sum','-c','--quiet','SHA256SUMS'],cwd=OLD/'snapshot',check=True)
    if not snapshot.exists():
        temp = root/f'.snapshot-{os.getpid()}'
        shutil.copytree(OLD/'snapshot',temp)
        subprocess.run(['sha256sum','-c','--quiet','SHA256SUMS'],cwd=temp,check=True)
        temp.rename(snapshot)
    subprocess.run(['sha256sum','-c','--quiet','SHA256SUMS'],cwd=snapshot,check=True)
    if (snapshot/'SHA256SUMS').read_bytes() != (OLD/'snapshot/SHA256SUMS').read_bytes():
        raise RuntimeError('SNAPSHOT_MISMATCH')
    # Original synthetic certification remains historical, not parallel certification.
    reference = root/'historical-v14-benchmark.json'
    original = OLD/'attempts/20261126-005845-982372/benchmark/summary.json'
    rows = json.loads(original.read_text())['rows']
    keys={(r['backend'],r['model'],r['seed'],r['variant']) for r in rows}
    if len(rows)!=40 or len(keys)!=40 or any(r['status']!='VERIFIED' for r in rows):
        raise RuntimeError('V14_BENCHMARK_INCOMPLETE')
    if reference.exists():
        if sha(reference)!=sha(original): raise RuntimeError('V14_REFERENCE_CHANGED')
    else: shutil.copy2(original,reference)
    print('SOURCE_AND_SNAPSHOT_VERIFIED',flush=True)

if __name__=='__main__':
    prepare(Path(sys.argv[1]))
