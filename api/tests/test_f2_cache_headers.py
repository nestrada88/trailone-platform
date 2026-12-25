"""F2: after an update the browser loads the new page, not the one it kept."""

from __future__ import annotations

import re
from pathlib import Path

CONF = (Path(__file__).resolve().parents[2] / 'frontend' / 'nginx.conf').read_text()


def location(path: str) -> str:
    match = re.search(rf'^    location {re.escape(path)} \{{\n(.*?)^    \}}', CONF, re.MULTILINE | re.DOTALL)
    assert match, f'location {path} is missing'
    return match[1]


def test_page_is_checked_on_every_visit():
    assert re.search(r'^\s*expires\s+-1;', location('/'), re.MULTILINE)  # Cache-Control: no-cache


def test_hashed_files_are_kept_and_a_missing_one_is_not_the_page():
    block = location('/assets/')
    assert re.search(r'^\s*expires\s+1y;', block, re.MULTILINE)
    assert re.search(r'^\s*try_files\s+\$uri\s+=404;', block, re.MULTILINE)


def test_api_answers_get_no_expiry():
    assert 'expires' not in location('/v1/')
