"""Opt-in reverse geocoding of generated waypoints through a Nominatim endpoint.

Design reference: the Nominatim clients in ``nestrada88/gpx-wpt-tag-revgeo``
(Python) and ``nestrada88/trailone-gpx-android`` (Kotlin). Behaviour kept from
them: ``/reverse?format=jsonv2&addressdetails=0`` -> ``display_name``, a
process-wide lock with a minimum interval between requests, three attempts
with 1 s / 2 s backoff, and failures that never invalidate the GPX output.

Differences from the references, each closing a gap found in them:

* failures are never cached (the Python reference caches ``""`` after a
  failed lookup for the life of the process);
* only network errors, HTTP 429 and HTTP 5xx are retried; other HTTP errors
  stop at once (both references retry every non-2xx status);
* HTTPS is required, redirects are refused and the response body is capped
  (as in the Android client; the Python reference does none of these);
* an overall time budget and a waypoint cap bound the request duration.
"""

from __future__ import annotations

import functools
import http.client
import io
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

_LOGGER = logging.getLogger(__name__)

PUBLIC_NOMINATIM_HOST = 'nominatim.openstreetmap.org'
PUBLIC_NOMINATIM_MIN_INTERVAL_S = 1.0
MAX_RESPONSE_BYTES = 64 * 1024
# Characters XML 1.0 cannot hold; one in a place name would make the export fail.
_NOT_XML = re.compile('[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]')
DESCRIPTION_SEPARATOR = ' \u2014 '

# (url, headers, timeout_s, max_bytes) -> (http_status, body)
Transport = Callable[[str, dict, float, int], tuple[int, bytes]]


class GeocodingResponseError(Exception):
    """A response was received but cannot be used; retrying will not help."""


class _RetryableHTTPStatus(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f'HTTP {status}')
        self.status = status


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # urllib then raises HTTPError carrying the 3xx status


class _DeadlineReader(io.RawIOBase):
    """Reads a socket until a fixed moment. A socket timeout alone restarts with every
    piece received, so a server sending a few bytes at a time would never reach it."""

    def __init__(self, raw: io.RawIOBase, sock, deadline: float) -> None:
        self._raw = raw
        self._sock = sock
        self._deadline = deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int | None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('The reply took too long.')
        self._sock.settimeout(remaining)
        return self._raw.readinto(buffer)

    def close(self) -> None:
        self._raw.close()
        super().close()


class _DeadlineResponse(http.client.HTTPResponse):
    def __init__(self, sock, *args, deadline: float, **kwargs) -> None:
        super().__init__(sock, *args, **kwargs)
        self.fp = io.BufferedReader(_DeadlineReader(self.fp.detach(), sock, deadline))


class _DeadlineConnection:
    """Gives the whole reply, headers and body, ``timeout`` seconds from the start of the
    request. Connecting and the TLS handshake are limited by the socket timeout."""

    def __init__(self, *args, timeout: float, **kwargs) -> None:
        super().__init__(*args, timeout=timeout, **kwargs)
        self.response_class = functools.partial(_DeadlineResponse, deadline=time.monotonic() + timeout)


class _HTTPConnection(_DeadlineConnection, http.client.HTTPConnection):
    pass


class _HTTPSConnection(_DeadlineConnection, http.client.HTTPSConnection):
    pass


class _HTTPHandler(urllib.request.HTTPHandler):
    def do_open(self, http_class, req, **kwargs):
        return super().do_open(_HTTPConnection, req, **kwargs)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def do_open(self, http_class, req, **kwargs):
        return super().do_open(_HTTPSConnection, req, **kwargs)


_OPENER = urllib.request.build_opener(_RefuseRedirects(), _HTTPHandler(), _HTTPSHandler())


def urllib_transport(url: str, headers: dict, timeout_s: float, max_bytes: int) -> tuple[int, bytes]:
    """Default transport: one GET, no redirects, body capped at ``max_bytes``,
    the whole reply within ``timeout_s``."""
    request = urllib.request.Request(url, headers=headers, method='GET')
    try:
        with _OPENER.open(request, timeout=timeout_s) as response:
            body = response.read(max_bytes + 1)
            return response.status, body
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code, b''


def _validate_endpoint(endpoint: str) -> str:
    endpoint = endpoint.strip()
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme != 'https' or not parsed.hostname:
        raise ValueError('Reverse-geocoding endpoint must be a valid HTTPS URL.')
    return endpoint


def _require_coordinate(value: float, label: str, minimum: float, maximum: float) -> float:
    number = float(value)
    if not math.isfinite(number) or not (minimum <= number <= maximum):
        raise ValueError(f'{label} must be a finite number in [{minimum}, {maximum}].')
    return number


class NominatimReverseGeocoder:
    """Thread-safe, rate-limited Nominatim reverse geocoder with a success-only LRU cache."""

    def __init__(
        self,
        endpoint: str,
        user_agent: str,
        *,
        timeout_s: float = 10.0,
        min_interval_s: float = 1.0,
        max_attempts: int = 3,
        backoff_factor: float = 2.0,
        cache_size: int = 2048,
        accept_language: str = '',
        transport: Transport = urllib_transport,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.endpoint = _validate_endpoint(endpoint)
        if not user_agent.strip():
            raise ValueError('Reverse-geocoding User-Agent must not be empty.')
        if timeout_s <= 0:
            raise ValueError('Reverse-geocoding timeout must be greater than zero.')
        if max_attempts < 1:
            raise ValueError('Reverse-geocoding attempts must be at least 1.')
        if cache_size < 0:
            raise ValueError('Reverse-geocoding cache size must not be negative.')

        host = (urllib.parse.urlsplit(self.endpoint).hostname or '').lower()
        if host == PUBLIC_NOMINATIM_HOST:
            # The public server's usage policy allows at most 1 request per second.
            min_interval_s = max(min_interval_s, PUBLIC_NOMINATIM_MIN_INTERVAL_S)
        if min_interval_s < 0:
            raise ValueError('Reverse-geocoding interval must not be negative.')

        self.user_agent = user_agent.strip()
        self.timeout_s = timeout_s
        self.min_interval_s = min_interval_s
        self.max_attempts = max_attempts
        self.backoff_factor = backoff_factor
        self.cache_size = cache_size
        self.accept_language = accept_language.strip()
        self._transport = transport
        self._clock = clock
        self._sleep = sleep
        self._request_lock = threading.Lock()
        self._last_request_at: Optional[float] = None
        self._cache: OrderedDict[str, str] = OrderedDict()
        self._cache_lock = threading.Lock()

    # -- cache ---------------------------------------------------------
    @staticmethod
    def _cache_key(latitude: float, longitude: float) -> str:
        return f'{latitude:.7f},{longitude:.7f}'

    def _cache_get(self, key: str) -> Optional[str]:
        with self._cache_lock:
            if key not in self._cache:
                return None
            self._cache.move_to_end(key)
            return self._cache[key]

    def _cache_put(self, key: str, value: str) -> None:
        if self.cache_size == 0:
            return
        with self._cache_lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)

    # -- HTTP ----------------------------------------------------------
    def _build_url(self, latitude: float, longitude: float) -> str:
        query = urllib.parse.urlencode(
            {
                'format': 'jsonv2',
                'addressdetails': 0,
                'lat': f'{latitude:.7f}',
                'lon': f'{longitude:.7f}',
            }
        )
        separator = '&' if urllib.parse.urlsplit(self.endpoint).query else '?'
        return f'{self.endpoint}{separator}{query}'

    def _request_once(self, url: str) -> str:
        headers = {'User-Agent': self.user_agent, 'Accept': 'application/json'}
        if self.accept_language:
            headers['Accept-Language'] = self.accept_language

        with self._request_lock:
            if self._last_request_at is not None:
                delay = self.min_interval_s - (self._clock() - self._last_request_at)
                if delay > 0:
                    self._sleep(delay)
            try:
                status, body = self._transport(url, headers, self.timeout_s, MAX_RESPONSE_BYTES)
            finally:
                self._last_request_at = self._clock()

        if status == 429 or 500 <= status <= 599:
            raise _RetryableHTTPStatus(status)
        if not 200 <= status <= 299:
            raise GeocodingResponseError(f'HTTP {status}')
        if len(body) > MAX_RESPONSE_BYTES:
            raise GeocodingResponseError('Response exceeds the size limit.')
        try:
            data = json.loads(body.decode('utf-8'))
        except (ValueError, RecursionError) as exc:  # not UTF-8, not JSON, or nested too deeply
            raise GeocodingResponseError(f'Response is not valid JSON: {exc}') from exc
        if not isinstance(data, dict):
            raise GeocodingResponseError('Response must be a JSON object.')
        display_name = data.get('display_name')
        if not isinstance(display_name, str):
            return ''
        if _NOT_XML.search(display_name):
            raise GeocodingResponseError('Place name has characters that XML cannot hold.')
        return display_name.strip()

    def reverse(self, latitude: float, longitude: float) -> Optional[str]:
        """Return the place name for the coordinates, or ``None`` if unresolved.

        Log messages never contain the coordinates: they show where the user has been.
        Never raises for network or response problems; raises ``ValueError``
        only for coordinates outside the WGS84 range.
        """
        latitude = _require_coordinate(latitude, 'Latitude', -90.0, 90.0)
        longitude = _require_coordinate(longitude, 'Longitude', -180.0, 180.0)
        key = self._cache_key(latitude, longitude)
        cached = self._cache_get(key)
        if cached is not None:
            return cached or None

        url = self._build_url(latitude, longitude)
        for attempt in range(1, self.max_attempts + 1):
            try:
                place = self._request_once(url)
            except GeocodingResponseError as exc:
                _LOGGER.warning('Reverse geocoding: unusable response: %s', exc)
                return None
            except (_RetryableHTTPStatus, http.client.HTTPException, OSError) as exc:
                if attempt >= self.max_attempts:
                    _LOGGER.warning(
                        'Reverse geocoding failed after %d attempts: %s',
                        self.max_attempts, exc,
                    )
                    return None
                delay = self.backoff_factor ** (attempt - 1)
                _LOGGER.warning(
                    'Reverse geocoding attempt %d/%d failed: %s; retrying in %.1f s.',
                    attempt, self.max_attempts, exc, delay,
                )
                self._sleep(delay)
                continue

            # A successful answer (including "no place here") is cached; failures are not.
            self._cache_put(key, place)
            return place or None
        return None


@dataclass(frozen=True)
class GeocodingSummary:
    resolved: int
    unresolved: int
    skipped: int


def apply_reverse_geocoding(
    waypoints: Sequence,
    geocoder: NominatimReverseGeocoder,
    *,
    max_waypoints: int,
    time_budget_s: float,
    clock: Callable[[], float] = time.monotonic,
    on_progress: Callable[[int, int, GeocodingSummary], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> GeocodingSummary:
    """Append the resolved place name to each waypoint's description, in order.

    Waypoints beyond ``max_waypoints``, reached after ``time_budget_s`` has
    elapsed, or reached after ``should_stop()`` returns true, are left unchanged
    and counted as skipped. Geometry, names and order are never modified.
    ``on_progress(done, total, summary)`` is called after each attempted lookup;
    ``total`` is the number of waypoints that will be attempted at most.
    """
    resolved = unresolved = skipped = 0
    total = min(len(waypoints), max_waypoints)
    started = clock()
    for index, waypoint in enumerate(waypoints):
        if (
            index >= max_waypoints
            or clock() - started >= time_budget_s
            or (should_stop is not None and should_stop())
        ):
            skipped += 1
            continue
        place = geocoder.reverse(waypoint.latitude, waypoint.longitude)
        if place:
            label = (waypoint.description or '').strip()
            waypoint.description = f'{label}{DESCRIPTION_SEPARATOR}{place}' if label else place
            resolved += 1
        else:
            unresolved += 1
        if on_progress is not None:
            on_progress(
                resolved + unresolved,
                total,
                GeocodingSummary(resolved=resolved, unresolved=unresolved, skipped=skipped),
            )
    return GeocodingSummary(resolved=resolved, unresolved=unresolved, skipped=skipped)
