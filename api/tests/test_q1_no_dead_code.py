"""Q1: no unused components, client functions, schemas, settings or call forms."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from app.core.config import Settings
from app.models import schemas
from app.services.gpx_processing import create_waypoint

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / 'api' / 'app'
SRC = ROOT / 'frontend' / 'src'


def text_of(paths) -> str:
    return '\n'.join(p.read_text() for p in paths)


def test_every_frontend_component_is_imported():
    sources = list(SRC.rglob('*.tsx')) + list(SRC.rglob('*.ts'))
    for component in (SRC / 'components').glob('*.tsx'):
        if component.name.endswith('.test.tsx'):
            continue  # test files are run by vitest, not imported
        others = text_of(p for p in sources if p != component)
        assert re.search(rf'from\s+"[./]+(components/)?{component.stem}"', others), component.name


def test_every_client_export_is_used():
    client = SRC / 'api' / 'client.ts'
    exports = re.findall(r'export (?:async )?(?:function|interface|type|const) (\w+)', client.read_text())
    others = text_of(p for p in list(SRC.rglob('*.ts*')) if p != client)
    client_text = client.read_text()
    for name in exports:
        used_elsewhere = re.search(rf'\b{name}\b', others)
        used_inside = len(re.findall(rf'\b{name}\b', client_text)) > 1
        assert used_elsewhere or used_inside, name


def test_every_schema_class_is_used():
    app_code = text_of(p for p in APP.rglob('*.py') if p.name != 'schemas.py')
    schema_text = (APP / 'models' / 'schemas.py').read_text()
    for name, obj in vars(schemas).items():
        if inspect.isclass(obj) and obj.__module__ == schemas.__name__:
            used_in_app = re.search(rf'\b{name}\b', app_code)
            used_by_schema = len(re.findall(rf'\b{name}\b', schema_text)) > 1
            assert used_in_app or used_by_schema, name


def test_every_setting_is_read():
    app_code = text_of(p for p in APP.rglob('*.py') if p.name != 'config.py')
    for field in Settings.model_fields:
        assert re.search(rf'\.{field}\b', app_code), field


def test_create_waypoint_has_one_call_form():
    assert list(inspect.signature(create_waypoint).parameters) == [
        'latitude', 'longitude', 'elevation', 'name', 'description'
    ]
