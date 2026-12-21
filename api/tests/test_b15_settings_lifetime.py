"""B15 (closed as documented behavior): settings are read once per API process.

The reverse geocoder is built from them once as well, so it never disagrees with
the other settings; changing any TRAILONE_* value takes an API restart.
"""

from __future__ import annotations

from app.api import routes
from app.core.config import get_settings


def test_settings_are_read_once_per_process(monkeypatch):
    first = get_settings()
    monkeypatch.setenv('TRAILONE_MAX_POINTS', '7')
    monkeypatch.setenv('TRAILONE_REVERSE_GEOCODE_TIMEOUT_S', '3')
    assert get_settings() is first
    assert get_settings().max_points == first.max_points


def test_geocoder_is_built_once_from_those_settings(monkeypatch):
    monkeypatch.setattr(routes, '_geocoder', None)
    settings = get_settings()
    geocoder = routes.get_geocoder(settings)
    assert routes.get_geocoder(settings) is geocoder
