"""B14: the Vite dev server proxies /v1 to the API, as nginx does in production."""

from __future__ import annotations

import re
from pathlib import Path

CONFIG = (Path(__file__).resolve().parents[2] / 'frontend' / 'vite.config.ts').read_text()


def test_dev_server_proxies_api_path():
    assert re.search(r'proxy:\s*\{\s*"/v1":\s*\{', CONFIG)
    assert 'VITE_API_PROXY_TARGET' in CONFIG
    assert '"http://127.0.0.1:8000"' in CONFIG
