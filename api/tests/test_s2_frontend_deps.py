"""S2: the frontend must not depend on Vite releases affected by GHSA-p4f5-76q4-ffq7
(network-exposed dev server permits remote code execution; fixed in 6.4.6)."""

from __future__ import annotations

import json
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / 'frontend' / 'package.json'


def lower_bound(spec: str) -> tuple[int, ...]:
    match = re.fullmatch(r'[\^~]?(\d+)\.(\d+)\.(\d+)', spec.strip())
    assert match, f'unexpected version range: {spec}'
    return tuple(int(part) for part in match.groups())


def test_vite_range_excludes_vulnerable_releases():
    spec = json.loads(PACKAGE.read_text())['devDependencies']['vite']
    assert lower_bound(spec) >= (6, 4, 6), spec
