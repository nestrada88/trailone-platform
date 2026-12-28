
from __future__ import annotations

import copy
import decimal
import io
import itertools
import math
import re
import tempfile
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timezone
from pathlib import Path
from typing import Iterable, NamedTuple, Optional, Sequence
from xml.sax.saxutils import escape
from xml.parsers import expat

import gpxpy
import gpxpy.gpx
import gpxpy.gpxfield
import gpxpy.parser
import gpxpy.utils
from geographiclib.geodesic import Geodesic
from geopy.distance import geodesic

# gpxpy picks lxml whenever it is importable, so the parser (and its behaviour on
# comments, namespaces and malformed input) would depend on what else is installed.
# The API is built and tested with the standard library: pin it.
gpxpy.parser.mod_etree = ET


def _number_text(value) -> str:
    """A number as GPX text: every digit of the float, never an exponent.

    gpxpy cuts a number that Python prints with an exponent (below 0.0001) to 10
    decimals, so a point within 11 m of the equator or of Greenwich moved slightly and
    the browser checks blocked the export.
    """
    text = str(value)
    if isinstance(value, float) and 'e' in text:
        return format(decimal.Decimal(text), 'f')
    return text


gpxpy.utils.make_str = _number_text  # gpxpy writes every number and attribute with it

from app.core.exceptions import GPXProcessingError


class _PointTime(gpxpy.gpxfield.TimeConverter):
    """Refuse a point time that cannot be read, where gpxpy drops it without a word.

    Surrounding whitespace is allowed (xsd:dateTime collapses it). A time whose UTC value
    is outside the years 1 to 9999 is refused too: it cannot be reported or compared.
    An empty <time> holds nothing to lose and stays "no time".
    """

    def from_string(self, string: str) -> datetime | None:
        text = string.strip()
        if not text:
            return None
        try:
            value = gpxpy.gpxfield.parse_time(text)
            _utc_iso(value)
        except Exception as exc:  # gpxpy and datetime raise several types
            raise ValueError('expected a date and time such as 2026-01-31T08:30:00Z') from exc
        return value


# Only the points' fields: the metadata time is replaced on export, so it is not checked.
for _point_class in (gpxpy.gpx.GPXWaypoint, gpxpy.gpx.GPXRoutePoint, gpxpy.gpx.GPXTrackPoint):
    for _field in (*_point_class.gpx_10_fields, *_point_class.gpx_11_fields):
        if getattr(_field, 'type_converter', None) is gpxpy.gpxfield.TIME_TYPE:
            _field.type_converter = _PointTime()

EARTH_RADIUS_M = 6_371_000
AUTO_METHOD_THRESHOLD = 50_000


MIN_ELEVATION_M = -1000
MAX_ELEVATION_M = 9000


class _PlainNumber:
    """A gpxpy number converter that refuses what only Python reads as a number.

    float() and int() accept digit separators ('1_0' is 10) and the digits of every
    script; GPX numbers are ASCII digits, so such a value is an error in the file.
    """

    def __init__(self, converter) -> None:
        self._converter = converter
        self.to_string = converter.to_string

    def from_string(self, string: str) -> float | int:
        text = string.strip()
        if '_' in text or not text.isascii():
            raise ValueError(f'not a number: {text!r}')
        return self._converter.from_string(text)


for _numbered_class in (
    gpxpy.gpx.GPXWaypoint, gpxpy.gpx.GPXRoutePoint, gpxpy.gpx.GPXTrackPoint,
    gpxpy.gpx.GPXRoute, gpxpy.gpx.GPXTrack,
):
    for _field in (*_numbered_class.gpx_10_fields, *_numbered_class.gpx_11_fields):
        if getattr(_field, 'type_converter', None) in (gpxpy.gpxfield.FLOAT_TYPE, gpxpy.gpxfield.INT_TYPE):
            _field.type_converter = _PlainNumber(_field.type_converter)


class _LinkAddress(gpxpy.gpxfield.GPXField):
    """A link's href: '' for a <link> without an address, None only where there is no <link>.

    gpxpy gives None for both, so a link with neither address nor text was lost.
    """

    def from_xml(self, node, version: str) -> str | None:
        # Without a <link>, gpxpy passes the element that could have held one.
        return (node.get('href') or '') if node is not None and node.tag == 'link' else None


class _Email(NamedTuple):
    """The two attributes of a GPX 1.1 <email>; '' for one the file does not have."""

    id: str
    domain: str


class _AuthorEmail(gpxpy.gpxfield.GPXEmailField):
    """The author's email with its two parts kept apart.

    gpxpy joins them with '@': it writes "None" for a missing part, and splits an id that
    holds an '@' in the wrong place. Both attributes are always written, because GPX 1.1
    requires them, and escaped, which gpxpy does not do.
    """

    def from_xml(self, node, version: str) -> _Email | None:
        email = node.find(self.tag)
        return None if email is None else _Email(email.get('id') or '', email.get('domain') or '')

    def to_xml(self, value, version: str, nsmap=None, prettyprint: bool = True, indent: str = '') -> str:
        if not value:
            return ''
        if not isinstance(value, _Email):  # GPX 1.0 text; without an '@' the domain is unknown
            name, at, domain = value.partition('@')
            value = _Email(name, domain if at else 'unknown')
        name, domain = (escape(part, {'"': '&quot;'}) for part in value)
        return f'\n{indent}<{self.tag} id="{name}" domain="{domain}" />'


for _linked_class in (
    gpxpy.gpx.GPX, gpxpy.gpx.GPXWaypoint, gpxpy.gpx.GPXRoutePoint, gpxpy.gpx.GPXTrackPoint,
    gpxpy.gpx.GPXRoute, gpxpy.gpx.GPXTrack,
):
    for _index, _field in enumerate(_linked_class.gpx_11_fields):
        if getattr(_field, 'attribute', None) == 'href':
            _linked_class.gpx_11_fields[_index] = _LinkAddress(_field.name, attribute='href')
        elif isinstance(_field, gpxpy.gpxfield.GPXEmailField):
            _linked_class.gpx_11_fields[_index] = _AuthorEmail(_field.name, _field.tag)


def require_gpx_extension(filename: str | None) -> None:
    """Same rule for every file endpoint; a missing name is not checked."""
    if filename and not filename.lower().endswith('.gpx'):
        raise GPXProcessingError("Uploaded file must use the '.gpx' extension.")


def validate_request_inputs(gpx, filename: str, trail_prefix: str, step_size: float) -> None:
    if not isinstance(trail_prefix, str) or not re.fullmatch(r'[A-Z]{3,6}', trail_prefix):
        raise GPXProcessingError(
            'Trail prefix must contain 3-6 uppercase letters (example: HIK, LCST).'
        )

    if not isinstance(step_size, (int, float)):
        raise GPXProcessingError('Step size must be numeric.')
    if not math.isfinite(step_size):  # NaN passes every comparison below
        raise GPXProcessingError('Step size must be a finite number.')
    if step_size <= 0:
        raise GPXProcessingError('Step size must be greater than zero.')
    if step_size > 100:
        raise GPXProcessingError('Step size is unrealistically large (>100 km).')

    require_gpx_extension(filename)

    if not gpx.tracks:
        raise GPXProcessingError('GPX file contains no <trk> elements.')

    segments = [segment for track in gpx.tracks for segment in track.segments]
    if not segments:
        raise GPXProcessingError('GPX track contains no <trkseg> elements.')
    if not any(segment.points for segment in segments):
        raise GPXProcessingError('GPX segment contains no <trkpt> elements.')
    # Point counts, coordinates and elevations are checked by parse_gpx_file(strict=True).


# Uploads are read as UTF-8 everywhere, whatever encoding their XML declaration names, as
# the browser checks do. A reading that followed a wrong label would garble accented text.
_NOT_UTF8 = 'GPX payload must be valid UTF-8 text.'
_COUNT_CHUNK_BYTES = 1024 * 1024
_POINT_TAGS = frozenset(('trkpt', 'wpt', 'rtept'))


class _TooManyPoints(Exception):
    pass


class _TooManyElements(Exception):
    pass


class _EntityDeclared(Exception):
    pass


def count_points(content: bytes, max_points: int, max_elements: int = 1_000_000) -> int:
    """Count track points, waypoints and route points with a streaming expat pass,
    before the full parse.

    The full gpxpy parse holds every point in memory (about 35x the file size for
    minimal points), and the point limit can only be checked after it. This pass
    keeps memory constant, counts only real elements in any namespace or
    prefix (not text in comments or CDATA), and stops as soon as the limit is passed.

    ``max_elements`` limits the elements of every kind, because each one takes memory
    too: 20 MiB can hold millions of empty routes, links or extension elements.

    A file that declares XML entities is refused: each reference repeats the declared
    text, so a file within every limit could expand to a hundred times its size. GPX
    declares none; the five built into XML (such as &amp;) and character references need
    no declaration.

    The bytes are read as UTF-8 like in the full parse, so both see the same elements.
    """
    count = 0
    elements = 0

    def start(name, _attributes):
        nonlocal count, elements
        elements += 1
        if elements > max_elements:
            raise _TooManyElements
        if name.rpartition(' ')[2] in _POINT_TAGS:
            count += 1
            if count > max_points:
                raise _TooManyPoints

    def entity_declared(*_declaration):
        raise _EntityDeclared

    parser = expat.ParserCreate('utf-8', namespace_separator=' ')
    parser.StartElementHandler = start
    parser.EntityDeclHandler = entity_declared
    try:
        for offset in range(0, len(content), _COUNT_CHUNK_BYTES):
            parser.Parse(content[offset:offset + _COUNT_CHUNK_BYTES], False)
        parser.Parse(b'', True)
    except _TooManyPoints:
        raise GPXProcessingError(
            f'GPX file contains more than {max_points} points. Maximum allowed is {max_points}.'
        ) from None
    except _TooManyElements:
        raise GPXProcessingError(
            f'GPX file contains more than {max_elements} XML elements. Maximum allowed is {max_elements}.'
        ) from None
    except _EntityDeclared:
        raise GPXProcessingError('GPX file declares XML entities (<!ENTITY>), which are not accepted.') from None
    except expat.ExpatError as exc:
        try:
            content.decode('utf-8')
        except UnicodeDecodeError:
            raise GPXProcessingError(_NOT_UTF8) from exc
        raise GPXProcessingError(f'Unable to parse GPX payload: {exc}') from exc
    return count


class SourceGPX(gpxpy.gpx.GPX):
    """The parsed file, plus the links gpxpy cannot hold (it keeps one per element)."""

    # (kind, index in document order) -> every <link>, for elements with more than one
    source_links: dict[tuple[str, int], list[ET.Element]]


def parse_gpx_bytes(content: bytes):
    try:
        text = content.decode('utf-8')
        parser = gpxpy.parser.GPXParser(text)
        parser.gpx = SourceGPX()
        gpx = parser.parse(_missing_version(text))
    except UnicodeDecodeError as exc:
        raise GPXProcessingError(_NOT_UTF8) from exc
    except Exception as exc:
        raise GPXProcessingError(f'Unable to parse GPX payload: {exc}') from exc
    if gpx.version == '1.0':
        carry_gpx10_fields(gpx, text)
        gpx.source_links = {}
    else:
        gpx.source_links = read_repeated_links(gpx, text)
        read_unqualified_extensions(gpx, text)
    return gpx


GPX11_NS = 'http://www.topografix.com/GPX/1/1'
# Elements that may hold <link>, and the elements each may be a child of.
_LINK_PARENTS = {
    'metadata': ('gpx',), 'wpt': ('gpx',), 'rte': ('gpx',), 'trk': ('gpx',),
    'rtept': ('rte',), 'trkpt': ('trkseg',),
}
# What the GPX 1.1 schema puts before <link>.
_BEFORE_LINK = {
    'metadata': ('name', 'desc', 'author', 'copyright'),
    'rte': ('name', 'cmt', 'desc', 'src'),
    'trk': ('name', 'cmt', 'desc', 'src'),
}
_POINT_BEFORE_LINK = ('ele', 'time', 'magvar', 'geoidheight', 'name', 'cmt', 'desc', 'src')


def _missing_version(text: str) -> str | None:
    """'1.1' for a file in the GPX 1.1 namespace without a version attribute, else None.

    gpxpy reads such a file as GPX 1.0 and drops its links and extensions.
    """
    root = next(ET.iterparse(io.StringIO(text), events=('start',)))[1]
    return '1.1' if root.get('version') is None and _local(root.tag)[0] == GPX11_NS else None


def _gpx_objects(gpx) -> dict[str, list]:
    """gpxpy objects by element name, in document order (the order to_xml writes them)."""
    segments = [segment for track in gpx.tracks for segment in track.segments]
    return {
        'metadata': [gpx],
        'wpt': list(gpx.waypoints),
        'rte': list(gpx.routes),
        'rtept': [point for route in gpx.routes for point in route.points],
        'trk': list(gpx.tracks),
        'trkseg': segments,
        'trkpt': [point for segment in segments for point in segment.points],
    }


def read_repeated_links(gpx, text: str) -> dict[tuple[str, int], list[ET.Element]]:
    """Every <link> of the elements that have more than one, as GPX 1.1 elements.

    GPX 1.1 allows any number of links; gpxpy keeps the first and drops the rest.
    The file is streamed once; point elements are cleared as they are read.
    """
    if 'link' not in text:
        return {}
    found: dict[tuple[str, int], list[ET.Element]] = {}
    counts = dict.fromkeys(_LINK_PARENTS, 0)
    stack: list[str] = []
    root_ns = None
    for event, item in ET.iterparse(io.StringIO(text), events=('start', 'end')):
        ns, name = _local(item.tag)
        if event == 'start':
            if root_ns is None:
                root_ns = ns
            stack.append(name if ns == root_ns else '')
            continue
        kind = stack.pop()
        if kind not in _LINK_PARENTS or not stack or stack[-1] not in _LINK_PARENTS[kind]:
            continue
        if kind == 'metadata' and counts[kind]:
            continue  # only one is allowed; gpxpy reads the first
        links = [child for child in item if _local(child.tag) == (root_ns, 'link')]
        if len(links) > 1:
            found[kind, counts[kind]] = [_gpx11_link(link) for link in links]
        counts[kind] += 1
        if kind in ('wpt', 'rtept', 'trkpt'):
            item.clear()
    if found:
        objects = _gpx_objects(gpx)
        for kind, count in counts.items():
            if kind != 'metadata' and count != len(objects[kind]):
                raise GPXProcessingError(
                    f'GPX <{kind}> elements could not be matched to keep their links '
                    f'({count} in the file, {len(objects[kind])} parsed).'
                )
    return found


# Where each element that may hold <extensions> stands.
_EXTENSION_PATHS = {
    'gpx': (), 'metadata': ('gpx',), 'wpt': ('gpx',), 'rte': ('gpx',), 'trk': ('gpx',),
    'rtept': ('gpx', 'rte'), 'trkseg': ('gpx', 'trk'), 'trkpt': ('gpx', 'trk', 'trkseg'),
}
_NO_DEFAULT_NAMESPACE = re.compile(r"""\sxmlns\s*=\s*(?:""|'')""")


def read_unqualified_extensions(gpx, text: str) -> None:
    """Read the extensions again where some of their elements may have no namespace.

    gpxpy removes the file's default namespace before it parses, so an element in the GPX
    namespace and one in none look the same, and both were exported as GPX elements. Only
    a file that writes xmlns="", or whose root has no namespace, can hold the second kind.
    The file is streamed once; point elements are cleared as they are read.
    """
    root_ns = _local(next(ET.iterparse(io.StringIO(text), events=('start',)))[1].tag)[0]
    if root_ns and not _NO_DEFAULT_NAMESPACE.search(text):
        return
    found: dict[str, list[list[ET.Element]]] = {kind: [] for kind in _EXTENSION_PATHS}
    stack: list[str] = []
    for event, item in ET.iterparse(io.StringIO(text), events=('start', 'end')):
        ns, name = _local(item.tag)
        if event == 'start':
            stack.append(name if ns == root_ns else '')
            continue
        kind = stack.pop()
        if _EXTENSION_PATHS.get(kind) != tuple(stack) or (kind == 'metadata' and found[kind]):
            continue  # not a GPX element there, or a second <metadata>: gpxpy reads the first
        # Like gpxpy, the first <extensions>, which may itself have no namespace.
        block = next((child for child in item if _local(child.tag) in ((root_ns, 'extensions'), ('', 'extensions'))), ())
        found[kind].append(list(block))
        if kind in ('wpt', 'rtept', 'trkpt'):
            item.clear()

    targets = {**_gpx_objects(gpx), 'gpx': [gpx]}
    for kind, blocks in found.items():
        if kind != 'metadata' and len(blocks) != len(targets[kind]):
            raise GPXProcessingError(
                f'GPX <{kind}> elements could not be matched to keep their extensions '
                f'({len(blocks)} in the file, {len(targets[kind])} parsed).'
            )
        for target, block in zip(targets[kind], blocks):  # noqa: B905 - metadata may be absent
            _keep_namespaces(block)
            setattr(target, 'metadata_extensions' if kind == 'metadata' else 'extensions', block)


def _keep_namespaces(elements: Iterable[ET.Element]) -> None:
    """Write xmlns="" on extension elements without a namespace, and the GPX one again inside them.

    ElementTree writes both kinds without a prefix, and the export's default namespace is
    GPX 1.1, so an element without a namespace would be read back as a GPX element.
    """
    pending = [(element, GPX11_NS) for element in elements]  # with the default namespace around it
    while pending:
        element, default = pending.pop()
        ns = _local(element.tag)[0]
        if ns in ('', GPX11_NS) and ns != default:
            element.set('xmlns', ns)
            default = ns
        pending.extend((child, default) for child in element)


def _gpx11_link(source: ET.Element) -> ET.Element:
    values = {_local(child.tag)[1]: child.text for child in source}
    return _make_link(source.get('href'), values.get('text'), values.get('type'))


def _make_link(href, text, link_type) -> ET.Element:
    link = ET.Element(f'{{{GPX11_NS}}}link', {'href': href or ''})
    for tag, value in (('text', text), ('type', link_type)):
        if value and value.strip():
            ET.SubElement(link, f'{{{GPX11_NS}}}{tag}').text = value.strip()
    link.tail = '\n'
    return link


def _has_link(*values: str | None) -> bool:
    """An empty address still is a link (see _LinkAddress)."""
    return any(value is not None for value in values)


def serialize_source(gpx) -> ET.Element:
    """The source as a GPX 1.1 tree, with every link and extension.

    gpxpy writes links, extensions and attributes without escaping, so one '&' in a
    link address, an extension or the copyright holder made the whole export fail, and
    it holds one link per element. Links and extensions are therefore left out of its
    output and added to the tree directly; the text attributes are escaped first.
    """
    objects = _gpx_objects(gpx)
    source_links = getattr(gpx, 'source_links', {})
    saved: list[tuple] = []  # (object, attribute, value) to put back afterwards
    links: dict[tuple[str, int], list[ET.Element]] = {}
    extensions: dict[tuple[str, int], list[ET.Element]] = {}

    def take(target, *names) -> list:
        values = [getattr(target, name) for name in names]
        saved.extend((target, name, value) for name, value in zip(names, values, strict=True))
        for name, value in zip(names, values, strict=True):
            setattr(target, name, [] if isinstance(value, list) else None)
        return values

    try:
        author_link = take(gpx, 'author_link', 'author_link_text', 'author_link_type')
        for name in ('creator', 'copyright_author'):
            value = take(gpx, name)[0]
            setattr(gpx, name, escape(value, {'"': '&quot;'}) if value else value)
        root_extensions, extensions['metadata', 0] = take(gpx, 'extensions', 'metadata_extensions')
        for kind, targets in objects.items():
            for index, target in enumerate(targets):
                if kind != 'metadata' and target.extensions:
                    extensions[kind, index] = take(target, 'extensions')[0]
                if kind != 'trkseg' and _has_link(target.link, target.link_text, target.link_type):
                    links[kind, index] = [_make_link(*take(target, 'link', 'link_text', 'link_type'))]
        links.update(source_links)
        root = ET.fromstring(gpx.to_xml(version='1.1').encode('utf-8'))
    finally:
        for target, name, value in saved:
            setattr(target, name, value)

    def q(tag: str) -> str:
        return f'{{{GPX11_NS}}}{tag}'

    def add_extensions(element: ET.Element, children: list, before: str | None = None) -> None:
        if not children:
            return
        block = ET.Element(q('extensions'))
        block.extend(copy.deepcopy(child) for child in children)
        block.tail = '\n'
        following = None if before is None else element.find(q(before))
        element.insert(len(element) if following is None else list(element).index(following), block)

    metadata = root.find(q('metadata'))
    if metadata is None and (links.get(('metadata', 0)) or extensions['metadata', 0] or _has_link(*author_link)):
        metadata = ET.Element(q('metadata'))
        root.insert(0, metadata)
    if _has_link(*author_link):
        author = metadata.find(q('author'))
        if author is None:
            author = ET.Element(q('author'))
            metadata.insert(sum(1 for c in metadata if _local(c.tag)[1] in ('name', 'desc')), author)
        author.append(_make_link(*author_link))

    elements = {
        'metadata': [] if metadata is None else [metadata],
        'wpt': root.findall(q('wpt')),
        'rte': root.findall(q('rte')),
        'rtept': root.findall(f'{q("rte")}/{q("rtept")}'),
        'trk': root.findall(q('trk')),
        'trkseg': root.findall(f'{q("trk")}/{q("trkseg")}'),
        'trkpt': root.findall(f'{q("trk")}/{q("trkseg")}/{q("trkpt")}'),
    }
    for (kind, index), found in links.items():
        element = elements[kind][index]
        before = _BEFORE_LINK.get(kind, _POINT_BEFORE_LINK)
        position = sum(1 for child in element if _local(child.tag)[1] in before)
        element[position:position] = [copy.deepcopy(link) for link in found]
    first_child = {'rte': 'rtept', 'trk': 'trkseg'}  # extensions come before these
    for (kind, index), found in extensions.items():
        if found:
            add_extensions(elements[kind][index], found, first_child.get(kind))
    add_extensions(root, root_extensions)
    return root


GPX10_NS = 'http://www.topografix.com/GPX/1/0'
TPX_NS = 'http://www.garmin.com/xmlschemas/TrackPointExtension/v2'
# Child order the TrackPointExtension v2 schema requires.
TPX_ORDER = ('hr', 'atemp', 'wtemp', 'depth', 'cad', 'speed', 'course', 'bearing')
_GPX10_POINTS = ('wpt', 'rtept', 'trkpt')
_GPX10_CONTAINERS = ('gpx', 'rte', 'trk', 'trkseg')


def _local(tag: str) -> tuple[str, str]:
    """('{ns}name') -> (ns, name)."""
    if tag.startswith('{'):
        ns, name = tag[1:].split('}', 1)
        return ns, name
    return '', tag


def carry_gpx10_fields(gpx, text: str) -> None:
    """Keep what GPX 1.1 has no element for when a GPX 1.0 file is written as 1.1.

    gpxpy reads <speed> and <course> but GPX 1.1 dropped them, and it ignores the
    private (other-namespace) elements GPX 1.0 allows anywhere. Both were lost
    silently. They now go into the 1.1 <extensions> of the same element, as written
    in the file (text kept verbatim):
    - <trkpt> speed and course -> Garmin TrackPointExtension v2 <speed>/<course>,
      the only public 1.1 extension that defines them (m/s and degrees, as GPX 1.0);
    - <wpt>/<rtept> speed and course -> the GPX 1.0 elements themselves, in the GPX
      1.0 namespace (no public 1.1 extension defines them there);
    - private elements of gpx, wpt, rte, rtept, trk, trkseg and trkpt -> unchanged.
    The file is streamed once; point elements are cleared as they are read.
    """
    points = {kind: [] for kind in _GPX10_POINTS}  # per point: (speed, course, private[])
    containers = {kind: [] for kind in _GPX10_CONTAINERS}  # per container: private[]
    prefixes: dict[str, str] = {}
    stack: list[str] = []
    try:
        for event, item in ET.iterparse(io.StringIO(text), events=('start-ns', 'start', 'end')):
            if event == 'start-ns':
                prefix, uri = item
                if prefix and uri not in (GPX10_NS,):
                    prefixes.setdefault(uri, prefix)
                continue
            ns, name = _local(item.tag)
            if event == 'start':
                stack.append(name if ns == GPX10_NS else '')
                continue
            stack.pop()
            if ns != GPX10_NS:
                continue
            parent = stack[-1] if stack else ''
            if name in _GPX10_POINTS and parent in ('gpx', 'rte', 'trkseg'):
                speed = course = None
                private = []
                for child in item:
                    cns, cname = _local(child.tag)
                    if cns == GPX10_NS and cname == 'speed':
                        speed = (child.text or '').strip()
                    elif cns == GPX10_NS and cname == 'course':
                        course = (child.text or '').strip()
                    elif cns != GPX10_NS:
                        private.append(copy.deepcopy(child))
                points[name].append((speed, course, private))
                item.clear()
            elif name in _GPX10_CONTAINERS:
                containers[name].append(
                    [copy.deepcopy(c) for c in item if _local(c.tag)[0] != GPX10_NS]
                )
    except ET.ParseError as exc:
        raise GPXProcessingError(f'Unable to parse GPX payload: {exc}') from exc

    targets = {
        'wpt': list(gpx.waypoints),
        'rtept': [p for route in gpx.routes for p in route.points],
        'trkpt': [p for track in gpx.tracks for seg in track.segments for p in seg.points],
        'gpx': [gpx],
        'rte': list(gpx.routes),
        'trk': list(gpx.tracks),
        'trkseg': [seg for track in gpx.tracks for seg in track.segments],
    }
    for kind, found in [*points.items(), *containers.items()]:
        if len(found) != len(targets[kind]):
            raise GPXProcessingError(
                f'GPX 1.0 <{kind}> elements could not be matched for conversion '
                f'({len(found)} in the file, {len(targets[kind])} parsed).'
            )

    used: set[str] = set()
    for kind in _GPX10_POINTS:
        for target, (speed, course, private) in zip(targets[kind], points[kind], strict=True):
            if speed is None and course is None and not private:
                continue
            if kind == 'trkpt' and (speed is not None or course is not None):
                tpx = next((e for e in private if e.tag == f'{{{TPX_NS}}}TrackPointExtension'), None)
                if tpx is None:
                    tpx = ET.Element(f'{{{TPX_NS}}}TrackPointExtension')
                    private.insert(0, tpx)
                for field, value in (('speed', speed), ('course', course)):
                    if value is None or tpx.find(f'{{{TPX_NS}}}{field}') is not None:
                        continue  # a value already in the extension is kept as is
                    element = ET.Element(f'{{{TPX_NS}}}{field}')
                    element.text = value
                    rank = TPX_ORDER.index(field)
                    position = sum(1 for c in tpx if _local(c.tag)[1] in TPX_ORDER[:rank])
                    tpx.insert(position, element)
                used.add(TPX_NS)
            elif speed is not None or course is not None:
                # GPX 1.0 order: course before speed
                for field, value in (('course', course), ('speed', speed)):
                    if value is not None:
                        element = ET.Element(f'{{{GPX10_NS}}}{field}')
                        element.text = value
                        private.append(element)
                used.add(GPX10_NS)
            _keep_namespaces(private)
            target.extensions.extend(private)
            used.update(_local(e.tag)[0] for e in private)
    for kind in _GPX10_CONTAINERS:
        for target, private in zip(targets[kind], containers[kind], strict=True):
            _keep_namespaces(private)
            target.extensions.extend(private)
            used.update(_local(e.tag)[0] for e in private)

    names = {**prefixes, TPX_NS: 'gpxtpx', GPX10_NS: 'gpx10'}
    for index, uri in enumerate(sorted(used - {''})):
        prefix = names.get(uri) or f'ext{index}'
        if re.fullmatch(r'ns\d+', prefix):  # reserved by ElementTree
            prefix = f'x{prefix}'
        while gpx.nsmap.get(prefix, uri) != uri:
            prefix += '_'
        gpx.nsmap[prefix] = uri
        ET.register_namespace(prefix, uri)


def _require_wgs84(point, where: str) -> None:
    """Refuse coordinates outside the WGS-84 ranges; NaN fails both comparisons."""
    if not (-90 <= point.latitude <= 90):
        raise GPXProcessingError(f'Invalid latitude at {where}: {point.latitude}')
    if not (-180 <= point.longitude <= 180):
        raise GPXProcessingError(f'Invalid longitude at {where}: {point.longitude}')


# Decimal fields of every GPX point -> their gpxpy names.
_DECIMAL_FIELDS = {
    'ele': 'elevation',
    'magvar': 'magnetic_variation',
    'geoidheight': 'geoid_height',
    'hdop': 'horizontal_dilution',
    'vdop': 'vertical_dilution',
    'pdop': 'position_dilution',
    'ageofdgpsdata': 'age_of_dgps_data',
}


def _require_finite_fields(point, where: str) -> None:
    """Refuse NaN and infinity: float() reads them, but GPX 1.1 decimals cannot hold them."""
    for tag, name in _DECIMAL_FIELDS.items():
        value = getattr(point, name)
        if value is not None and not math.isfinite(value):
            raise GPXProcessingError(f'Invalid <{tag}> at {where}: {value}')


def parse_gpx_file(gpx, strict: bool = True, max_points: int = 200_000) -> dict:
    if not gpx.tracks:
        raise GPXProcessingError('GPX file contains no <trk> elements.')

    all_points = []
    segments = []  # non-empty segments in document order; gaps lie between them
    track_count = len(gpx.tracks)
    segment_count = 0

    for track in gpx.tracks:
        if not track.segments:
            if strict:
                raise GPXProcessingError('Track contains no <trkseg> elements.')
            continue

        for segment in track.segments:
            segment_count += 1
            if not segment.points:
                if strict:
                    raise GPXProcessingError('Track segment contains no <trkpt> elements.')
                continue
            all_points.extend(segment.points)
            segments.append(list(segment.points))

    if not all_points:
        raise GPXProcessingError('No valid track points found in GPX file.')
    if len(all_points) < 2:
        raise GPXProcessingError('GPX track must contain at least two points.')
    # Distance is measured within segments, so one segment needs two points.
    if not any(len(segment_points) >= 2 for segment_points in segments):
        raise GPXProcessingError('GPX track must contain at least two points in one segment.')
    if len(all_points) > max_points:
        raise GPXProcessingError(
            f'GPX file contains too many points ({len(all_points)}). Maximum allowed is {max_points}.'
        )

    if strict:
        # Every point of every track and segment; the index counts across all of them.
        for index, point in enumerate(all_points):
            if point.latitude is None or point.longitude is None:
                raise GPXProcessingError(f'Missing coordinates at point {index}')
            _require_wgs84(point, f'point {index}')
            if point.elevation is not None and not (
                MIN_ELEVATION_M <= point.elevation <= MAX_ELEVATION_M
            ):
                raise GPXProcessingError(f'Unrealistic elevation at point {index}: {point.elevation}')
            _require_finite_fields(point, f'point {index}')
        # Waypoints and route points are exported unchanged, so theirs must be valid too.
        for index, waypoint in enumerate(gpx.waypoints):
            _require_wgs84(waypoint, f'waypoint {index}')
            _require_finite_fields(waypoint, f'waypoint {index}')
        route_points = (point for route in gpx.routes for point in route.points)
        for index, point in enumerate(route_points):
            _require_wgs84(point, f'route point {index}')
            _require_finite_fields(point, f'route point {index}')

    return {
        'points': all_points,
        'segment_points': segments,
        'tracks': track_count,
        'segments': segment_count,
        'total_points': len(all_points),
    }


def compute_elevation_statistics(trackpoints, segments=None) -> dict | None:
    """Ascent/descent are summed within segments only; the gap between segments is skipped.

    Returns None when no point has an elevation.
    """
    if segments is None:
        segments = [trackpoints]
    total_ascent = 0.0
    total_descent = 0.0
    max_elevation = None
    min_elevation = None
    for segment_points in segments:
        prev_elevation = None  # no ascent/descent across a segment gap
        for point in segment_points:
            elevation = getattr(point, 'elevation', None)
            if elevation is None:
                continue

            if max_elevation is None or elevation > max_elevation:
                max_elevation = elevation
            if min_elevation is None or elevation < min_elevation:
                min_elevation = elevation

            if prev_elevation is not None:
                delta = elevation - prev_elevation
                if delta > 0:
                    total_ascent += delta
                elif delta < 0:
                    total_descent += abs(delta)

            prev_elevation = elevation

    if max_elevation is None or min_elevation is None:
        return None  # track without elevation data: no statistics, not an error

    elevation_range = max_elevation - min_elevation
    return {
        'total_ascent': round(total_ascent, 2),
        'total_descent': round(total_descent, 2),
        'max_elevation': round(max_elevation, 2),
        'min_elevation': round(min_elevation, 2),
        'elevation_range': round(elevation_range, 2),
    }


# Radians, about 640 m. This close to the exact opposite point, rounding moves a marker on
# the great circle by more than 0.1 m, and at the opposite point its direction is undefined.
ANTIPODAL_ANGLE = 1e-4


def _central_angle(h: float) -> float:
    """Angle between two points from their haversine; rounding can put ``h`` just above 1."""
    return 2 * math.atan2(math.sqrt(h), math.sqrt(max(0.0, 1 - h)))


def calculate_3d_distance(point1, point2, distance_method: str = 'auto', dataset_size: Optional[int] = None):
    if point1 is point2:
        return 0.0, 'geodesic' if distance_method == 'auto' else distance_method

    if point1.latitude is None or point1.longitude is None:
        raise GPXProcessingError('Point1 has invalid coordinates')
    if point2.latitude is None or point2.longitude is None:
        raise GPXProcessingError('Point2 has invalid coordinates')

    lat1, lon1 = point1.latitude, point1.longitude
    lat2, lon2 = point2.latitude, point2.longitude

    method = distance_method
    if distance_method == 'auto':
        method = 'haversine' if dataset_size and dataset_size > AUTO_METHOD_THRESHOLD else 'geodesic'

    if method == 'geodesic':
        horizontal_distance = geodesic((lat1, lon1), (lat2, lon2)).meters
    elif method == 'haversine':
        lat1_r, lon1_r, lat2_r, lon2_r = map(math.radians, (lat1, lon1, lat2, lon2))
        dlat = lat2_r - lat1_r
        dlon = lon2_r - lon1_r
        a = (
            math.sin(dlat / 2) ** 2
            + math.cos(lat1_r) * math.cos(lat2_r) * math.sin(dlon / 2) ** 2
        )
        c = _central_angle(a)
        horizontal_distance = EARTH_RADIUS_M * c
    else:
        raise GPXProcessingError("Invalid distance method. Allowed values: 'auto', 'geodesic', 'haversine'.")

    elevation_diff = 0.0
    if point1.elevation is not None and point2.elevation is not None:
        elevation_diff = point2.elevation - point1.elevation

    return math.sqrt(horizontal_distance**2 + elevation_diff**2), method


def create_waypoint(latitude, longitude, elevation, name: str, description: str):
    return gpxpy.gpx.GPXWaypoint(
        latitude=latitude,
        longitude=longitude,
        elevation=elevation,
        name=name,
        description=description,
    )


def marker_decimals(step_size: float) -> int:
    """Decimals needed to write every multiple of ``step_size`` (0 for whole km), at most 6."""
    for decimals in range(7):
        scaled = step_size * 10**decimals
        if abs(scaled - round(scaled)) < 1e-6:
            return decimals
    return 6


def marker_label(distance_km: float, decimals: int, prefix: str) -> tuple[str, str]:
    """Name and description of a distance marker: KM001 for whole km, KM000.5 otherwise.

    An exact half in the last decimal rounds up, as the browser check does: 0.0078125 km
    is 0.007813. ``round`` and float formatting would round it to the even digit, 0.007812.
    """
    unit = decimal.Decimal(1).scaleb(-decimals)
    text = str(decimal.Decimal(distance_km).quantize(unit, rounding=decimal.ROUND_HALF_UP))
    width = 4 + decimals if decimals else 3
    return f'{prefix}_KM{text.zfill(width)}', f'{text} km Marker'


def intermediate_position(lat1: float, lon1: float, lat2: float, lon2: float,
                          fraction: float, method: str) -> tuple[float, float]:
    """Point at ``fraction`` of the way from point 1 to point 2, on the path whose length
    the distance method measures: the WGS-84 geodesic for 'geodesic', the great circle
    for 'haversine'. A marker at fraction f of a pair's 3D length lies at fraction f of
    its horizontal length (a straight 3D line projects proportionally).

    Linear interpolation of latitude and longitude, used before, leaves that path:
    across 180 degrees of longitude it lands on the far side of the globe, and near the
    poles it bows off by metres.
    """
    if fraction <= 0:
        return lat1, lon1
    if fraction >= 1:
        return lat2, lon2
    if method == 'geodesic':
        line = Geodesic.WGS84.InverseLine(lat1, lon1, lat2, lon2)
        position = line.Position(fraction * line.s13)
        return position['lat2'], position['lon2']
    if method != 'haversine':
        raise GPXProcessingError(f'Unsupported distance method: {method}')
    phi1, lam1, phi2, lam2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = math.sin((phi2 - phi1) / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin((lam2 - lam1) / 2) ** 2
    delta = _central_angle(h)
    if delta < 1e-15:  # same horizontal position: only the elevation differs
        return lat1, lon1
    if math.pi - delta < ANTIPODAL_ANGLE:
        raise GPXProcessingError(
            'Two consecutive track points lie on opposite sides of the Earth, where the haversine '
            "path between them is not defined. Use the 'geodesic' distance method."
        )
    a = math.sin((1 - fraction) * delta) / math.sin(delta)
    b = math.sin(fraction * delta) / math.sin(delta)
    x = a * math.cos(phi1) * math.cos(lam1) + b * math.cos(phi2) * math.cos(lam2)
    y = a * math.cos(phi1) * math.sin(lam1) + b * math.cos(phi2) * math.sin(lam2)
    z = a * math.sin(phi1) + b * math.sin(phi2)
    return math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))


def resolve_distance_method(distance_method: str, dataset_size: int) -> str:
    """The method calculate_3d_distance uses for a track of ``dataset_size`` points."""
    if distance_method == 'auto':
        return 'haversine' if dataset_size > AUTO_METHOD_THRESHOLD else 'geodesic'
    if distance_method not in ('geodesic', 'haversine'):
        raise GPXProcessingError("Invalid distance method. Allowed values: 'auto', 'geodesic', 'haversine'.")
    return distance_method


def running_total(distances) -> float:
    """Left-to-right sum, the arithmetic that places the markers.

    Not sum(): from Python 3.12 it compensates rounding of floats, so the same track
    would give a total that differs in the last digits between Python versions, and
    from the running distance the markers are placed with.
    """
    total = 0.0
    for distance in distances:
        total += distance
    return total


def segment_pairs(segments) -> list:
    """Consecutive point pairs inside each segment, in order; no pair spans a gap."""
    return [
        (segment_points[i - 1], segment_points[i])
        for segment_points in segments
        for i in range(1, len(segment_points))
    ]


def measure_track(segments, distance_method: str, dataset_size: int) -> dict:
    """Track distance exactly as generate_waypoints measures it, plus the skipped gaps.

    ``total_distance_m`` is the same sum, in the same order, that places the markers.
    ``gap_distance_m`` is the 3D distance from the end of each segment to the start of
    the next one: excluded from the track distance, reported so it can be checked.
    """
    method = resolve_distance_method(distance_method, dataset_size)
    total = running_total(
        calculate_3d_distance(p1, p2, method, dataset_size=dataset_size)[0]
        for p1, p2 in segment_pairs(segments)
    )
    gaps = [
        calculate_3d_distance(segments[i - 1][-1], segments[i][0], method, dataset_size=dataset_size)[0]
        for i in range(1, len(segments))
    ]
    return {
        'method': method,
        'total_distance_m': total,
        'gap_count': len(gaps),
        'gap_distance_m': running_total(gaps),
    }


def _utc_iso(value: datetime) -> str:
    """GPX times are UTC; a time without an offset is read as UTC (GPX 1.1 schema)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace('+00:00', 'Z')


def describe_source(gpx, parsed: dict) -> dict:
    """Facts read from the file itself, for display and for independent checking."""
    points = parsed['points']

    def endpoint(point) -> dict:
        return {'latitude': point.latitude, 'longitude': point.longitude, 'elevation': point.elevation}

    timed = [point.time for point in points if point.time is not None]
    times = None
    if timed:
        utc = [t if t.tzinfo is not None else t.replace(tzinfo=UTC) for t in timed]
        times = {
            'points_with_time': len(timed),
            'first': _utc_iso(timed[0]),
            'last': _utc_iso(timed[-1]),
            # Steps where a point is timed earlier than the timed point before it.
            'backward_steps': sum(1 for a, b in itertools.pairwise(utc) if b < a),
        }
    return {
        'points_with_elevation': sum(1 for point in points if point.elevation is not None),
        'source_waypoints': len(gpx.waypoints),
        'start_point': endpoint(points[0]),
        'end_point': endpoint(points[-1]),
        'bounds': {
            'min_latitude': min(point.latitude for point in points),
            'min_longitude': min(point.longitude for point in points),
            'max_latitude': max(point.latitude for point in points),
            'max_longitude': max(point.longitude for point in points),
        },
        'time': times,
    }


def count_distance_markers(total_distance_m: float, step_m: float) -> int:
    """Markers the placement loop below creates: the largest k with k * step_m <= total.

    Not ``total // step_m``: floor division is exact, while the loop compares the
    rounded product ``k * step_m``, which can equal the total when the exact product
    is slightly larger (then the loop places one more marker than // predicts).
    """
    if step_m <= 0 or total_distance_m <= 0:
        return 0
    k = int(total_distance_m // step_m)
    while (k + 1) * step_m <= total_distance_m:
        k += 1
    while k > 0 and k * step_m > total_distance_m:
        k -= 1
    return k


def generate_waypoints(
    points,
    prefix: str,
    step_size: float,
    distance_method: str = 'auto',
    segments=None,
    max_waypoints: int | None = None,
    report: dict | None = None,
):
    """Generate markers along the track.

    ``segments`` (lists of points, in order) marks the gaps in the track: the gap
    between the end of one segment and the start of the next is not distance, and
    markers keep counting across it. Without ``segments`` the points form one segment.

    ``max_waypoints`` caps the total count (markers plus the fixed trail head, halfway,
    trail end, highest and lowest points); a request over it is refused before any
    waypoint is created.

    ``report``, when given, receives ``total_distance_m`` and ``distance_method_used``.
    """
    waypoints = []
    if not points or len(points) < 2:
        return waypoints
    if segments is None:
        segments = [points]
    pairs = segment_pairs(segments)

    method_used = resolve_distance_method(distance_method, len(points))

    def interpolate_point(p1, p2, fraction):
        lat, lon = intermediate_position(
            p1.latitude, p1.longitude, p2.latitude, p2.longitude, fraction, method_used
        )
        if p1.elevation is None or p2.elevation is None:
            return lat, lon, None  # unknown, not 0 m
        ele = p1.elevation + fraction * (p2.elevation - p1.elevation)
        return lat, lon, ele

    start = points[0]
    waypoints.append(create_waypoint(start.latitude, start.longitude, start.elevation, f'{prefix}_TH', 'Trail Head'))

    dataset_size = len(points)

    # Highest/lowest among points that have an elevation; a missing elevation is
    # unknown, not 0 m. A track without any elevation gets no highest/lowest marker.
    with_elevation = [point for point in points if point.elevation is not None]
    highest_point = max(with_elevation, key=lambda point: point.elevation, default=None)
    lowest_point = min(with_elevation, key=lambda point: point.elevation, default=None)

    segment_distances = []
    for p1, p2 in pairs:
        distance, _ = calculate_3d_distance(p1, p2, distance_method, dataset_size=dataset_size)
        segment_distances.append(distance)

    cumulative_distance = 0.0
    total_distance = running_total(segment_distances)
    if report is not None:
        report['total_distance_m'] = total_distance
        report['distance_method_used'] = resolve_distance_method(distance_method, dataset_size)
    halfway_distance = total_distance / 2
    step_meters = step_size * 1000
    decimals = marker_decimals(step_size)

    if max_waypoints is not None:
        fixed_count = (
            2  # trail head, trail end
            + (1 if total_distance > 0 else 0)  # halfway
            + (2 if highest_point is not None else 0)  # highest, lowest
        )
        planned = count_distance_markers(total_distance, step_meters) + fixed_count
        if planned > max_waypoints:
            marker_room = max_waypoints - fixed_count
            if marker_room <= 0:
                raise GPXProcessingError(
                    f'The maximum of {max_waypoints} waypoints leaves no room for distance markers.'
                )
            minimum_step_km = math.ceil(total_distance / marker_room) / 1000
            raise GPXProcessingError(
                f'Step size {step_size} km would generate {planned} waypoints; '
                f'the maximum is {max_waypoints}. '
                f'Use a step size of at least {minimum_step_km:.3f} km for this track.'
            )
    # Marker k sits at k * step, computed directly (repeated addition drifts:
    # 0.1 + 0.1 + 0.1 = 0.30000000000000004).
    marker_index = 1
    next_marker_distance = step_meters
    halfway_added = False

    for (p1, p2), segment_distance in zip(pairs, segment_distances):
        while cumulative_distance + segment_distance >= next_marker_distance:
            distance_into_segment = next_marker_distance - cumulative_distance
            if segment_distance == 0:
                break
            fraction = distance_into_segment / segment_distance
            lat, lon, ele = interpolate_point(p1, p2, fraction)
            name, description = marker_label(marker_index * step_size, decimals, prefix)
            waypoints.append(create_waypoint(lat, lon, ele, name, description))
            marker_index += 1
            next_marker_distance = marker_index * step_meters

        if not halfway_added and cumulative_distance + segment_distance >= halfway_distance:
            distance_into_segment = halfway_distance - cumulative_distance
            if segment_distance > 0:
                fraction = distance_into_segment / segment_distance
                lat, lon, ele = interpolate_point(p1, p2, fraction)
                waypoints.append(create_waypoint(lat, lon, ele, f'{prefix}_MP', 'Halfway Point'))
                halfway_added = True

        cumulative_distance += segment_distance

    end = points[-1]
    waypoints.append(create_waypoint(end.latitude, end.longitude, end.elevation, f'{prefix}_TE', 'Trail End'))
    if highest_point is not None:
        waypoints.append(
            create_waypoint(
                highest_point.latitude,
                highest_point.longitude,
                highest_point.elevation,
                f'{prefix}_HE',
                'Highest Point',
            )
        )
        waypoints.append(
            create_waypoint(
                lowest_point.latitude,
                lowest_point.longitude,
                lowest_point.elevation,
                f'{prefix}_LE',
                'Lowest Point',
            )
        )
    return waypoints


def _write_lon_180_as_minus_180(root: ET.Element, ns: str) -> None:
    """GPX 1.1 longitudeType is -180.0 <= value < 180.0, so +180 is outside it. Input
    accepts +180 (the same meridian as -180); every exported point at exactly +180 is
    written as -180, keeping the source's digits. No other value is touched."""
    point_tags = {f'{{{ns}}}{tag}' for tag in ('wpt', 'rtept', 'trkpt')}
    for elem in root.iter():
        if elem.tag not in point_tags:
            continue
        text = elem.get('lon')
        if text is None:
            continue
        try:
            value = float(text)
        except ValueError:
            continue
        if value == 180.0:
            elem.set('lon', '-' + text.strip().lstrip('+'))


def _bounds_longitude(value: float) -> str:
    """8 decimals, but never the 180.00000000 that GPX 1.1 does not allow (it is < 180)."""
    text = f'{value:.8f}'
    return '179.99999999' if text == '180.00000000' else text


def save_gpx_file(
    original_gpx,
    waypoints,
    output_file: str | Path,
    *,
    creator: str = 'TrailOne GPX Toolkit',
    metadata_name: str = 'TrailOne - Waypoint-Enriched GPX',
    metadata_desc: str = (
        'GPX trail export generated by TrailOne. Includes computed waypoint markers, '
        'preserved route/track geometry, metadata, bounds, and optional extensions.'
    ),
    author_name: str = 'TrailOne',
    author_link_href: str = 'https://es.wikiloc.com/wikiloc/user.do?id=18125352',
    author_link_text: str = 'TrailOne on Wikiloc',
    author_link_type: str = 'text/html',
    metadata_time: Optional[datetime] = None,
    metadata_keywords: Optional[Sequence[str]] = None,
    metadata_extensions: Optional[Iterable[ET.Element]] = None,
    root_extensions: Optional[Iterable[ET.Element]] = None,
    preserve_existing_waypoints: bool = True,
    preserve_existing_routes: bool = True,
    preserve_existing_tracks: bool = True,
    preserve_existing_metadata_extensions: bool = True,
) -> Path:
    def _require_datetime_utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _isoformat_z(value: datetime) -> str:
        return _require_datetime_utc(value).isoformat().replace('+00:00', 'Z')

    def _local_name(tag: str) -> str:
        return tag.split('}', 1)[1] if tag.startswith('{') else tag

    def _qname(ns: str, local: str) -> str:
        return f'{{{ns}}}{local}'

    def _append_text(parent: ET.Element, ns: str, tag: str, text: Optional[str]):
        if text is None:
            return None
        text = str(text).strip()
        if not text:
            return None
        child = ET.SubElement(parent, _qname(ns, tag))
        child.text = text
        return child

    def _append_link(parent: ET.Element, ns: str, href: str, text: Optional[str] = None, link_type: Optional[str] = None):
        link_el = ET.SubElement(parent, _qname(ns, 'link'), {'href': href})
        _append_text(link_el, ns, 'text', text)
        _append_text(link_el, ns, 'type', link_type)
        return link_el

    def _iter_point_coords_from_xml(root: ET.Element, ns: str):
        point_tags = ('wpt', 'rtept', 'trkpt')
        for elem in root.iter():
            if _local_name(elem.tag) in point_tags:
                lat = elem.attrib.get('lat')
                lon = elem.attrib.get('lon')
                if lat is None or lon is None:
                    continue
                try:
                    yield float(lat), float(lon)
                except (TypeError, ValueError):
                    continue

    def _iter_point_coords_from_waypoints(items):
        for point in items:
            lat = getattr(point, 'latitude', None)
            lon = getattr(point, 'longitude', None)
            if lat is None or lon is None:
                continue
            if not (-90.0 <= float(lat) <= 90.0):
                continue
            if not (-180.0 <= float(lon) <= 180.0):
                continue
            yield float(lat), float(lon)

    def _compute_bounds(source_root: ET.Element, generated_waypoints, ns: str):
        coords = list(_iter_point_coords_from_xml(source_root, ns))
        coords.extend(_iter_point_coords_from_waypoints(generated_waypoints))
        if not coords:
            return None
        lats = [lat for lat, _ in coords]
        # Bounds describe the points as written, so +180 counts as -180 here too.
        lons = [-180.0 if lon == 180.0 else lon for _, lon in coords]
        return min(lats), min(lons), max(lats), max(lons)

    def _deepcopy_children(parent: Optional[ET.Element]):
        if parent is None:
            return []
        return [copy.deepcopy(child) for child in list(parent)]

    def _serialize_waypoints_to_xml_elements(generated_waypoints, ns: str):
        tmp_gpx = gpxpy.gpx.GPX()
        tmp_gpx.waypoints.extend(generated_waypoints)
        tmp_xml = tmp_gpx.to_xml()
        tmp_root = ET.fromstring(tmp_xml.encode('utf-8'))
        return [copy.deepcopy(elem) for elem in tmp_root.findall(_qname(ns, 'wpt'))]

    def _validate_output_path(path_obj: Path) -> Path:
        if path_obj.exists() and path_obj.is_dir():
            raise GPXProcessingError(f'Output path points to a directory, not a file: {path_obj}')
        if path_obj.suffix.lower() != '.gpx':
            raise GPXProcessingError("Output file must use the '.gpx' extension.")
        path_obj.parent.mkdir(parents=True, exist_ok=True)
        return path_obj.resolve()

    if original_gpx is None:
        raise TypeError('original_gpx must be a parsed GPX object, not None.')
    if not hasattr(original_gpx, 'to_xml'):
        raise TypeError('original_gpx must expose a to_xml() method compatible with gpxpy.GPX.')
    if waypoints is None:
        raise TypeError('waypoints must not be None.')

    output_path = _validate_output_path(Path(output_file))

    for idx, waypoint in enumerate(waypoints):
        if not hasattr(waypoint, 'latitude') or not hasattr(waypoint, 'longitude'):
            raise TypeError(f'Waypoint at index {idx} is not GPX waypoint-compatible.')

    try:
        # The output is always GPX 1.1 (it adds <metadata>, a 1.1-only element), so the
        # source is serialized as 1.1 too; generated <wpt> elements are built in that
        # namespace and would otherwise be dropped for GPX 1.0 input.
        original_root = serialize_source(original_gpx)
    except Exception as exc:
        raise GPXProcessingError(f'Unable to serialize/parse original GPX object: {exc}') from exc

    if original_root.tag.startswith('{'):
        gpx_ns = original_root.tag.split('}', 1)[0][1:]
    else:
        gpx_ns = 'http://www.topografix.com/GPX/1/1'

    ET.register_namespace('', gpx_ns)

    now_utc = _require_datetime_utc(metadata_time or datetime.now(timezone.utc))

    # Generic tool and brand terms only: nothing about a place or series, which
    # would be wrong for most tracks.
    default_keywords = [
        'TrailOne', 'GPX', 'GPX 1.1', 'hiking trail',
        'waypoint generation', 'trailhead', 'trail end', 'halfway point',
        'cumulative distance markers', '3D distance', 'geodesic', 'haversine',
        'elevation', 'route analysis', 'trail navigation', 'outdoor navigation',
    ]
    bounds = _compute_bounds(original_root, waypoints, gpx_ns)

    # The uploaded file's own metadata is kept element by element; TrailOne
    # defaults fill only what it lacks. TrailOne stays as creator and as a link.
    existing_metadata = original_root.find(_qname(gpx_ns, 'metadata'))

    def _source(tag: str) -> ET.Element | None:
        if existing_metadata is None:
            return None
        element = existing_metadata.find(_qname(gpx_ns, tag))
        if element is not None and tag in ('name', 'desc', 'keywords') and not (element.text or '').strip():
            return None
        return element

    source_keywords = []
    if _source('keywords') is not None:
        source_keywords = _source('keywords').text.split(',')
    keywords = source_keywords + list(metadata_keywords or default_keywords)
    keywords_text = ', '.join(dict.fromkeys(k.strip() for k in keywords if str(k).strip()))

    final_root = ET.Element(_qname(gpx_ns, 'gpx'), {'version': '1.1', 'creator': creator})
    metadata_el = ET.SubElement(final_root, _qname(gpx_ns, 'metadata'))
    source_name, source_desc = _source('name'), _source('desc')
    _append_text(metadata_el, gpx_ns, 'name', source_name.text.strip() if source_name is not None else metadata_name)
    _append_text(metadata_el, gpx_ns, 'desc', source_desc.text.strip() if source_desc is not None else metadata_desc)

    if _source('author') is not None:
        metadata_el.append(copy.deepcopy(_source('author')))
    else:
        author_el = ET.SubElement(metadata_el, _qname(gpx_ns, 'author'))
        _append_text(author_el, gpx_ns, 'name', author_name)
        _append_link(author_el, gpx_ns, author_link_href, author_link_text, author_link_type)

    # No default: the file may be someone else's recording.
    if _source('copyright') is not None:
        metadata_el.append(copy.deepcopy(_source('copyright')))

    source_links = existing_metadata.findall(_qname(gpx_ns, 'link')) if existing_metadata is not None else []
    for link_el in source_links:
        metadata_el.append(copy.deepcopy(link_el))
    if all(link_el.get('href') != author_link_href for link_el in source_links):
        _append_link(metadata_el, gpx_ns, author_link_href, author_link_text, author_link_type)
    _append_text(metadata_el, gpx_ns, 'time', _isoformat_z(now_utc))
    _append_text(metadata_el, gpx_ns, 'keywords', keywords_text)

    if bounds is not None:
        min_lat, min_lon, max_lat, max_lon = bounds
        ET.SubElement(
            metadata_el,
            _qname(gpx_ns, 'bounds'),
            {
                'minlat': f'{min_lat:.8f}',
                'minlon': _bounds_longitude(min_lon),
                'maxlat': f'{max_lat:.8f}',
                'maxlon': _bounds_longitude(max_lon),
            },
        )

    existing_metadata_extensions = None
    if existing_metadata is not None:
        existing_metadata_extensions = existing_metadata.find(_qname(gpx_ns, 'extensions'))

    metadata_extension_children = []
    if preserve_existing_metadata_extensions:
        metadata_extension_children.extend(_deepcopy_children(existing_metadata_extensions))
    if metadata_extensions:
        metadata_extension_children.extend(copy.deepcopy(ext) for ext in metadata_extensions)

    if metadata_extension_children:
        metadata_ext_el = ET.SubElement(metadata_el, _qname(gpx_ns, 'extensions'))
        for child in metadata_extension_children:
            metadata_ext_el.append(child)

    if preserve_existing_waypoints:
        for wpt in original_root.findall(_qname(gpx_ns, 'wpt')):
            final_root.append(copy.deepcopy(wpt))

    for generated_wpt in _serialize_waypoints_to_xml_elements(waypoints, gpx_ns):
        final_root.append(generated_wpt)

    if preserve_existing_routes:
        for rte in original_root.findall(_qname(gpx_ns, 'rte')):
            final_root.append(copy.deepcopy(rte))

    if preserve_existing_tracks:
        for trk in original_root.findall(_qname(gpx_ns, 'trk')):
            final_root.append(copy.deepcopy(trk))

    existing_root_extensions = original_root.find(_qname(gpx_ns, 'extensions'))
    root_extension_children = _deepcopy_children(existing_root_extensions)
    if root_extensions:
        root_extension_children.extend(copy.deepcopy(ext) for ext in root_extensions)
    if root_extension_children:
        root_ext_el = ET.SubElement(final_root, _qname(gpx_ns, 'extensions'))
        for child in root_extension_children:
            root_ext_el.append(child)

    _write_lon_180_as_minus_180(final_root, gpx_ns)

    try:
        xml_bytes = ET.tostring(final_root, encoding='utf-8', xml_declaration=True)
        ET.fromstring(xml_bytes)
    except Exception as exc:
        raise GPXProcessingError(f'Generated GPX XML is not well-formed: {exc}') from exc

    temp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='wb',
            suffix='.gpx',
            prefix=f'{output_path.stem}.',
            dir=str(output_path.parent),
            delete=False,
        ) as tmp_file:
            temp_path = Path(tmp_file.name)
            tmp_file.write(xml_bytes)
            tmp_file.flush()

        with open(temp_path, 'rb') as file_obj:
            ET.parse(file_obj)

        temp_path.replace(output_path)
    except Exception:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise

    return output_path


def build_enriched_gpx_bytes(original_gpx, waypoints) -> bytes:
    with tempfile.TemporaryDirectory() as tmp_dir:
        output_path = Path(tmp_dir) / 'generated_waypoints.gpx'
        save_gpx_file(original_gpx=original_gpx, waypoints=waypoints, output_file=output_path)
        return output_path.read_bytes()


def analyze_gpx(content: bytes, filename: str, max_points: int, max_elements: int = 1_000_000) -> dict:
    require_gpx_extension(filename)
    count_points(content, max_points, max_elements)  # refuse oversized files before the full parse
    gpx = parse_gpx_bytes(content)
    parsed = parse_gpx_file(gpx, strict=True, max_points=max_points)
    elevation_stats = compute_elevation_statistics(parsed['points'], parsed['segment_points'])
    return {
        'gpx': gpx,
        'parsed': parsed,
        'elevation_statistics': elevation_stats,
    }


def measure_for_analysis(parsed: dict) -> dict:
    """Distances for the Configure estimate: haversine always; geodesic only where
    'auto' would choose it (<= AUTO_METHOD_THRESHOLD points), because geodesic costs
    about 90 microseconds per point pair and the full figure comes with generation."""
    size = parsed['total_points']
    segments = parsed['segment_points']
    haversine = measure_track(segments, 'haversine', size)
    geodesic_measure = measure_track(segments, 'geodesic', size) if size <= AUTO_METHOD_THRESHOLD else None
    return {
        'auto_method': resolve_distance_method('auto', size),
        'gap_count': haversine['gap_count'],
        'haversine': {k: haversine[k] for k in ('total_distance_m', 'gap_distance_m')},
        'geodesic': None if geodesic_measure is None else {
            k: geodesic_measure[k] for k in ('total_distance_m', 'gap_distance_m')
        },
    }
