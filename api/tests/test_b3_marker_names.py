"""B3: marker names are unique and state the real distance for any step size.

Whole-km steps keep the KM001 format; fractional steps use as many decimals as the
step needs (0.5 -> KM000.5, 0.25 -> KM000.25, 2.5 -> KM002.5).
"""

from __future__ import annotations

import gpxpy.gpx
import pytest
from app.services.gpx_processing import generate_waypoints, marker_decimals, marker_label


def markers(step: float, n: int = 101) -> list[tuple[str, str]]:
    # n - 1 steps of about 110.6 m (geodesic at 12 deg N)
    points = [gpxpy.gpx.GPXTrackPoint(12 + i * 0.001, -86.0, elevation=100) for i in range(n)]
    return [
        (w.name, w.description)
        for w in generate_waypoints(points, 'ABC', step, distance_method='geodesic')
        if '_KM' in w.name
    ]


def test_whole_km_step_keeps_existing_format():
    found = markers(1)
    assert [n for n, _ in found] == [f'ABC_KM{i:03d}' for i in range(1, 12)]
    assert found[0][1] == '1 km Marker'


@pytest.mark.parametrize(
    'step, first_names, first_description',
    [
        (0.5, ['ABC_KM000.5', 'ABC_KM001.0', 'ABC_KM001.5'], '0.5 km Marker'),
        (0.25, ['ABC_KM000.25', 'ABC_KM000.50', 'ABC_KM000.75', 'ABC_KM001.00'], '0.25 km Marker'),
        (2.5, ['ABC_KM002.5', 'ABC_KM005.0', 'ABC_KM007.5', 'ABC_KM010.0'], '2.5 km Marker'),
        (0.1, ['ABC_KM000.1', 'ABC_KM000.2', 'ABC_KM000.3'], '0.1 km Marker'),
    ],
)
def test_fractional_steps_use_decimal_km(step, first_names, first_description):
    found = markers(step)
    assert [n for n, _ in found[: len(first_names)]] == first_names
    assert found[0][1] == first_description


@pytest.mark.parametrize('step', [0.1, 0.3, 0.5, 0.7, 0.75, 1.5, 2.5, 0.125])
def test_names_are_unique_and_match_k_times_step(step):
    found = markers(step, n=500)  # about 55 km
    names = [n for n, _ in found]
    assert len(names) == len(set(names))
    for k, (name, description) in enumerate(found, start=1):
        value = float(name.split('_KM')[1])
        assert value == pytest.approx(k * step, abs=1e-9), (name, k)
        assert float(description.split(' km')[0]) == pytest.approx(k * step, abs=1e-9)


@pytest.mark.parametrize(
    'step, k, text',
    [
        (0.0078125, 1, '0.007813'),  # to the even digit it would be 0.007812
        (0.0078125, 2, '0.015625'),
        (0.0078125, 3, '0.023438'),
        (0.0078125, 5, '0.039063'),
        (1.0078125, 1, '1.007813'),
        (0.0000085, 1, '0.000008'),  # no half: the number stored is just below 0.0000085
        (0.0078124, 1, '0.007812'),
        (0.0078126, 1, '0.007813'),
    ],
)
def test_an_exact_half_in_the_sixth_decimal_rounds_up(step, k, text):
    name, description = marker_label(k * step, marker_decimals(step), 'ABC')
    assert name == f'ABC_KM{text.zfill(10)}'
    assert description == f'{text} km Marker'


@pytest.mark.parametrize('step', [0.0078125, 0.0234375, 0.00390625, 0.0000015, 0.000001])
def test_names_stay_unique_when_the_step_needs_more_than_six_decimals(step):
    names = [marker_label(k * step, marker_decimals(step), 'ABC')[0] for k in range(1, 5001)]
    assert len(set(names)) == len(names)
