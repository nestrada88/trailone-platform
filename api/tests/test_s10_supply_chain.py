"""S10: reproducible builds: lockfiles used by the images, pinned base images, supported Node."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def from_images(dockerfile: str) -> list[str]:
    return re.findall(r'^FROM\s+(\S+)', (ROOT / dockerfile).read_text(), re.MULTILINE)


def test_base_images_pin_release_line_and_os():
    images = from_images('api/Dockerfile') + from_images('frontend/Dockerfile')
    assert images == ['python:3.11-slim-trixie', 'node:24-alpine3.24', 'nginx:1.30-alpine3.24']
    for image in images:
        assert not re.search(r':(latest|stable|mainline|lts)\b', image), image


def test_python_image_installs_hash_locked_requirements():
    dockerfile = (ROOT / 'api' / 'Dockerfile').read_text()
    assert 'pip install --no-cache-dir --require-hashes -r requirements.lock' in dockerfile
    lock = (ROOT / 'api' / 'requirements.lock').read_text()
    locked = {m.group(1).lower() for m in re.finditer(r'^([A-Za-z0-9_.-]+)==', lock, re.MULTILINE)}
    declared = {
        re.split(r'[<>=\[ ;]', line.strip(), maxsplit=1)[0].lower()
        for line in (ROOT / 'api' / 'requirements.txt').read_text().splitlines()
        if line.strip() and not line.startswith('#')
    }
    assert declared <= locked, declared - locked
    pinned_blocks = re.findall(r'^[A-Za-z0-9_.-]+==[^\n]*(?:\n\s+--hash=sha256:[0-9a-f]{64}[^\n]*)+', lock, re.MULTILINE)
    assert len(pinned_blocks) == len(locked)  # every pin carries hashes


def test_frontend_image_uses_npm_ci_with_committed_lockfile():
    dockerfile = (ROOT / 'frontend' / 'Dockerfile').read_text()
    assert 'RUN npm ci' in dockerfile and 'npm install' not in dockerfile
    package = json.loads((ROOT / 'frontend' / 'package.json').read_text())
    lock = json.loads((ROOT / 'frontend' / 'package-lock.json').read_text())
    assert lock['lockfileVersion'] >= 3
    root = lock['packages']['']
    assert root.get('dependencies', {}) == package.get('dependencies', {})
    assert root.get('devDependencies', {}) == package.get('devDependencies', {})
