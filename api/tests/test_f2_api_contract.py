"""F2: /distance and /generate-waypoints refuse fields they do not know, and the API documentation describes the
responses the endpoints really give."""

from __future__ import annotations

import pytest
from app.api import routes
from app.core.config import get_settings
from app.main import app
from app.models.schemas import AnalyzeResponse
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"/><trkpt lat="12.01" lon="-86"/></trkseg></trk></gpx>'
)
FORM = {'trail_prefix': 'ABC', 'step_size': '1'}
FILE_ENDPOINTS = ['analyze', 'elevation', 'generate-waypoints']


def operation(name: str) -> dict:
    return app.openapi()['paths'][f'/v1/gpx/{name}']['post']


def post(name: str, content: bytes = GPX, headers=None, **form):
    client = TestClient(app, raise_server_exceptions=False)
    return client.post(f'/v1/gpx/{name}', files={'file': ('t.gpx', content)}, data={**FORM, **form}, headers=headers)


@pytest.mark.parametrize('location, field', [
    ('point2', 'elev'), ('point1', 'Elevation'), (None, 'distance_metod'), (None, 'dataset'),
])
def test_distance_refuses_unknown_fields(location, field):
    body = {'point1': {'latitude': 1, 'longitude': 1, 'elevation': 0}, 'point2': {'latitude': 1, 'longitude': 1}}
    client = TestClient(app)
    assert client.post('/v1/gpx/distance', json=body).status_code == 200
    (body[location] if location else body)[field] = 100
    response = client.post('/v1/gpx/distance', json=body)
    assert response.status_code == 422
    [problem] = response.json()['detail']
    assert problem['loc'] == ['body', *([location] if location else []), field]
    assert problem['type'] == 'extra_forbidden'


@pytest.mark.parametrize('headers', [None, {'Accept': 'application/x-ndjson'}], ids=['plain', 'stream'])
def test_generate_refuses_unknown_fields(headers):
    every_field = {'distance_method': 'haversine', 'reverse_geocode': 'false'}
    assert post('generate-waypoints', headers=headers, **every_field).status_code == 200
    response = post('generate-waypoints', headers=headers, distance_metod='haversine', Step_size='2')
    assert response.status_code == 422
    assert response.json()['detail'] == [
        {'type': 'extra_forbidden', 'loc': ['body', name], 'msg': 'Extra inputs are not permitted', 'input': value}
        for name, value in (('distance_metod', 'haversine'), ('Step_size', '2'))
    ]


def test_generate_names_a_misspelled_required_field_and_an_extra_file():
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', GPX), 'file2': ('u.gpx', GPX)},
        data={'trail_prefx': 'ABC', 'step_size': '1'},
    )
    assert response.status_code == 422
    assert {problem['loc'][-1] for problem in response.json()['detail']} == {'trail_prefx', 'file2'}
    assert 'trkpt' not in response.text


def test_generate_still_reports_missing_fields():
    response = TestClient(app).post('/v1/gpx/generate-waypoints')
    assert response.status_code == 422
    assert {problem['loc'][-1] for problem in response.json()['detail']} == {'file', 'trail_prefix', 'step_size'}


def test_documented_statuses():
    files = {'200', '400', '413', '422', '500', '503'}
    assert set(operation('analyze')['responses']) == files
    assert set(operation('elevation')['responses']) == files
    assert set(operation('generate-waypoints')['responses']) == files | {'429'}
    assert set(operation('distance')['responses']) == {'200', '413', '422', '500'}


def test_errors_are_documented_with_a_text_detail():
    for name in [*FILE_ENDPOINTS, 'distance']:
        for status, response in operation(name)['responses'].items():
            if status not in ('200', '422'):
                assert list(response['content']) == ['application/json'], (name, status)
                schema = response['content']['application/json']['schema']
                assert schema['properties'] == {'detail': {'type': 'string'}}
            assert ('Retry-After' in response.get('headers', {})) == (status in ('429', '503'))


def test_generate_answers_the_documented_types_and_headers():
    documented = operation('generate-waypoints')['responses']['200']
    assert list(documented['content']) == ['application/gpx+xml', 'application/x-ndjson']
    plain = post('generate-waypoints')
    assert plain.headers['content-type'] == 'application/gpx+xml'
    stream = post('generate-waypoints', headers={'Accept': 'application/x-ndjson'})
    assert stream.headers['content-type'].startswith('application/x-ndjson')
    own = {name for name in plain.headers if name.startswith('x-')} | {'content-disposition'}
    assert own <= {name.lower() for name in documented['headers']}


def test_real_errors_match_the_documentation(monkeypatch):
    def fails(*args, **kwargs):
        raise RuntimeError

    class Busy:
        def acquire(self, **kwargs):
            return False

    answers = {
        400: post('generate-waypoints', b'<gpx/>'),
        413: post('generate-waypoints', b' ' * (get_settings().max_request_body_bytes + 1)),
    }
    with monkeypatch.context() as patch:
        patch.setattr(routes, 'analyze_gpx', fails)
        answers[500] = post('generate-waypoints')
    with monkeypatch.context() as patch:
        patch.setattr(routes, 'get_parse_slots', lambda settings: Busy())
        answers[503] = post('generate-waypoints')
    with monkeypatch.context() as patch:
        patch.setattr(routes, 'get_geocode_slots', lambda settings: Busy())
        answers[429] = post('generate-waypoints', reverse_geocode='true')
    for status, response in answers.items():
        assert response.status_code == status
        assert list(response.json()) == ['detail'] and isinstance(response.json()['detail'], str)
        assert ('retry-after' in response.headers) == (status in (429, 503))


def test_analyze_has_no_field_it_never_fills():
    assert 'waypoints_generated' not in AnalyzeResponse.model_fields
    assert 'waypoints_generated' not in post('analyze').json()
