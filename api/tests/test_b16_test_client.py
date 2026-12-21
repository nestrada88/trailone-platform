"""B16: the test client no longer triggers Starlette's httpx deprecation (it wants httpx2)."""

from __future__ import annotations

import subprocess
import sys

PROBE = (
    'import warnings\n'
    'with warnings.catch_warnings(record=True) as caught:\n'
    '    warnings.simplefilter("always")\n'
    '    import fastapi.testclient\n'
    'print("\\n".join(str(w.message) for w in caught if "httpx" in str(w.message)))\n'
)


def test_no_httpx_deprecation_on_testclient_import():
    result = subprocess.run([sys.executable, '-c', PROBE], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == ''
