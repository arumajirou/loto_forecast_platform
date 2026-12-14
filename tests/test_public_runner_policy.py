from pathlib import Path
import importlib.util
import pytest

path = Path(__file__).resolve().parents[1] / 'scripts/check_public_runner_policy.py'
spec = importlib.util.spec_from_file_location('runner_policy', path)
assert spec and spec.loader
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

BASE = '''on: [pull_request]
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - run: python -m pytest
'''

def check(s):
    return policy.inspect_workflow(s, 'ci.yml')


def test_valid():
    assert check(BASE) == []


@pytest.mark.parametrize('old,new', [
    ('ubuntu-24.04', '[self-hosted, Linux]'),
    ('ubuntu-24.04', '${{ inputs.runner }}'),
    ('ubuntu-24.04', '{group: private}'),
    ('ubuntu-24.04', 'gpu'),
    ('ubuntu-24.04', '${{ matrix.os }}'),
    ('contents: read', 'contents: write'),
    ('persist-credentials: false', 'persist-credentials: true'),
    ('persist-credentials: false', 'repository: other/private\n          persist-credentials: false'),
    ('python -m pytest', 'git push origin main'),
    ('python -m pytest', 'nvidia-smi'),
    ('python -m pytest', 'psql localdb'),
    ('python -m pytest', 'echo ${{ secrets.PRIVATE_TOKEN }}'),
    ('python -m pytest', 'echo ${{ secrets[inputs.name] }}'),
    ('python -m pytest', 'ssh host'),
    ('python -m pytest', 'echo $DATABASE_URL'),
    ('pull_request', 'pull_request_target'),
    ('3d3c42e5aac5ba805825da76410c181273ba90b1', 'v7'),
    ('runs-on: ubuntu-24.04', 'runs-on: ubuntu-24.04\n    runs-on: ubuntu-24.04'),
    ('runs-on: ubuntu-24.04', 'runs-on: &host ubuntu-24.04'),
    ('runs-on: ubuntu-24.04', 'runs-on: ubuntu-24.04\n    uses: owner/private/.github/workflows/gpu.yml@main'),
])
def test_rejects(old,new):
    assert check(BASE.replace(old,new))


def test_matrix():
    value = BASE.replace('runs-on: ubuntu-24.04','runs-on: ${{ matrix.os }}\n    strategy:\n      matrix:\n        os: [ubuntu-latest, windows-latest]')
    assert check(value) == []
    assert check(value.replace('windows-latest','self-hosted'))
    assert check(value.replace('os: [ubuntu-latest, windows-latest]','os: [ubuntu-latest]\n        include: [{os: self-hosted}]'))


def test_arbitrary_revision_rejected():
    assert check(BASE.replace('3d3c42e5aac5ba805825da76410c181273ba90b1', 'a' * 40))


def test_cross_action_revision_rejected():
    assert check(BASE.replace('actions/checkout@', 'astral-sh/setup-uv@'))
