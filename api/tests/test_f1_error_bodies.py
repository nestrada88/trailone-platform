"""F1: nginx answers its own 413 and 429 with a JSON {"detail": ...} body, like the API."""

from __future__ import annotations

import json
import re
from pathlib import Path

CONF = (Path(__file__).resolve().parents[2] / 'frontend' / 'nginx.conf').read_text()


def named_location(name: str) -> str:
    match = re.search(rf'location\s+@{name}\s*\{{(.*?)\n    \}}', CONF, re.DOTALL)
    assert match, name
    return match.group(1)


def test_error_pages_route_to_json_locations():
    assert re.search(r'^\s*error_page\s+413\s+=\s+@request_too_large;', CONF, re.MULTILINE)
    assert re.search(r'^\s*error_page\s+429\s+=\s+@rate_limited;', CONF, re.MULTILINE)


def test_json_bodies():
    for name, status, detail in [
        ('request_too_large', 413, 'Request body exceeds the limit of 22020096 bytes.'),
        ('rate_limited', 429, 'Too many requests from this address. Wait a moment and try again.'),
    ]:
        block = named_location(name)
        assert 'default_type application/json;' in block
        match = re.search(rf"return\s+{status}\s+'([^']*)';", block)
        assert match, block
        assert json.loads(match.group(1)) == {'detail': detail}
        assert 'add_header' not in block  # keeps the server-level security headers
