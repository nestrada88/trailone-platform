"""Q2: the READMEs point only at files that exist and list the endpoints the API serves."""

from __future__ import annotations

import re
from pathlib import Path

from app.main import app
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / 'README.md', ROOT / 'api' / 'README.md']


def test_relative_links_resolve():
    for doc in DOCS:
        for target in re.findall(r'\]\(([^)#\s]+)\)', doc.read_text()):
            if re.match(r'[a-z]+://', target):
                continue
            assert (doc.parent / target).exists(), f'{doc.name}: {target}'


def test_api_readme_layout_matches_repository():
    text = (ROOT / 'api' / 'README.md').read_text()
    for path in re.findall(r'`((?:app|tests)/[\w./-]+|requirements[\w.-]*|Dockerfile|pyproject\.toml)`', text):
        assert (ROOT / 'api' / path).exists(), path
    assert 'trailone_fastapi_bundle' not in text and '.env.example' not in text


def test_api_readme_lists_every_endpoint():
    text = (ROOT / 'api' / 'README.md').read_text()
    paths = TestClient(app).get('/openapi.json').json()['paths']
    for path, operations in paths.items():
        for method in operations:
            assert f'`{method.upper()} {path}`' in text, (method, path)


def test_root_readme_has_no_removed_components():
    text = (ROOT / 'README.md').read_text()
    for name in ('WaypointGenerator', 'GPXAnalyzer', 'DistanceCalculator', 'HealthStatus'):
        assert name not in text, name
