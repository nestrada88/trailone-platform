"""N3: oversized point counts are refused before the full parse, and parsing is
limited to TRAILONE_MAX_CONCURRENT_PARSES requests at a time per process."""

from __future__ import annotations

import threading

import pytest
from app.api import routes
from app.core.config import get_settings
from app.core.exceptions import GPXProcessingError
from app.main import app
from app.services import gpx_processing
from app.services.gpx_processing import count_points
from fastapi.testclient import TestClient

NS = 'http://www.topografix.com/GPX/1/1'


def gpx(points: int, extra: str = '') -> bytes:
    body = ''.join(f'<trkpt lat="{12 + i * 1e-5:.6f}" lon="-86"/>' for i in range(points))
    return f'<gpx version="1.1" creator="t" xmlns="{NS}">{extra}<trk><trkseg>{body}</trkseg></trk></gpx>'.encode()


def test_count_is_exact_and_namespace_aware():
    assert count_points(gpx(5), 100) == 5
    # Comments, CDATA and other elements named like trkpt are not track points.
    assert count_points(gpx(5, '<!-- <trkpt lat="1" lon="1"/> --><desc><![CDATA[<trkpt/>]]></desc>'), 100) == 5
    prefixed = (
        f'<g:gpx version="1.1" creator="t" xmlns:g="{NS}"><g:trk><g:trkseg>'
        '<g:trkpt lat="1" lon="1"/><g:trkpt lat="1.1" lon="1"/></g:trkseg></g:trk></g:gpx>'
    ).encode()
    assert count_points(prefixed, 100) == 2
    gpx10 = b'<gpx version="1.0" xmlns="http://www.topografix.com/GPX/1/0"><trk><trkseg><trkpt lat="1" lon="1"/></trkseg></trk></gpx>'
    assert count_points(gpx10, 100) == 1
    assert count_points(b'<gpx><trk><trkseg><trkpt lat="1" lon="1"/></trkseg></trk></gpx>', 100) == 1


def test_elements_of_every_kind_are_limited():
    base = 3 + 5  # gpx, trk, trkseg and the points
    for extra in ('<rte/>', '<link href="a"/>', '<extensions><a><b/></a></extensions>'):
        size = base + extra.count('<') - extra.count('</')
        assert count_points(gpx(5, extra), 100, size) == 5
        with pytest.raises(GPXProcessingError, match=f'more than {size - 1} XML elements'):
            count_points(gpx(5, extra), 100, size - 1)


@pytest.mark.parametrize('path', ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints'])
def test_too_many_elements_never_reach_the_full_parse(monkeypatch, path):
    def full_parse_must_not_run(*args, **kwargs):
        raise AssertionError('full parse ran for an oversized file')

    monkeypatch.setattr(gpx_processing, 'parse_gpx_bytes', full_parse_must_not_run)
    limit = get_settings().max_elements
    assert limit == 1_000_000
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    response = TestClient(app).post(path, files={'file': ('t.gpx', gpx(2, '<rte/>' * limit))}, data=data)
    assert response.status_code == 400
    assert response.json() == {
        'detail': f'GPX file contains more than {limit} XML elements. Maximum allowed is {limit}.'
    }


def test_a_recording_with_sensors_on_every_point_fits():
    """The densest usual recording that fits in the 20 MiB upload stays under the limit."""
    point = (
        '<trkpt lat="12.12345" lon="-86.12345"><ele>12.3</ele><time>2026-01-01T00:00:00Z</time><extensions>'
        '<ns3:TrackPointExtension><ns3:atemp>21</ns3:atemp><ns3:hr>120</ns3:hr><ns3:cad>60</ns3:cad>'
        '</ns3:TrackPointExtension></extensions></trkpt>'
    )
    points = get_settings().max_upload_size_bytes // len(point)
    assert points * point.count('</') < 0.8 * get_settings().max_elements


def test_count_stops_at_the_limit():
    with pytest.raises(GPXProcessingError, match='more than 10 points. Maximum allowed is 10.'):
        count_points(gpx(11), 10)
    assert count_points(gpx(10), 10) == 10


def test_malformed_xml_is_a_parse_error():
    with pytest.raises(GPXProcessingError, match='^Unable to parse GPX payload'):
        count_points(b'<gpx><trk', 10)


def test_waypoints_and_route_points_count_too():
    extra = '<wpt lat="1" lon="1"/><rte><rtept lat="1" lon="1"/><rtept lat="2" lon="1"/></rte>'
    assert count_points(gpx(5, extra), 100) == 8
    with pytest.raises(GPXProcessingError, match='more than 7 points'):
        count_points(gpx(5, extra), 7)


@pytest.mark.parametrize('path', ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints'])
def test_over_limit_never_reaches_the_full_parse(monkeypatch, path):
    def full_parse_must_not_run(*args, **kwargs):
        raise AssertionError('full parse ran for an oversized file')

    monkeypatch.setattr(gpx_processing, 'parse_gpx_bytes', full_parse_must_not_run)
    limit = get_settings().max_points
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    response = TestClient(app).post(path, files={'file': ('t.gpx', gpx(limit + 1))}, data=data)
    assert response.status_code == 400
    assert response.json() == {
        'detail': f'GPX file contains more than {limit} points. Maximum allowed is {limit}.'
    }


def test_default_parse_concurrency():
    settings = get_settings()
    assert settings.max_concurrent_parses == 2
    assert settings.parse_wait_timeout_s == 30


def test_third_concurrent_parse_waits_then_gets_503(monkeypatch):
    release = threading.Event()
    entered = threading.Semaphore(0)
    real = gpx_processing.analyze_gpx

    def slow_analyze(*args, **kwargs):
        entered.release()
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(routes, 'analyze_gpx', slow_analyze)
    monkeypatch.setattr(routes, '_parse_slots', threading.BoundedSemaphore(2))
    monkeypatch.setattr(get_settings(), 'parse_wait_timeout_s', 0.3)
    client = TestClient(app)
    results = []
    workers = [
        threading.Thread(target=lambda: results.append(client.post('/v1/gpx/analyze', files={'file': ('t.gpx', gpx(3))})))
        for _ in range(2)
    ]
    for worker in workers:
        worker.start()
    try:
        assert entered.acquire(timeout=10) and entered.acquire(timeout=10)  # both slots busy
        busy = client.post('/v1/gpx/analyze', files={'file': ('t.gpx', gpx(3))})
        assert busy.status_code == 503
        assert busy.headers['Retry-After'] == '10'
        assert busy.json() == {'detail': 'The server is busy processing other GPX files. Try again shortly.'}
    finally:
        release.set()
        for worker in workers:
            worker.join(10)
    assert [r.status_code for r in results] == [200, 200]
    assert client.post('/v1/gpx/analyze', files={'file': ('t.gpx', gpx(3))}).status_code == 200  # slots released
