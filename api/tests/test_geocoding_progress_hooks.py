"""Progress and stop hooks of apply_reverse_geocoding (used by the streaming mode)."""

from __future__ import annotations

from types import SimpleNamespace

from app.services.reverse_geocoding import GeocodingSummary, apply_reverse_geocoding


class FakeGeocoder:
    def __init__(self, unresolved_at=()):
        self.calls = 0
        self.unresolved_at = set(unresolved_at)

    def reverse(self, latitude, longitude):
        self.calls += 1
        return None if self.calls in self.unresolved_at else f'Place {self.calls}'


def waypoints(n):
    return [SimpleNamespace(latitude=12 + i * 0.01, longitude=-86.0, description=f'M{i}') for i in range(n)]


def test_progress_reports_each_attempt_against_the_planned_total():
    events = []
    summary = apply_reverse_geocoding(
        waypoints(5), FakeGeocoder(unresolved_at={2}), max_waypoints=3, time_budget_s=60,
        on_progress=lambda done, total, s: events.append((done, total, s)),
    )
    assert [(d, t) for d, t, _ in events] == [(1, 3), (2, 3), (3, 3)]  # capped at max_waypoints
    assert events[-1][2] == GeocodingSummary(resolved=2, unresolved=1, skipped=0)
    assert summary == GeocodingSummary(resolved=2, unresolved=1, skipped=2)


def test_stop_skips_the_rest_without_further_lookups():
    geocoder = FakeGeocoder()
    events = []
    summary = apply_reverse_geocoding(
        waypoints(6), geocoder, max_waypoints=200, time_budget_s=60,
        on_progress=lambda done, total, s: events.append(done),
        should_stop=lambda: geocoder.calls >= 2,
    )
    assert geocoder.calls == 2
    assert events == [1, 2]
    assert summary == GeocodingSummary(resolved=2, unresolved=0, skipped=4)


def test_without_hooks_behaviour_is_unchanged():
    items = waypoints(3)
    summary = apply_reverse_geocoding(items, FakeGeocoder(), max_waypoints=200, time_budget_s=60)
    assert summary == GeocodingSummary(resolved=3, unresolved=0, skipped=0)
    assert items[0].description == 'M0 \u2014 Place 1'
