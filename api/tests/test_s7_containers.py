"""S7: the API container runs as an unprivileged user; both containers declare
health checks; the frontend starts once the API is healthy."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def instructions(dockerfile: Path) -> list[tuple[str, str]]:
    text = re.sub(r'\\\n\s*', ' ', dockerfile.read_text())  # join continuation lines
    return [
        (line.split(None, 1)[0].upper(), line.split(None, 1)[1] if ' ' in line.strip() else '')
        for line in (raw.strip() for raw in text.splitlines())
        if line and not line.startswith('#')
    ]


def test_api_runs_as_unprivileged_user_before_cmd():
    steps = instructions(ROOT / 'api' / 'Dockerfile')
    users = [i for i, (op, _) in enumerate(steps) if op == 'USER']
    cmd = max(i for i, (op, _) in enumerate(steps) if op == 'CMD')
    assert users, 'no USER instruction'
    user = steps[users[-1]][1].strip()
    assert users[-1] < cmd
    assert user not in ('root', '0', '0:0')


def test_health_checks_declared():
    api = dict(instructions(ROOT / 'api' / 'Dockerfile'))
    frontend_steps = instructions(ROOT / 'frontend' / 'Dockerfile')
    assert '/v1/gpx/health/live' in api['HEALTHCHECK']
    assert any(op == 'HEALTHCHECK' for op, _ in frontend_steps)


def test_frontend_waits_for_healthy_api():
    compose = (ROOT / 'docker-compose.yml').read_text()
    assert re.search(r'depends_on:\s*\n\s+api:\s*\n\s+condition:\s*service_healthy', compose)
