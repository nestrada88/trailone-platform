"""G1/R1: generated files (build outputs, test coverage data) are ignored and never tracked."""

from __future__ import annotations

import shutil
import subprocess
from fnmatch import fnmatch
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PATTERNS = [
    line.strip()
    for line in (ROOT / '.gitignore').read_text().splitlines()
    if line.strip() and not line.startswith('#')
]


def ignored(path: str) -> bool:
    name = path.rsplit('/', 1)[-1]
    parts = path.split('/')
    return any(
        fnmatch(name, pattern) or (pattern.endswith('/') and pattern.rstrip('/') in parts[:-1])
        for pattern in PATTERNS
    )


def test_build_outputs_are_ignored():
    for path in (
        'frontend/tsconfig.tsbuildinfo',
        'frontend/dist/index.html',
        'frontend/node_modules/vite/package.json',
        'api/.coverage',
        'api/.coverage.host.1234.567890',
        'api/htmlcov/index.html',
        'api/.venv/pyvenv.cfg',  # the virtual environment the README creates
        'docker-compose.override.yml',
    ):
        assert ignored(path), path


def test_lockfile_is_not_ignored():
    assert not ignored('frontend/package-lock.json')


GENERATED = ('.coverage', '.coverage.*', '*.tsbuildinfo')
GENERATED_DIRS = ('htmlcov', 'dist', 'node_modules', '__pycache__')


def test_no_generated_file_is_tracked():
    if shutil.which('git') is None or not (ROOT / '.git').exists():
        pytest.skip('not a git checkout')
    tracked = subprocess.run(
        ['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    offenders = [
        path for path in tracked
        if any(fnmatch(path.rsplit('/', 1)[-1], pattern) for pattern in GENERATED)
        or any(part in GENERATED_DIRS for part in path.split('/')[:-1])
    ]
    assert offenders == []
