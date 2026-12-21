
from __future__ import annotations

import re
import threading
import unicodedata
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
import gpxpy.gpx

from app.core.config import Settings, get_settings
from app.core.exceptions import GPXProcessingError
from app.models.schemas import AnalyzeResponse, DistanceRequest, DistanceResponse
from app.services.gpx_processing import (
    analyze_gpx,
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

_geocoder_lock = threading.Lock()
_geocoder: NominatimReverseGeocoder | None = None
_geocode_slots: threading.BoundedSemaphore | None = None
_parse_slots: threading.BoundedSemaphore | None = None
PARSE_BUSY_RETRY_AFTER_S = 10


def get_parse_slots(settings: Settings) -> threading.BoundedSemaphore:
    """Process-wide limit on GPX parses running at once (memory-bound work)."""
    global _parse_slots
    with _geocoder_lock:
        if _parse_slots is None:
            _parse_slots = threading.BoundedSemaphore(settings.max_concurrent_parses)
        return _parse_slots


def analyze_bounded(content: bytes, filename: str, settings: Settings) -> dict:
    """analyze_gpx under the parse limit; runs in the thread pool."""
    slots = get_parse_slots(settings)
    if not slots.acquire(timeout=settings.parse_wait_timeout_s):
        raise HTTPException(
            status_code=503,
            detail='The server is busy processing other GPX files. Try again shortly.',
            headers={'Retry-After': str(PARSE_BUSY_RETRY_AFTER_S)},
        )
    try:
        return analyze_gpx(content, filename, settings.max_points)
    finally:
        slots.release()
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
                raise GPXProcessingError(f'Reverse geocoding is misconfigured: {exc}') from exc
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


@router.post('/analyze', response_model=AnalyzeResponse)
async def analyze_endpoint(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> AnalyzeResponse:
    content = await _read_upload(file, settings)
    # Parsing is CPU-bound: run it in the thread pool so the event loop stays free.
    analysis = await run_in_threadpool(
        analyze_bounded, content, file.filename or 'upload.gpx', settings
    )
    parsed = analysis['parsed']
    return AnalyzeResponse(
        tracks=parsed['tracks'],
        segments=parsed['segments'],
        total_points=parsed['total_points'],
        elevation_statistics=analysis['elevation_statistics'],
    )


@router.post(
    '/elevation',
    response_model=AnalyzeResponse,
    deprecated=True,
    description='Deprecated: identical to /analyze. Use /v1/gpx/analyze; this path will be removed '
    'in a future major version.',
)
async def elevation_endpoint(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> AnalyzeResponse:
    content = await _read_upload(file, settings)
    # Parsing is CPU-bound: run it in the thread pool so the event loop stays free.
    analysis = await run_in_threadpool(
        analyze_bounded, content, file.filename or 'upload.gpx', settings
    )
    parsed = analysis['parsed']
    return AnalyzeResponse(
        tracks=parsed['tracks'],
        segments=parsed['segments'],
        total_points=parsed['total_points'],
        elevation_statistics=analysis['elevation_statistics'],
    )


@router.post('/generate-waypoints')
async def generate_waypoints_endpoint(
    file: UploadFile = File(...),
    trail_prefix: str = Form(...),
    step_size: float = Form(...),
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

    def process() -> tuple[bytes, int, GeocodingSummary | None]:
        # Blocking work (parsing, distances, rate-limited HTTP) runs off the event loop.
        analysis = analyze_bounded(content, filename, settings)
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
        )
        summary = None
        if geocoder is not None:
            summary = apply_reverse_geocoding(
                waypoints,
                geocoder,
                max_waypoints=settings.reverse_geocode_max_waypoints,
                time_budget_s=settings.reverse_geocode_time_budget_s,
            )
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
    }
    if summary is not None:
        headers['X-Geocoded-Resolved'] = str(summary.resolved)
        headers['X-Geocoded-Unresolved'] = str(summary.unresolved)
        headers['X-Geocoded-Skipped'] = str(summary.skipped)
    return Response(content=gpx_bytes, media_type='application/gpx+xml', headers=headers)


@router.post('/distance', response_model=DistanceResponse)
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
