"""W3: gpxpy always uses the standard-library XML parser, whatever else is installed."""

import xml.etree.ElementTree as ET

import gpxpy.parser

import app.services.gpx_processing  # noqa: F401  (applies the pin)


def test_gpxpy_uses_the_standard_library_parser():
    assert gpxpy.parser.mod_etree is ET
    assert gpxpy.parser.library() == 'STDLIB'

