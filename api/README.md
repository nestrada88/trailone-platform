# TrailOne GPX API

FastAPI service behind the TrailOne GPX Toolkit: it parses and validates GPX uploads, computes track and elevation statistics, and returns a GPX 1.1 file enriched with distance markers and key trail points. The root [README](../README.md) covers running the whole application, limits, configuration and the web interface.

## Layout

- `app/main.py`: application, middleware (request-body limit, CORS) and exception handlers
- `app/api/routes.py`: the `/v1/gpx` endpoints
- `app/core/`: settings (`config.py`), body-size middleware (`body_limit.py`), exception handling (`exceptions.py`), logging (`logging.py`)
- `app/models/schemas.py`: request and response models
- `app/services/gpx_processing.py`: parsing, validation, statistics, waypoint generation and GPX output
- `app/services/reverse_geocoding.py`: optional Nominatim place names
- `tests/`: test suite (no external network access)
- `requirements.txt`: dependency ranges; `requirements.lock`: exact versions with hashes, used by the `Dockerfile`
- `requirements-dev.txt`: test dependencies; `pyproject.toml`: project and ruff settings

## Run

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

The API listens on http://localhost:8000; interactive documentation is at http://localhost:8000/docs (the page loads its scripts and styles from `cdn.jsdelivr.net`).

## Endpoints

- `GET /v1/gpx/health/live`
- `GET /v1/gpx/health/ready`
- `POST /v1/gpx/analyze`: track counts, elevation statistics (`null` without elevation data), start and end, bounds, recorded times, distances, segment gaps and the generation limits in effect
- `POST /v1/gpx/elevation`: deprecated, identical to `/analyze`
- `POST /v1/gpx/generate-waypoints`: GPX 1.1 download with generated waypoints; with `Accept: application/x-ndjson`, a stream of progress lines while place names are looked up, then the result (see the root README, "Progress while geocoding")
- `POST /v1/gpx/distance`: 3D distance between two points, in metres and kilometres, with the method used; an optional `dataset_size` above 50,000 makes `auto` choose `haversine` (see the root README)

Responses: 200 with the GPX file (or the NDJSON stream when requested), 400 for invalid input (with a message), 413 for a request body over 21 MiB, 422 for a missing or malformed field, or one `/distance` or `/generate-waypoints` does not know (`detail` is a list, not a message), 429 when a reverse-geocoding request is already running, 503 when the server is busy processing other files, 500 with a generic message for server faults (details are logged; with `TRAILONE_DEBUG=true` the response is the traceback) and, when a reverse-geocoding setting is wrong, for requests with `reverse_geocode=true`.

### Analyze

```bash
curl -X POST -F "file=@trail.gpx" http://localhost:8000/v1/gpx/analyze
```

### Generate waypoint-enriched GPX

```bash
curl -X POST \
  -F "file=@trail.gpx" \
  -F "trail_prefix=LCST" \
  -F "step_size=1" \
  -F "distance_method=auto" \
  http://localhost:8000/v1/gpx/generate-waypoints \
  --output lcst_waypoints.gpx
```

Add `-F "reverse_geocode=true"` to append Nominatim place names to the waypoint descriptions (off by default). See the root README, section "Reverse geocoding (optional)", for behaviour, response headers and `TRAILONE_REVERSE_GEOCODE_*` settings.

## Tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests
```

The tests use a fake transport and a local HTTP server; they make no external network requests.

## Dependencies

After changing `requirements.txt`, regenerate the lock (requires [uv](https://docs.astral.sh/uv/)):

```bash
uv pip compile requirements.txt --universal --python-version 3.11 --generate-hashes --no-header -o requirements.lock
```
