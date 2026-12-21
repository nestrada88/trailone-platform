"""S8: nginx sends security headers on every response, errors included, and hides its version."""

from __future__ import annotations

import re
from pathlib import Path

CONF = (Path(__file__).resolve().parents[2] / 'frontend' / 'nginx.conf').read_text()
SERVER = CONF[CONF.index('server {'):]
# A location block runs to its closing brace at 4-space indent (bodies may contain '}').
LOCATION = re.compile(r'location\s+[^{]+\{.*?\n    \}', re.DOTALL)
EXPECTED = {
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
    'Permissions-Policy': 'camera=(), geolocation=(), microphone=()',
    'Content-Security-Policy': (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
}


def server_level_headers() -> dict[str, str]:
    # Server-level directives only: a location with its own add_header would stop inheriting.
    top = LOCATION.sub('', SERVER)
    return dict(re.findall(r'add_header\s+(\S+)\s+"([^"]*)"\s+always;', top))


def test_security_headers_on_every_response():
    assert server_level_headers() == EXPECTED


def test_no_location_overrides_inherited_headers():
    blocks = LOCATION.findall(SERVER)
    assert len(blocks) == len(re.findall(r'^\s*location\s', SERVER, re.MULTILINE))
    for block in blocks:
        assert 'add_header' not in block, block


def test_server_version_hidden():
    assert re.search(r'^\s*server_tokens\s+off;', SERVER, re.MULTILINE)
