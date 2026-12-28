#!/usr/bin/env python3
"""Write real API inputs and outputs for the browser verification battery.

For each outlier case (api/tests/battery.py) it runs /analyze and /generate-waypoints
through the application itself and stores the source GPX, the analysis JSON, the
generated GPX and the generation headers in frontend/src/verify/__fixtures__/.
The frontend tests then run the Review checks on real server output.

Usage (from the repository root, with the API dependencies installed):
    python scripts/gen_verify_fixtures.py          # write
    python scripts/gen_verify_fixtures.py --check  # fail if the committed files are stale
The generated metadata <time> changes on every run and is ignored by --check.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'api'), str(ROOT / 'api' / 'tests')]

import battery  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

OUT = ROOT / 'frontend' / 'src' / 'verify' / '__fixtures__'

# (case, step_km, method)
RUNS = [
    ('two_points', '0.25', 'auto'),
    ('exact_multiple', None, 'geodesic'),  # step = total / 4: the last marker on the end point
    ('gaps', '1', 'haversine'),
    ('partial_elevation', '0.5', 'auto'),
    ('no_elevation', '0.5', 'auto'),
    ('duplicates', '0.3', 'geodesic'),
    ('high_precision', '0.05', 'auto'),
    ('antimeridian', '0.01', 'geodesic'),
    ('near_pole', '0.005', 'haversine'),
    ('times', '0.1', 'auto'),
    ('microsecond_times', '0.1', 'auto'),
    ('gpx10', '0.4', 'auto'),
    ('gpx10_fields', '0.1', 'auto'),
    ('gpx10_private', '0.1', 'auto'),
    ('gpx10_no_namespace', '0.1', 'auto'),
    ('gpx10_encoding_label', '0.1', 'auto'),
    ('empty_elements', '0.1', 'auto'),
    ('unusual_elements', '0.05', 'auto'),
    ('encoding_label', '0.05', 'auto'),
    ('rich', '0.05', 'auto'),
    ('source_waypoints', '0.25', 'auto'),
    ('shorter_than_step', '5', 'auto'),
    ('zero_length', '1', 'auto'),
    ('tied_extremes', '0.2', 'auto'),
    ('decimal_step', '0.1', 'haversine'),
    ('half_step', '0.0078125', 'auto'),  # names keep 6 decimals: every other one ends in an exact half
    ('small_numbers', '0.05', 'auto'),
    ('random_3', '0.37', 'haversine'),
    ('random_11', '0.123456', 'geodesic'),
]

CASES = dict(battery.CASES)
CASES['decimal_step'] = battery.case_exact_multiple
CASES['half_step'] = battery.case_two_points
CASES['random_3'] = lambda: battery.random_track(3)
CASES['random_11'] = lambda: battery.random_track(11)

METADATA_TIME = re.compile(r'(<metadata>.*?<time>)[^<]*(</time>)', re.S)


def build() -> dict[str, str]:
    client = TestClient(app)
    files: dict[str, str] = {}
    for name, step, method in RUNS:
        source = CASES[name]()
        analysis = client.post('/v1/gpx/analyze', files={'file': ('t.gpx', source, 'application/gpx+xml')})
        assert analysis.status_code == 200, (name, analysis.text)
        report = analysis.json()
        if step is None:
            step = repr(report['distance'][method]['total_distance_m'] / 1000 / 4)
        response = client.post(
            '/v1/gpx/generate-waypoints',
            files={'file': ('t.gpx', source, 'application/gpx+xml')},
            data={'trail_prefix': 'BAT', 'step_size': step, 'distance_method': method},
        )
        assert response.status_code == 200, (name, response.text)
        fixture = {
            'case': name,
            'prefix': 'BAT',
            'step_km': step,
            'method': method,
            'source': source.decode('utf-8'),
            'analysis': report,
            'output': response.content.decode('utf-8'),
            'headers': {
                'waypoints_generated': response.headers['X-Waypoints-Generated'],
                'total_distance_m': response.headers['X-Total-Distance-M'],
                'distance_method': response.headers['X-Distance-Method'],
            },
        }
        files[f'{name}.json'] = json.dumps(fixture, indent=1, ensure_ascii=False) + '\n'
    return files


def normalized(text: str) -> str:
    return METADATA_TIME.sub(r'\1-\2', text)


def main() -> int:
    files = build()
    if '--check' in sys.argv:
        stale = [n for n, t in files.items()
                 if not (OUT / n).exists() or normalized((OUT / n).read_text('utf-8')) != normalized(t)]
        extra = sorted({p.name for p in OUT.glob('*.json')} - set(files))
        for n in stale + extra:
            print(f'ERROR: fixture {n} is stale or unexpected', file=sys.stderr)
        if stale or extra:
            return 1
        print(f'PASS: {len(files)} verification fixtures are current')
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for n, t in files.items():
        (OUT / n).write_text(t, 'utf-8')
    print(f'Wrote {len(files)} fixtures to {OUT.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
