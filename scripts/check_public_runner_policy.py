"""Fail-closed static runner policy check. Not a network isolation certification."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import yaml

HOSTED = frozenset({'ubuntu-24.04', 'ubuntu-latest', 'windows-2025', 'windows-latest'})
READ_PERMISSIONS = frozenset({'actions', 'attestations', 'checks', 'contents', 'deployments', 'discussions', 'id-token', 'issues', 'models', 'packages', 'pages', 'pull-requests', 'repository-projects', 'security-events', 'statuses'})
ACTION = frozenset({
    'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1',
    'astral-sh/setup-uv@20cfd1bf945f4377ade1205e4dbc17946fc9a30d',
    'actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a',
    'actions/download-artifact@3e5f45b2cfb9172054b4087a40e8e0b5a5461e7c',
    'actions/configure-pages@7d49c7f84dd524bd66b6a2581e8c3b295744e47d',
    'actions/upload-pages-artifact@fc324d3547104276b827a68afc52ff2a11cc49c9',
    'actions/deploy-pages@f33f361415d7d042451839309b0b307ca4de1eab',
})
UNSAFE_RUN = re.compile(r'\b(?:git\s+push|gh\s+(?:workflow\s+run|api\b[^\n]*(?:dispatches|/actions/runners))|nvidia-smi|ssh\b|scp\b|psql\b|sudo\b) |\b(?:DATABASE_URL|PGPASSWORD|CUDA_VISIBLE_DEVICES|PRIVATE_GPU_TOKEN)\b|/mnt/[a-z]/|/home/az/', re.I | re.X)
# This intentionally restricts workflow syntax. It is not a general-purpose shell parser.

class StrictLoader(yaml.SafeLoader):
    pass

# YAML 1.2-like boolean handling: GitHub Actions' `on` remains a string.
StrictLoader.yaml_implicit_resolvers = {
    key: [(tag, regex) for tag, regex in values if tag != 'tag:yaml.org,2002:bool']
    for key, values in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
StrictLoader.add_implicit_resolver('tag:yaml.org,2002:bool', re.compile(r'^(?:true|false)$', re.I), list('tTfF'))

def unique_mapping(loader: StrictLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for k, v in node.value:
        key = loader.construct_object(k)
        if not isinstance(key, str):
            raise ValueError('non-string YAML mapping key')
        if key in result:
            raise ValueError(f'duplicate YAML key: {key}')
        result[key] = loader.construct_object(v)
    return result

StrictLoader.add_constructor('tag:yaml.org,2002:map', unique_mapping)


def inspect_workflow(text: str, name: str) -> list[str]:
    errors: list[str] = []
    def reject(reason: str) -> None:
        errors.append(f'{name}: {reason}')
    try:
        # Reject aliases/anchors, including merge-key tricks and cyclic structures.
        if any(isinstance(t, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken)) for t in yaml.scan(text, Loader=StrictLoader)):
            raise ValueError('YAML anchors, aliases and explicit tags forbidden')
        data = yaml.load(text, Loader=StrictLoader)
    except (yaml.YAMLError, ValueError, TypeError) as exc:
        return [f'{name}: invalid YAML: {exc}']
    if not isinstance(data, dict):
        return [f'{name}: workflow must be a mapping']
    on = data.get('on')
    events = set(on) if isinstance(on, (dict, list)) and all(isinstance(x, str) for x in on) else {on} if isinstance(on, str) else set()
    allowed_events = {'push', 'pull_request', 'workflow_dispatch', 'schedule', 'issues'}
    if not events or events - allowed_events:
        reject('unsupported or missing trigger')
    def permissions(value: Any, where: str, pages: bool = False) -> None:
        if not isinstance(value, dict):
            reject(f'{where}: explicit permission mapping required')
            return
        for k, v in value.items():
            if k not in READ_PERMISSIONS or not isinstance(v, str) or (v not in {'read', 'none'} and not (pages and k in {'pages','id-token'} and v == 'write')):
                reject(f'{where}: forbidden permission {k}')
    permissions(data.get('permissions'), 'workflow')
    jobs = data.get('jobs')
    if not isinstance(jobs, dict) or not jobs:
        return errors + [f'{name}: no job mapping']
    for jid, job in jobs.items():
        if not isinstance(job, dict):
            reject(f'{jid}: invalid job')
            continue
        if 'uses' in job or 'secrets' in job:
            reject(f'{jid}: reusable workflow or secret delegation forbidden')
        runner = job.get('runs-on')
        if runner == '${{ matrix.os }}':
            strategy = job.get('strategy')
            matrix = strategy.get('matrix') if isinstance(strategy, dict) else None
            if not isinstance(matrix, dict) or set(matrix) != {'os'} or not isinstance(matrix['os'], list) or not matrix['os'] or any(not isinstance(x, str) or x not in HOSTED for x in matrix['os']):
                reject(f'{jid}: dynamic matrix not an explicit hosted-only list')
        elif not isinstance(runner, str) or runner not in HOSTED:
            reject(f'{jid}: runner not allowlisted')
        if any(key in job for key in ('container', 'services')):
            reject(f'{jid}: job container/services require separate review')
        if 'permissions' in job:
            # Only the existing explicit Pages job may have scoped publishing rights.
            pages = (name == 'github-visual-dashboard-build.yml' and jid == 'deploy' and job.get('if') == "${{ github.event_name == 'workflow_dispatch' && inputs.deploy_pages }}" and job.get('environment') is not None)
            permissions(job['permissions'], str(jid), pages)
        steps = job.get('steps')
        if not isinstance(steps, list) or not steps:
            reject(f'{jid}: missing steps')
            continue
        for step in steps:
            if not isinstance(step, dict):
                reject(f'{jid}: invalid step')
                continue
            uses = step.get('uses')
            if uses is not None:
                if not isinstance(uses, str) or uses not in ACTION:
                    reject(f'{jid}: unapproved or unpinned action')
                elif uses.startswith('actions/checkout@'):
                    config = step.get('with')
                    if not isinstance(config, dict) or config.get('persist-credentials') is not False or any(k in config for k in ('repository','token','ssh-key')):
                        reject(f'{jid}: checkout credentials or external repository')
            run = step.get('run')
            if run is not None and (not isinstance(run, str) or UNSAFE_RUN.search(run)):
                reject(f'{jid}: forbidden direct execution/transport marker')
    # Detect non-default secret references anywhere (including env and expressions).
    for match in re.finditer(r'\bsecrets\s*(?:\.\s*([A-Za-z0-9_]+)|\[)', text, re.I):
        if match.group(1) != 'GITHUB_TOKEN':
            reject('non-default or dynamic secret reference')
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workflow_dir', type=Path)
    args = parser.parse_args()
    directory = args.workflow_dir
    paths = sorted(p for p in directory.glob('*') if p.suffix in {'.yml', '.yaml'})
    errors: list[str] = []
    if not paths or directory.is_symlink():
        errors.append('missing workflows or symlink directory')
    for path in paths:
        if path.is_symlink() or not path.is_file():
            errors.append(f'{path.name}: unsafe workflow path')
            continue
        errors.extend(inspect_workflow(path.read_text(encoding='utf-8'), path.name))
    print(json.dumps({'workflow_count': len(paths), 'violations': errors, 'verdict': 'FAIL' if errors else 'PASS_STATIC_ONLY', 'runtime_isolation_certified': False}, indent=2))
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
