
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
import unicodedata
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
import gpxpy.gpx

from app.core.config import Settings, get_settings
from app.core.exceptions import GPXProcessingError
from app.models.schemas import AnalyzeResponse, DistanceRequest, DistanceResponse, PlainFloat
from app.services.gpx_processing import (
    analyze_gpx,
    describe_source,
    measure_for_analysis,
    calculate_3d_distance,
    generate_waypoints,
    validate_request_inputs,
    build_enriched_gpx_bytes,
)
from app.services.reverse_geocoding import (
    GeocodingSummary,
    NominatimReverseGeocoder,
    apply_reverse_geocoding,
)

router = APIRouter(prefix='/v1/gpx', tags=['gpx'])


class GPXResponse(Response):
    media_type = 'application/gpx+xml'


# Every error except 422, whose detail is a list with one entry per problem.
_ERROR_BODY = {'type': 'object', 'properties': {'detail': {'type': 'string'}}, 'required': ['detail']}


def _error(description: str, *, retry_after: bool = False) -> dict:
    # Not 'model': FastAPI would document it with the media type of the endpoint's file.
    response: dict = {'description': description, 'content': {'application/json': {'schema': _ERROR_BODY}}}
    if retry_after:
        response['headers'] = {
            'Retry-After': {'description': 'Seconds to wait before trying again', 'schema': {'type': 'integer'}}
        }
    return response


# For the API documentation: what each endpoint answers besides 200 and 422.
_BODY_ERRORS = {
    413: _error('The request body is over the limit'),
    500: _error('Server fault; the API log has the details'),
}
_FILE_ERRORS = {
    400: _error('The file or a parameter value is not accepted'),
    **_BODY_ERRORS,
    503: _error('The server is busy processing other files', retry_after=True),
}


def _header(description: str, schema_type: str) -> dict:
    return {'description': description, 'schema': {'type': schema_type}}


_GENERATE_RESPONSES = {
    200: {
        'description': 'The GPX 1.1 file; or, with `Accept: application/x-ndjson`, one JSON object '
        'per line: `start`, one `progress` per place-name lookup, then `result` or `error`.',
        'content': {'application/x-ndjson': {'schema': {'type': 'string'}}},
        'headers': {
            'Content-Disposition': _header('Download name', 'string'),
            'X-Waypoints-Generated': _header('Waypoints added', 'integer'),
            'X-Total-Distance-M': _header('Track distance the markers were placed on, in metres', 'number'),
            'X-Distance-Method': _header('`geodesic` or `haversine`', 'string'),
            'X-Reverse-Geocoding': _header('`on` or `off`', 'string'),
            'X-Geocoded-Resolved': _header('Place names added; only with reverse geocoding', 'integer'),
            'X-Geocoded-Unresolved': _header('Lookups without a place name; only with reverse geocoding', 'integer'),
            'X-Geocoded-Skipped': _header('Waypoints not looked up; only with reverse geocoding', 'integer'),
        },
    },
    **_FILE_ERRORS,
    429: _error('A reverse-geocoding request is already running', retry_after=True),
}

_LOGGER = logging.getLogger(__name__)

_geocoder_lock = threading.Lock()
_geocoder: NominatimReverseGeocoder | None = None
_geocode_slots: threading.BoundedSemaphore | None = None
_parse_slots: threading.BoundedSemaphore | None = None
PARSE_BUSY_RETRY_AFTER_S = 10


def get_parse_slots(settings: Settings) -> threading.BoundedSemaphore:
    """Process-wide limit on GPX files processed at once (memory-bound work)."""
    global _parse_slots
    with _geocoder_lock:
        if _parse_slots is None:
            _parse_slots = threading.BoundedSemaphore(settings.max_concurrent_parses)
        return _parse_slots


def acquire_parse_slot(settings: Settings) -> threading.BoundedSemaphore:
    """Wait for a slot, or answer 503; blocks, so call it from the thread pool."""
    slots = get_parse_slots(settings)
    if not slots.acquire(timeout=settings.parse_wait_timeout_s):
        raise HTTPException(
            status_code=503,
            detail='The server is busy processing other GPX files. Try again shortly.',
            headers={'Retry-After': str(PARSE_BUSY_RETRY_AFTER_S)},
        )
    return slots


@contextmanager
def parse_slot(settings: Settings) -> Iterator[None]:
    slots = acquire_parse_slot(settings)
    try:
        yield
    finally:
        slots.release()


def analyze_with_report(content: bytes, filename: str, settings: Settings) -> dict:
    """analyze_gpx, the source description and the distances shown before generation."""
    with parse_slot(settings):
        analysis = analyze_gpx(content, filename, settings.max_points, settings.max_elements)
        analysis['source'] = describe_source(analysis['gpx'], analysis['parsed'])
        analysis['distance'] = measure_for_analysis(analysis['parsed'])
        return analysis


GEOCODE_BUSY_RETRY_AFTER_S = 30


def get_geocode_slots(settings: Settings) -> threading.BoundedSemaphore:
    """Process-wide limit on geocoding requests in progress (rate-limited, up to minutes each)."""
    global _geocode_slots
    with _geocoder_lock:
        if _geocode_slots is None:
            _geocode_slots = threading.BoundedSemaphore(settings.reverse_geocode_max_concurrent)
        return _geocode_slots


def get_geocoder(settings: Settings) -> NominatimReverseGeocoder:
    """One geocoder per process, so its rate limit and cache are shared by all requests."""
    global _geocoder
    with _geocoder_lock:
        if _geocoder is None:
            try:
                _geocoder = NominatimReverseGeocoder(
                    settings.reverse_geocode_url,
                    settings.reverse_geocode_user_agent,
                    timeout_s=settings.reverse_geocode_timeout_s,
                    min_interval_s=settings.reverse_geocode_min_interval_s,
                    max_attempts=settings.reverse_geocode_max_attempts,
                    cache_size=settings.reverse_geocode_cache_size,
                    accept_language=settings.reverse_geocode_accept_language,
                )
            except ValueError as exc:
                # A server setting is wrong, not the request: 500, with the reason in the log.
                _LOGGER.error('Reverse geocoding is misconfigured: %s', exc)
                raise HTTPException(
                    status_code=500,
                    detail='Reverse geocoding is unavailable: a server setting is wrong (see the API log). '
                    'You can generate without reverse geocoding.',
                ) from exc
        return _geocoder


_READ_CHUNK_BYTES = 1024 * 1024


def _download_names(upload_name: str | None, step_size: float) -> tuple[str, str]:
    """Real output name and its ASCII fallback for Content-Disposition."""
    base = (upload_name or '').replace('\\', '/').rsplit('/', 1)[-1]  # drop any client path
    stem = base.rsplit('.', 1)[0] if '.' in base else base
    if not stem.strip():
        stem = 'trail'
    ascii_stem = unicodedata.normalize('NFKD', stem).encode('ascii', 'ignore').decode('ascii')
    ascii_stem = re.sub(r'[^A-Za-z0-9._ -]', '_', ascii_stem).strip()
    if not re.search(r'[A-Za-z0-9]', ascii_stem):
        ascii_stem = 'trail'
    return f'{stem}_{step_size}_wpt.gpx', f'{ascii_stem}_{step_size}_wpt.gpx'


def _content_disposition(upload_name: str | None, step_size: float) -> str:
    # HTTP header values must be ASCII: the real name travels UTF-8 and
    # percent-encoded in filename* (RFC 6266/5987); filename= is the fallback.
    real_name, fallback = _download_names(upload_name, step_size)
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(real_name, safe='')}"


async def _read_upload(upload: UploadFile, settings: Settings) -> bytes:
    # Read in chunks so memory never holds more than the limit plus one chunk.
    limit = settings.max_upload_size_bytes
    chunks: list[bytes] = []
    total = 0
    while chunk := await upload.read(_READ_CHUNK_BYTES):
        total += len(chunk)
        if total > limit:
            raise GPXProcessingError(
                f'Uploaded GPX file exceeds the configured limit of {limit} bytes.'
            )
        chunks.append(chunk)
    if not total:
        raise GPXProcessingError('Uploaded GPX file is empty.')
    return b''.join(chunks)


@router.get('/health/live', tags=['health'])
async def live() -> dict:
    return {'status': 'ok'}


@router.get('/health/ready', tags=['health'])
async def ready(settings: Settings = Depends(get_settings)) -> dict:
    return {
        'status': 'ready',
        'app_name': settings.app_name,
        'version': settings.app_version,
        'max_points': settings.max_points,
    }


async def _analysis_response(content: bytes, filename: str, settings: Settings) -> AnalyzeResponse:
    # Parsing and distances are CPU-bound: run them in the thread pool.
    analysis = await run_in_threadpool(analyze_with_report, content, filename, settings)
    parsed = analysis['parsed']
    return AnalyzeResponse(
        tracks=parsed['tracks'],
        segments=parsed['segments'],
        total_points=parsed['total_points'],
        elevation_statistics=analysis['elevation_statistics'],
        distance=analysis['distance'],
        limits={
            'max_generated_waypoints': settings.max_generated_waypoints,
            'reverse_geocode_max_waypoints': settings.reverse_geocode_max_waypoints,
            'reverse_geocode_time_budget_s': settings.reverse_geocode_time_budget_s,
            'reverse_geocode_min_interval_s': settings.reverse_geocode_min_interval_s,
        },
        **analysis['source'],
    )


@router.post('/analyze', response_model=AnalyzeResponse, responses=_FILE_ERRORS)
async def analyze_endpoint(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> AnalyzeResponse:
    content = await _read_upload(file, settings)
    return await _analysis_response(content, file.filename or 'upload.gpx', settings)


@router.post(
    '/elevation',
    response_model=AnalyzeResponse,
    responses=_FILE_ERRORS,
    deprecated=True,
    description='Deprecated: identical to /analyze. Use /v1/gpx/analyze; this path will be removed '
    'in a future major version.',
)
async def elevation_endpoint(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> AnalyzeResponse:
    content = await _read_upload(file, settings)
    return await _analysis_response(content, file.filename or 'upload.gpx', settings)


NDJSON = 'application/x-ndjson'


def _event(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode('utf-8') + b'\n'


def progress_stream(
    gpx,
    waypoints: list,
    geocoder: NominatimReverseGeocoder | None,
    slots: threading.BoundedSemaphore | None,
    *,
    max_waypoints: int,
    time_budget_s: float,
    filename: str,
    report: dict | None = None,
) -> AsyncIterator[bytes]:
    """Start the lookup and output phase of generate-waypoints; return its NDJSON events.

    Events: ``start`` (planned lookups), one ``progress`` per lookup, then ``result``
    (the GPX and counts) or ``error``. The work runs in a dedicated thread, started
    here and not on first iteration, so it always runs to the end and always
    releases ``slots`` (the geocoding slot, or the parse slot without geocoding), even
    if the response body is never read. The thread feeds the event loop in order. When
    the client disconnects, Starlette closes the returned iterator, which makes the
    thread stop before its next lookup.
    Must be called from the event loop.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()
    total = min(len(waypoints), max_waypoints) if geocoder is not None else 0

    def emit(payload: dict | None) -> None:
        if stop.is_set():
            return  # the client is gone: nobody reads further events
        try:
            loop.call_soon_threadsafe(queue.put_nowait, payload)
        except RuntimeError:
            pass  # event loop closed (shutdown): nobody is listening

    def work() -> None:
        try:
            summary = None
            if geocoder is not None:
                summary = apply_reverse_geocoding(
                    waypoints,
                    geocoder,
                    max_waypoints=max_waypoints,
                    time_budget_s=time_budget_s,
                    on_progress=lambda done, planned, s: emit({
                        'type': 'progress', 'done': done, 'total': planned,
                        'resolved': s.resolved, 'unresolved': s.unresolved,
                    }),
                    should_stop=stop.is_set,
                )
            if stop.is_set():
                return  # client gone: nobody will read the result
            gpx_text = build_enriched_gpx_bytes(gpx, waypoints).decode('utf-8')
            emit({
                'type': 'result',
                'filename': filename,
                'waypoints_generated': len(waypoints),
                'total_distance_m': (report or {}).get('total_distance_m'),
                'distance_method_used': (report or {}).get('distance_method_used'),
                'reverse_geocoding': 'on' if summary is not None else 'off',
                'geocoding': None if summary is None else {
                    'resolved': summary.resolved,
                    'unresolved': summary.unresolved,
                    'skipped': summary.skipped,
                },
                'gpx': gpx_text,
            })
        except Exception:
            _LOGGER.exception('Waypoint generation failed while streaming')
            emit({'type': 'error', 'detail': 'Internal server error.'})
        finally:
            if slots is not None:
                slots.release()
            emit(None)  # end of stream

    threading.Thread(target=work, name='geocoding-stream', daemon=True).start()

    async def events() -> AsyncIterator[bytes]:
        try:
            yield _event({'type': 'start', 'total': total})
            while (payload := await queue.get()) is not None:
                yield _event(payload)
        finally:
            stop.set()

    return events()


async def refuse_unknown_fields(request: Request) -> None:
    """422 for a form field the endpoint does not declare.

    FastAPI ignores it, so a misspelled 'distance_metod' would silently leave the default.
    """
    known = {field.alias for field in request.scope['route'].dependant.body_params}
    unknown = [(name, value) for name, value in (await request.form()).multi_items() if name not in known]
    if unknown:
        raise RequestValidationError([
            {
                'type': 'extra_forbidden',
                'loc': ('body', name),
                'msg': 'Extra inputs are not permitted',
                'input': value if isinstance(value, str) else None,  # not the content of a file
            }
            for name, value in unknown
        ])


@router.post(
    '/generate-waypoints',
    response_class=GPXResponse,
    responses=_GENERATE_RESPONSES,
    dependencies=[Depends(refuse_unknown_fields)],
)
async def generate_waypoints_endpoint(
    request: Request,
    *,
    file: UploadFile = File(...),
    trail_prefix: str = Form(...),
    step_size: Annotated[PlainFloat, Form()],  # as a default, Form(...) drops the validator
    distance_method: str = Form('auto'),
    reverse_geocode: bool = Form(False),
    settings: Settings = Depends(get_settings),
) -> Response:
    content = await _read_upload(file, settings)
    filename = file.filename or 'upload.gpx'
    geocoder = get_geocoder(settings) if reverse_geocode else None
    slots = get_geocode_slots(settings) if geocoder is not None else None
    if slots is not None and not slots.acquire(blocking=False):
        # Refuse at once instead of queuing on the 1 request/s lock while holding a
        # thread-pool slot: one client cannot tie up geocoding or the pool.
        raise HTTPException(
            status_code=429,
            detail='A reverse-geocoding request is already running. Try again shortly, '
            'or generate without reverse geocoding.',
            headers={'Retry-After': str(GEOCODE_BUSY_RETRY_AFTER_S)},
        )

    report: dict = {}  # total distance and method, filled by generate_waypoints

    # Without geocoding, the parse slot is held from parsing to the end of the export,
    # because both need memory. With geocoding it is given back before the lookups, which
    # take minutes; the geocoding slot then bounds how many such requests reach the export.

    def prepare():
        # Blocking work (parsing, distances) runs off the event loop.
        analysis = analyze_gpx(content, filename, settings.max_points, settings.max_elements)
        gpx = analysis['gpx']
        parsed = analysis['parsed']
        validate_request_inputs(gpx, filename, trail_prefix, step_size)
        waypoints = generate_waypoints(
            parsed['points'],
            trail_prefix,
            step_size,
            distance_method=distance_method,
            segments=parsed['segment_points'],
            max_waypoints=settings.max_generated_waypoints,
            report=report,
        )
        return gpx, waypoints

    def geocode(waypoints) -> GeocodingSummary:
        return apply_reverse_geocoding(
            waypoints,
            geocoder,
            max_waypoints=settings.reverse_geocode_max_waypoints,
            time_budget_s=settings.reverse_geocode_time_budget_s,
        )

    if NDJSON in request.headers.get('accept', '').lower():
        # Streaming mode: errors in parsing, validation or generation are still
        # ordinary HTTP errors; only the lookup and output phase streams.
        held = slots

        def prepare_stream():
            nonlocal held
            if geocoder is not None:
                with parse_slot(settings):
                    return prepare()
            held = acquire_parse_slot(settings)
            return prepare()

        try:
            gpx, waypoints = await run_in_threadpool(prepare_stream)
        except BaseException:
            if held is not None:
                held.release()
            raise
        real_name, _ = _download_names(file.filename, step_size)
        return StreamingResponse(
            progress_stream(
                gpx, waypoints, geocoder, held,
                max_waypoints=settings.reverse_geocode_max_waypoints,
                time_budget_s=settings.reverse_geocode_time_budget_s,
                filename=real_name,
                report=report,
            ),
            media_type=NDJSON,
            headers={'X-Accel-Buffering': 'no', 'Cache-Control': 'no-store'},
        )

    def process() -> tuple[bytes, int, GeocodingSummary | None]:
        if geocoder is None:
            with parse_slot(settings):
                gpx, waypoints = prepare()
                return build_enriched_gpx_bytes(gpx, waypoints), len(waypoints), None
        with parse_slot(settings):
            gpx, waypoints = prepare()
        summary = geocode(waypoints)
        return build_enriched_gpx_bytes(gpx, waypoints), len(waypoints), summary

    try:
        gpx_bytes, waypoint_count, summary = await run_in_threadpool(process)
    finally:
        if slots is not None:
            slots.release()
    headers = {
        'Content-Disposition': _content_disposition(file.filename, step_size),
        'X-Waypoints-Generated': str(waypoint_count),
        'X-Reverse-Geocoding': 'on' if summary is not None else 'off',
        'X-Total-Distance-M': repr(report['total_distance_m']),
        'X-Distance-Method': report['distance_method_used'],
    }
    if summary is not None:
        headers['X-Geocoded-Resolved'] = str(summary.resolved)
        headers['X-Geocoded-Unresolved'] = str(summary.unresolved)
        headers['X-Geocoded-Skipped'] = str(summary.skipped)
    return GPXResponse(content=gpx_bytes, headers=headers)


@router.post('/distance', response_model=DistanceResponse, responses=_BODY_ERRORS)
async def distance_endpoint(payload: DistanceRequest) -> DistanceResponse:
    point1 = gpxpy.gpx.GPXTrackPoint(
        latitude=payload.point1.latitude,
        longitude=payload.point1.longitude,
        elevation=payload.point1.elevation,
    )
    point2 = gpxpy.gpx.GPXTrackPoint(
        latitude=payload.point2.latitude,
        longitude=payload.point2.longitude,
        elevation=payload.point2.elevation,
    )
    distance_m, method = calculate_3d_distance(
        point1,
        point2,
        distance_method=payload.distance_method,
        dataset_size=payload.dataset_size,
    )
    return DistanceResponse(
        distance_m=round(distance_m, 3),
        distance_km=round(distance_m / 1000, 6),
        distance_method_used=method,
    )
