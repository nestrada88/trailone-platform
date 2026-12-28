"""E6: an upload is read as UTF-8 throughout, whatever encoding its XML declaration names."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import battery
import pytest
from fastapi.testclient import TestClient

from app.core.exceptions import GPXProcessingError
from app.main import app
from app.services.gpx_processing import count_points

CLIENT = TestClient(app, raise_server_exceptions=False)
CASES = ['encoding_label', 'gpx10_encoding_label']
# Labels that garbled the text, that made a valid file be refused, or that ended in HTTP 500.
LABELS = ['ISO-8859-1', 'ISO-8859-15', 'windows-1252', 'US-ASCII', 'utf8', 'UTF-16', 'Shift_JIS', 'GBK', 'no-such']
NOT_UTF8 = 'GPX payload must be valid UTF-8 text.'


def post(source: bytes, path: str = 'generate-waypoints'):
    data = {'trail_prefix': 'ENC', 'step_size': '0.1'} if path == 'generate-waypoints' else None
    return CLIENT.post(f'/v1/gpx/{path}', files={'file': ('t.gpx', source, 'application/gpx+xml')}, data=data)


def labelled(case: str, label: str | None) -> bytes:
    declaration = b'' if label is None else f'<?xml version="1.0" encoding="{label}"?>'.encode()
    source, count = re.subn(rb'^<\?xml[^>]*\?>', declaration, battery.CASES[case]())
    assert count == 1
    return source


def accented(content: bytes) -> list[str]:
    """Every text and attribute with a character outside ASCII, in document order."""
    values = [v for e in ET.fromstring(content).iter() for v in (*e.attrib.values(), e.text or '')]
    return [v for v in values if not v.isascii()]


@pytest.mark.parametrize('case', CASES)
@pytest.mark.parametrize('label', LABELS)
def test_a_wrong_label_changes_nothing(case, label):
    expected = post(labelled(case, 'UTF-8'))
    response = post(labelled(case, label))
    assert response.status_code == 200, response.text
    time = rb'(<metadata>.*?<time>)[^<]*'
    assert re.sub(time, rb'\1', response.content, flags=re.S) == re.sub(time, rb'\1', expected.content, flags=re.S)


@pytest.mark.parametrize('case', CASES)
def test_every_accented_text_of_the_source_is_exported(case):
    source = labelled(case, None)
    response = post(battery.CASES[case]())
    assert response.status_code == 200, response.text
    assert sorted(accented(source)) == sorted(v for v in accented(response.content) if 'Volc' in v)
    assert len(accented(source)) > 10


@pytest.mark.parametrize('case', CASES)
def test_a_byte_order_mark_with_a_wrong_label(case):
    response = post(b'\xef\xbb\xbf' + battery.CASES[case]())
    assert response.status_code == 200, response.text
    assert accented(response.content) == accented(post(battery.CASES[case]()).content)


@pytest.mark.parametrize('path', ['analyze', 'elevation', 'generate-waypoints'])
@pytest.mark.parametrize('label, codec', [
    ('ISO-8859-1', 'latin-1'), ('windows-1252', 'cp1252'), (None, 'latin-1'), ('UTF-8', 'latin-1'), ('UTF-16', 'utf-16'),
])
def test_a_file_in_another_encoding_is_refused_clearly(path, label, codec):
    declaration = '' if label is None else f'<?xml version="1.0" encoding="{label}"?>'
    source = declaration + battery.gpx([battery.meridian(3)]).decode().partition('?>')[2].replace(
        '<trk>', '<trk><name>Ca\u00f1\u00f3n</name>', 1)
    assert '\u00f1' in source
    response = post(source.encode(codec), path)
    assert (response.status_code, response.json()['detail']) == (400, NOT_UTF8)


def test_malformed_xml_is_still_named_as_such():
    with pytest.raises(GPXProcessingError, match='^Unable to parse GPX payload: '):
        count_points(battery.case_encoding_label()[:-9], 100)


@pytest.mark.parametrize('label', ['ISO-8859-1', 'Shift_JIS', 'UTF-16'])
def test_a_label_does_not_get_around_the_limits(label):
    source = labelled('encoding_label', label)
    assert count_points(source, 6) == 6
    with pytest.raises(GPXProcessingError, match='more than 5 points'):
        count_points(source, 5)
    with pytest.raises(GPXProcessingError, match='more than 20 XML elements'):
        count_points(source, 100, 20)
    with pytest.raises(GPXProcessingError, match='declares XML entities'):
        count_points(source.replace(b'?>', b'?><!DOCTYPE gpx [<!ENTITY a "b">]>', 1), 100)
