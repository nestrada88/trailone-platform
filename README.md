# TrailOne GPX Toolkit

TrailOne is a full-stack web application for working with GPX hiking and trail data. It lets you upload a GPX file, validate and analyze the route, and generate a new GPX file enriched with distance-based waypoints and key trail markers.

## What this solution does

The application has two main parts:

- A FastAPI backend that parses GPX files, validates them, computes elevation and distance metrics, and generates enriched GPX output.
- A React + Vite frontend that guides you from upload to download and independently checks every result: it reads your file itself, computes its own values and blocks the export when a check fails.

This makes the workflow suitable for trail planning, route review, and creating navigational marker files for hiking routes. The checks confirm that the output matches your file, not that a route is safe, legal, accessible or passable; verify navigation in the field.

## Main features

- Upload and validate GPX files
- Analyze route structure and track statistics
- Calculate cumulative 3D distance along the route
- Generate waypoints at fixed kilometer intervals
- Add special markers for:
  - trail head
  - trail end
  - highest point
  - lowest point
  - halfway point
- Optionally append Nominatim place names to waypoint descriptions (reverse geocoding, off by default)
- Check the result against an independent computation in the browser before export
- Download the enriched GPX file directly from the browser
- Expose the same functionality through a REST API for scripting or integration

## Project structure

- [api/app/main.py](api/app/main.py) — FastAPI application entry point
- [api/app/api/routes.py](api/app/api/routes.py) — API endpoints for health, analysis, waypoint generation, and distance calculation
- [api/app/services/gpx_processing.py](api/app/services/gpx_processing.py) — GPX parsing, validation, statistics, and waypoint generation logic
- [api/app/services/reverse_geocoding.py](api/app/services/reverse_geocoding.py) — optional Nominatim place names
- [api/app/core/config.py](api/app/core/config.py) — API settings and their defaults
- [api/tests/](api/tests) — backend tests
- [frontend/src/components/GuidedGPXWorkflow.tsx](frontend/src/components/GuidedGPXWorkflow.tsx) — browser UI: import, configure, generate, review and export
- [frontend/src/api/client.ts](frontend/src/api/client.ts) — frontend client for calling the API
- [frontend/src/verify/](frontend/src/verify) — the browser's independent computations, checks and tolerances
- [scripts/](scripts) — verification fixtures and palette generation
- [docker-compose.yml](docker-compose.yml) — container orchestration for API and frontend

The API has its own [README](api/README.md).

## Prerequisites

To run the application locally, you need:

- Docker Desktop or Docker Engine with Docker Compose
- Optional for local development:
  - Python 3.11+
  - Node.js 22.22.2 or later in the 22 line, or 24.15 or later in the 24 line (the frontend tests need these versions; 18 and 20 are end of life)

## Running with Docker Compose

The simplest way to run the full solution is with Docker.

### Start the application

```bash
docker compose up --build
```

### Access the application

- Frontend: http://localhost:81
- API documentation: http://localhost:8000/docs (your browser loads the page's scripts and styles from `cdn.jsdelivr.net`, so it needs internet access; `http://localhost:8000/openapi.json` does not)
- API health endpoint: http://localhost:81/v1/gpx/health/ready

Port 81 is published on every network interface of the host, so other machines on your network can open the application and call the API through it, without authentication. To keep it on this machine, change `"81:80"` to `"127.0.0.1:81:80"` in `docker-compose.yml`.

### Stop the application

```bash
docker compose down
```

## Running locally without Docker

### Backend

```bash
cd api
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

The API will be available at http://localhost:8000.

### Frontend

```bash
cd frontend
npm ci
npm run dev
```

The frontend will be available at http://localhost:5173. The Vite dev server forwards `/v1/*` requests to the API at `http://127.0.0.1:8000`, as nginx does in Docker; set `VITE_API_PROXY_TARGET` to use another address.

The dev server listens on every network interface, so other machines on your network can reach it and, through it, the API. To keep it on this machine, run `npm run dev -- --host 127.0.0.1` and open http://127.0.0.1:5173.

## Development checks

There is no CI, so run the checks locally. Set up both parts first (Python 3.11, the version in the Docker image, in the virtual environment above):

```bash
pip install -r api/requirements.txt -r api/requirements-dev.txt
(cd frontend && npm ci)
```

Then, from the repository root:

```bash
(cd api && python -m pytest tests)                # backend tests
(cd frontend && npm test && npm run build)        # frontend tests, type check and build
python scripts/gen_verify_fixtures.py --check     # verification fixtures are current
python scripts/sync_palette.py --check            # generated CSS matches the palettes
```

The tests make no external network requests, and the frontend tests (Vitest with jsdom) need no browser.

## Using the web interface

The interface has five stages. Every value it shows is checked against an independent reading of your file in the browser, and a failed check blocks the next stage.

1. **Import** – select a GPX file and click “Validate GPX”. The API analyses it; the browser reads the same file itself and runs the import checks (points, segments, elevation coverage, start/end, bounds, times, gaps, distances).
2. **Configure** – review the source track (distance, ascent/descent, elevation coverage, segment gaps, start/end, bounds, recorded time, existing waypoints), then set:
   - a trail prefix (3–6 uppercase letters, for example `LCST`);
   - an interval in kilometres (for example `1`);
   - a distance method: `auto` (geodesic up to 50,000 points, haversine above), `geodesic` or `haversine`;
   - optionally, reverse geocoding (online; at least 1 second per waypoint).

   The estimate shows the method used, the number of markers and waypoints, and the place-name lookups, before anything is generated. An interval that would exceed the waypoint maximum is blocked, with the smallest interval that fits, rounded up to a whole metre.
3. **Generate** – the API creates the enriched GPX; nothing is downloaded yet. The browser then runs the review checks and shows “Checking…” until they end. They run in short slices, so the page keeps responding; on a very large track it can still pause for a moment, because the browser cannot interrupt the parsing of one file or the drawing of the views.
4. **Review** – the review checks compare the output with the source: every track point (latitude, longitude, elevation, time) and every original waypoint and route unchanged, with all their fields; track names, links, point details and extensions, and the file's own metadata, kept (R18, R19); the count, names, descriptions and positions of every generated marker against the browser's own computation; markers on the track. All markers are listed. Two views draw the verified data, with no map service and nothing fetched: an **elevation profile** (elevation against distance along the track; the line breaks at segment gaps and wherever a point has no elevation; peaks and dips are kept exactly when a long track is reduced to the screen width) and a **track plot** (the route to scale, north up, in an azimuthal equidistant projection on WGS-84, continuous across 180° and near the poles; dashed lines join segment gaps). Hovering a waypoint in either view or in the table highlights it everywhere. Confirmation is possible only when no check fails.
5. **Export** – download the file. Its SHA-256 is shown so the saved copy can be compared with `sha256sum`.

Tolerances (`frontend/src/verify/tolerance.ts`): values copied from the file must match exactly; computed marker positions and elevations within 0.5 m; distances within 0.01 %; elevation statistics within 0.005 m, because the API rounds them to 0.01 m. The number of markers comes from the browser's own distance; only a marker within rounding (one part in 10⁹) of the very end of the track may be present or absent.

Markers are placed on the path the distance method measures: the WGS-84 geodesic for `geodesic`, the great circle for `haversine` (elevation is interpolated linearly). This holds across 180° of longitude and near the poles; the review checks (R14–R16) confirm it for every marker. Two consecutive track points on opposite sides of the Earth (within about 640 m of exactly opposite) have no usable great circle between them, so generation with `haversine` is refused with HTTP 400; `geodesic` works. When a point has no elevation, the distance to its neighbours is horizontal only, and a marker beside it has no elevation.

## Using the REST API

The backend exposes the following endpoints:

- `GET /v1/gpx/health/live`
- `GET /v1/gpx/health/ready`
- `POST /v1/gpx/analyze`
- `POST /v1/gpx/elevation`
- `POST /v1/gpx/generate-waypoints`
- `POST /v1/gpx/distance`

### Health check

```bash
curl http://localhost:8000/v1/gpx/health/ready
```

### Analyze a GPX file

```bash
curl -X POST \
  -F "file=@trail.gpx" \
  http://localhost:8000/v1/gpx/analyze
```

The response includes the track summary and elevation statistics, plus: points with elevation, waypoints already in the file, start and end point, bounds, recorded times (UTC, and a time without an offset is read as UTC) with the number of timestamps that go backwards, distances (`haversine` always; `geodesic` up to 50,000 points) with the segment-gap count and length, and the generation limits in effect.

`POST /v1/gpx/elevation` returns the same response and is deprecated; use `/v1/gpx/analyze`.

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

The response headers `X-Total-Distance-M` and `X-Distance-Method` give the track distance the markers were placed on and the method used; `X-Waypoints-Generated` gives the number of waypoints added. A form field the endpoint does not know, such as `distance_metod`, is refused with HTTP 422 instead of being ignored.

### Errors

| Status | Meaning |
|---|---|
| 400 | The file or a parameter value is not accepted; `detail` is a message |
| 413 | The request body is over the limit |
| 422 | A field is missing or malformed (for example no `trail_prefix`, a `step_size` that is not a number, or a latitude of 95 or an elevation of `NaN` or 9001 m, or a misspelled field such as `elev`, or an unknown `distance_method`, sent to `/distance`, or a form field that `/generate-waypoints` does not know); `detail` is a list with one entry per problem, not a message |
| 429 | A reverse-geocoding request is already running, or the nginx rate limit was reached |
| 500 | Server fault; `detail` is a generic message (see `TRAILONE_DEBUG` for the exception). If a reverse-geocoding setting is wrong, `detail` says that geocoding is unavailable and the API log has the reason |
| 503 | The server is busy processing other files |

### Reverse geocoding (optional)

Set `reverse_geocode=true` to append a place name from a Nominatim server to each generated waypoint's `<desc>`, for example `Trail Head — El Crucero, Managua, Nicaragua`. It is off by default and makes no network request unless enabled.

**Privacy:** when enabled, the API sends the latitude and longitude of the generated waypoints (7 decimals) to the server in `TRAILONE_REVERSE_GEOCODE_URL`, by default the public `nominatim.openstreetmap.org`. These show where the track goes. The file itself is never sent.

```bash
curl -X POST \
  -F "file=@trail.gpx" \
  -F "trail_prefix=LCST" \
  -F "step_size=1" \
  -F "reverse_geocode=true" \
  http://localhost:8000/v1/gpx/generate-waypoints \
  --output lcst_waypoints.gpx
```

Behaviour:

- One request per distinct waypoint coordinate when the lookup succeeds (a failed one is repeated, with its retries, for each waypoint at that coordinate), at least 1 second apart (the public `nominatim.openstreetmap.org` server is never queried faster than 1 request per second, whatever the configuration). The limit is shared by all requests in one API process.
- Network errors, broken HTTP replies, replies not complete within `TRAILONE_REVERSE_GEOCODE_TIMEOUT_S`, HTTP 429 and HTTP 5xx are retried up to 3 attempts (1 s, 2 s backoff); other HTTP errors are not retried. HTTPS is required (another address makes a geocoding request fail with HTTP 500), redirects are refused, and responses over 64 KiB, unreadable JSON and place names with characters that XML cannot hold are rejected.
- A failed lookup is logged with its reason, never with the coordinates.
- Successful answers are cached in memory (LRU); failures are not cached.
- A waypoint whose place cannot be resolved keeps its original description; geocoding failures never fail the request.
- At most `TRAILONE_REVERSE_GEOCODE_MAX_CONCURRENT` geocoding requests (default 1) run at once per API process; another is refused at once with HTTP 429 and `Retry-After: 30`. Requests without geocoding are not affected.
- At most `TRAILONE_REVERSE_GEOCODE_MAX_WAYPOINTS` waypoints are geocoded, and none once `TRAILONE_REVERSE_GEOCODE_TIME_BUDGET_S` has elapsed; the rest are counted as skipped.

Response headers: `X-Reverse-Geocoding` (`on`/`off`) and, when on, `X-Geocoded-Resolved`, `X-Geocoded-Unresolved` and `X-Geocoded-Skipped`.

#### Progress while geocoding

Geocoding takes at least 1 second per waypoint. The web interface shows a progress bar (`Looking up place names: x of N`, plus elapsed time) during this phase. API clients get the same progress by sending `Accept: application/x-ndjson`: the response is then a stream of JSON lines instead of the GPX file.

```bash
curl -N -X POST \
  -H "Accept: application/x-ndjson" \
  -F "file=@trail.gpx" -F "trail_prefix=LCST" -F "step_size=1" -F "reverse_geocode=true" \
  http://localhost:8000/v1/gpx/generate-waypoints
```

```text
{"type": "start", "total": 12}
{"type": "progress", "done": 1, "total": 12, "resolved": 1, "unresolved": 0}
...
{"type": "result", "filename": "trail_1.0_wpt.gpx", "waypoints_generated": 12, "total_distance_m": 7421.3, "distance_method_used": "geodesic", "reverse_geocoding": "on", "geocoding": {"resolved": 11, "unresolved": 1, "skipped": 0}, "gpx": "<?xml ..."}
```

- `start` gives the number of lookups planned (0 without reverse geocoding); one `progress` line follows each lookup; the last line is `result` (the GPX as a JSON string, with the counts that the plain response sends in headers) or `error` (`{"type": "error", "detail": "..."}`).
- Invalid input, oversized files, busy limits and a wrong geocoding setting are still reported as ordinary HTTP errors (400, 413, 422, 429, 500, 503) before the stream starts.
- If the client disconnects, the remaining lookups are not made. Without streaming they still are, and until they end another geocoding request gets HTTP 429.
- Without that `Accept` header the response is unchanged (`application/gpx+xml`).

Place names are © OpenStreetMap contributors, available under the ODbL. Review the [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/) before using the public server; for heavier use, point `TRAILONE_REVERSE_GEOCODE_URL` at your own instance.

### Calculate distance between two points

```bash
curl -X POST http://localhost:8000/v1/gpx/distance \
  -H "Content-Type: application/json" \
  -d '{
    "point1": {"latitude": 40.0, "longitude": -3.0, "elevation": 100.0},
    "point2": {"latitude": 40.01, "longitude": -3.01, "elevation": 120.0},
    "distance_method": "auto"
  }'
```

Elevations are optional and follow the same range as a file's track points, -1000 to 9000 m; if either is missing, the distance is horizontal only. `distance_method` is optional too (`auto` by default). Here `auto` means `geodesic`, unless you also send `dataset_size` (an integer of 2 or more, the number of points in the track the pair belongs to) above 50,000, which makes it `haversine` as for a whole track. A field the endpoint does not know, such as `elev`, is refused with HTTP 422.

The response gives the 3D distance in metres and kilometres, and the method used:

```json
{"distance_m": 1400.848, "distance_km": 1.400848, "distance_method_used": "geodesic"}
```

## Input requirements

The GPX uploader expects:

- a valid GPX 1.0 or 1.1 file with a `.gpx` extension (any letter case), encoded in UTF-8. The file is always read as UTF-8, also when its first line names another encoding, so a UTF-8 file with a wrong label keeps its accented text; a file really saved in another encoding, such as ISO-8859-1 with accents, is refused
- no XML entity declarations (`<!ENTITY …>`), which GPX does not use: a small file could expand to gigabytes. The built-in ones, such as `&amp;`, and character references, such as `&#233;`, are accepted
- at least one track; every track in the file needs a segment and every segment a point, so one empty track or segment gets the whole file refused
- at least one track segment with two or more points
- latitude from -90 to 90 and longitude from -180 to 180 for every track point, waypoint and route point; one outside gets the whole file refused
- elevation is optional; when present it must be between -1000 and 9000 m (checked for every track point)
- plain numbers: `1_0` or digits of another script, which Python would read as a number, get the whole file refused
- a real number wherever a track point, waypoint or route point has `<ele>`, `<magvar>`, `<geoidheight>`, `<hdop>`, `<vdop>`, `<pdop>` or `<ageofdgpsdata>`; `nan`, `inf` or a number too large to store gets the whole file refused, because GPX 1.1 cannot hold them
- a whole number in `<sat>`, `<dgpsid>` and in the `<number>` of a route or track, and one of `none`, `2d`, `3d`, `dgps` or `pps` in `<fix>` (`3` is accepted too); anything else gets the whole file refused
- a readable `<time>` wherever a track point, waypoint or route point has one, such as `2026-01-31T08:30:00Z`; a date alone, a leap second (`23:59:60`) or a time outside the years 1 to 9999 in UTC gets the whole file refused, because it could not be kept in the output. An empty `<time>` counts as no time, and an empty `<ele>`, `<name>` or `<desc>` as none, in the API and in the browser checks

Waypoint generation also needs:

- a trail prefix of 3–6 uppercase letters (`trail_prefix`)
- an interval above 0 and up to 100 km (`step_size`); below 0.000001 km (1 mm) marker names repeat, because they have at most six decimals

The output is always GPX 1.1. For GPX 1.0 input, what 1.1 has no element for is moved into `<extensions>` of the same element, with its text unchanged: track-point `<speed>` and `<course>` into Garmin `TrackPointExtension` v2 (`gpxtpx:speed`, `gpxtpx:course`; a value already in such an extension is kept); waypoint and route-point `<speed>` and `<course>` as the GPX 1.0 elements themselves (`gpx10:` namespace); private elements from other namespaces, or from none, unchanged. The review check R17 confirms each value, and each private element with everything inside it. XML is parsed with Python's standard library on every install (gpxpy would otherwise switch to lxml when it is present).

Limits:

- maximum GPX file size: **20.0 MiB** (20,971,520 bytes), the same through the web interface (port 81) and the API (port 8000); a larger file is rejected with HTTP 400 and a message naming the limit
- maximum points: 200,000, counting track points, waypoints and route points together (`TRAILONE_MAX_POINTS`); a file with more is refused before it is fully parsed
- maximum XML elements of every kind: 1,000,000 (`TRAILONE_MAX_ELEMENTS`), checked in the same way; a 20 MiB recording with heart rate, cadence and temperature on every point has about 650,000
- at most 2 GPX files are processed at once per API process, from parsing to the finished output (`TRAILONE_MAX_CONCURRENT_PARSES`); a request with reverse geocoding gives its place back before the lookups, and `TRAILONE_REVERSE_GEOCODE_MAX_CONCURRENT` limits those; further requests wait up to 30 s (`TRAILONE_PARSE_WAIT_TIMEOUT_S`) and then get HTTP 503 with `Retry-After`
- maximum generated waypoints per request: 5,000 (`TRAILONE_MAX_GENERATED_WAYPOINTS`); a smaller step is refused with HTTP 400 naming the smallest step that fits the track, rounded up to a whole metre

The file limit is set by `TRAILONE_MAX_UPLOAD_SIZE_BYTES`. The whole request body is limited to 21 MiB, which leaves room for multipart encoding: by nginx (`client_max_body_size 21m` in [frontend/nginx.conf](frontend/nginx.conf)) and by the API itself (`TRAILONE_MAX_REQUEST_BODY_BYTES`), which refuses a larger body with HTTP 413 before reading it.

To raise the file limit, change all of these together, or uploads fail:

- `TRAILONE_MAX_UPLOAD_SIZE_BYTES` and `TRAILONE_MAX_REQUEST_BODY_BYTES` (leave 1 MiB between them)
- `client_max_body_size` in `frontend/nginx.conf`, and the byte count in its 413 message
- `MAX_UPLOAD_BYTES` in `frontend/src/api/client.ts`, and the “20 MiB” text in `frontend/src/components/GuidedGPXWorkflow.tsx`

Then rebuild the images and update the limit tests and both READMEs.

## Configuration

The backend uses environment variables with the `TRAILONE_` prefix. The defaults are defined in [api/app/core/config.py](api/app/core/config.py).

Settings are read once when the API process starts (all of them, including the reverse-geocoding ones); restart the API after changing any value. A value of the wrong type or outside the range given below stops the API from starting, and its log names the setting. A wrong `TRAILONE_REVERSE_GEOCODE_URL` or an empty `TRAILONE_REVERSE_GEOCODE_USER_AGENT` does not: only requests with reverse geocoding then fail, with HTTP 500.

General settings:

| Variable | Default | Meaning |
|---|---|---|
| `TRAILONE_APP_NAME` | `TrailOne GPX API` | Name shown in the API documentation and by `/health/ready` |
| `TRAILONE_APP_VERSION` | `1.0.0` | Version shown in the same places |
| `TRAILONE_DEBUG` | `false` | Answers HTTP 500 with the full traceback instead of the generic message; leave it off except while debugging |
| `TRAILONE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`; any other value counts as `INFO` |
| `TRAILONE_MAX_UPLOAD_SIZE_BYTES` | `20971520` | GPX file limit (20 MiB); see [Input requirements](#input-requirements) before raising it |
| `TRAILONE_MAX_REQUEST_BODY_BYTES` | `22020096` | Whole request body (21 MiB), above 0; keep equal to nginx `client_max_body_size` |
| `TRAILONE_MAX_POINTS` | `200000` | Track points, waypoints and route points per file, together |
| `TRAILONE_MAX_ELEMENTS` | `1000000` | XML elements of every kind per file, above 0 |
| `TRAILONE_MAX_GENERATED_WAYPOINTS` | `5000` | Waypoints generated per request, 5 or more |
| `TRAILONE_MAX_CONCURRENT_PARSES` | `2` | GPX files processed at once per process, 1 or more |
| `TRAILONE_PARSE_WAIT_TIMEOUT_S` | `30` | Seconds to wait for a free place before HTTP 503, above 0 |

Reverse geocoding settings:

| Variable | Default | Meaning |
|---|---|---|
| `TRAILONE_REVERSE_GEOCODE_URL` | `https://nominatim.openstreetmap.org/reverse` | Nominatim `/reverse` endpoint (HTTPS only) |
| `TRAILONE_REVERSE_GEOCODE_USER_AGENT` | `TrailOne-GPX-Platform/1.0 (+https://github.com/nestrada88/trailone-platform)` | Identifying User-Agent required by Nominatim |
| `TRAILONE_REVERSE_GEOCODE_ACCEPT_LANGUAGE` | empty | Optional `Accept-Language`, for example `es` |
| `TRAILONE_REVERSE_GEOCODE_TIMEOUT_S` | `10` | Seconds for one request, including the whole reply; above 0, at most 60 |
| `TRAILONE_REVERSE_GEOCODE_MIN_INTERVAL_S` | `1.0` | Minimum seconds between requests, 0 or more (never below 1.0 for the public server) |
| `TRAILONE_REVERSE_GEOCODE_MAX_ATTEMPTS` | `3` | Attempts per coordinate (1–5) |
| `TRAILONE_REVERSE_GEOCODE_CACHE_SIZE` | `2048` | In-memory cache entries, 0 or more (0 disables) |
| `TRAILONE_REVERSE_GEOCODE_MAX_WAYPOINTS` | `200` | Waypoints geocoded per request, 1 or more |
| `TRAILONE_REVERSE_GEOCODE_MAX_CONCURRENT` | `1` | Geocoding requests in progress at once per process, 1 or more; further ones get HTTP 429 |
| `TRAILONE_REVERSE_GEOCODE_TIME_BUDGET_S` | `240` | Seconds of geocoding per request, above 0; keep below the nginx `proxy_read_timeout` (300 s) |

### Setting values

With Docker Compose, variables exported in your shell or written to a `.env` file do not reach the API container. Create `docker-compose.override.yml` next to `docker-compose.yml`; Compose merges it automatically:

```yaml
services:
  api:
    environment:
      TRAILONE_LOG_LEVEL: DEBUG
```

Then run `docker compose up --build` again.

Without Docker, export the variables before starting the API, or put them in a `.env` file in the directory you start it from (`api/`):

```bash
export TRAILONE_LOG_LEVEL=DEBUG
```

## Expected output

When waypoint generation succeeds, the downloaded GPX file contains:

- the original tracks, routes and waypoints preserved from the uploaded GPX, with every link and extension, written as GPX 1.1. Unusual details are kept too: a link without an address, and extension elements without a namespace, which stay without one although GPX 1.1 asks for one. These things are written differently or left out:
  - a longitude of exactly +180 is written as -180, the same meridian, because GPX 1.1 allows only -180 ≤ longitude < 180
  - times are kept to the microsecond (further digits are cut, and the browser checks compare them at that precision) and coordinates to double precision (about 15 significant digits)
  - numbers are written anew with the same value, so `1.10` becomes `1.1` and a latitude of `12` becomes `12.0`
  - elements that GPX does not define where they stand, such as `<speed>` or another program's element directly in a GPX 1.1 track point instead of in its `<extensions>`, are not exported; review check R18 names them, at every level of the file
  - XML comments, processing instructions and attributes that GPX does not define, such as `xsi:schemaLocation`, are not exported, and no check names them
- distance markers at the requested interval, named `PREFIX_KM001`, `PREFIX_KM002`, … for whole-km steps and `PREFIX_KM000.5`, `PREFIX_KM001.0`, … for fractional steps, with at most six decimals (an exact half rounds up, so a 0.0078125 km step starts at `PREFIX_KM000.007813`; the position still uses the exact step); distance is measured within each track segment, so gaps between segments are not counted
- markers for the trail head (`PREFIX_TH`), trail end (`PREFIX_TE`) and halfway point (`PREFIX_MP`), plus the highest (`PREFIX_HE`) and lowest (`PREFIX_LE`) point when the track has elevation data. Files exported before this naming use `HLF`, `HGH`, `LWT` and two-digit kilometres; they are not changed when uploaded again
- the uploaded file's own metadata:
  - kept: name, description, author, copyright, links, keywords and extensions; a missing name, description or author gets a TrailOne default; a missing copyright stays missing. An author email or a link that lacks an attribute GPX 1.1 requires is written with that attribute empty (`domain=""`), never with a made-up value
  - replaced: the creator (TrailOne GPX Toolkit), the metadata time (when the file was generated) and the bounds (computed from every point and waypoint in the output)
  - always added: a link to TrailOne on Wikiloc, unless the file already has it, and TrailOne's own keywords after the file's
- when reverse geocoding is enabled, a place name appended to each resolved waypoint description

The download name is the upload name with the step size appended (for example `Volcán_1.0_wpt.gpx`); it is sent in `Content-Disposition` as `filename*` (UTF-8) with an ASCII `filename` fallback.

## Troubleshooting

- If the frontend cannot reach the API, confirm that both Docker services are running and that the frontend is using the same-origin proxy path.
- If uploads fail, verify that the file is a valid GPX file and no larger than 20.0 MiB. HTTP 413 means the whole request body exceeded 21 MiB and was refused before being read, by nginx (`client_max_body_size` in `frontend/nginx.conf`) or by the API (`TRAILONE_MAX_REQUEST_BODY_BYTES`).
- HTTP 429 means the per-client rate limit in nginx was reached, or a reverse-geocoding request is already running; wait and retry (the API sends `Retry-After`).
- HTTP 422 means a form or JSON field is missing or malformed; `detail` lists each one.
- HTTP 500 answers with a generic message, unless `TRAILONE_DEBUG` is on; the API log has the error and its traceback. If the message says reverse geocoding is unavailable, find the reason in the API log and correct the `TRAILONE_REVERSE_GEOCODE_*` setting, or generate without it.
- If the API returns validation errors, check that the GPX file contains track points and that the coordinates are valid.
- If you want to inspect the API behavior interactively, open the Swagger UI at http://localhost:8000/docs.

## Notes

- The frontend proxies `/v1/*` requests to the API over the Docker network, so browser requests do not need manual CORS configuration.
- nginx tells the browser to check the page for a new version on every visit, and to keep the built files under `/assets/`, whose names change with their content. After an update, reload any tab that is still open.
- nginx limits `/v1/*` to 60 requests per minute per client address, with bursts of 30; above that it answers HTTP 429. Behind another reverse proxy all clients share that proxy's address, so adjust the `limit_req_zone` key in `frontend/nginx.conf`.
- The API has no authentication. Do not expose it to untrusted networks without adding one; by default port 81 is already reachable from your local network (see [Access the application](#access-the-application)).
- Builds are reproducible: the API image installs `api/requirements.lock` (exact versions with hashes) and the frontend image runs `npm ci` against `frontend/package-lock.json`. Base images pin the release line and OS (`python:3.11-slim-trixie`, `node:24-alpine3.24`, `nginx:1.30-alpine3.24`) and still receive patch updates on rebuild. After changing `api/requirements.txt`, regenerate the lock with `uv pip compile requirements.txt --universal --python-version 3.11 --generate-hashes --no-header -o requirements.lock` (in `api/`); after changing `frontend/package.json`, run `npm install` and commit `package-lock.json`.
- Docker Compose publishes the API on `127.0.0.1:8000` only: it is reachable from the host for debugging and direct integration, but not from other machines. Remote clients go through nginx on port 81.
- Verification battery: `api/tests/battery.py` holds the outlier GPX cases (gaps, partial or no elevation, duplicates, high-precision coordinates, values below 0.0001, 180° crossing, near-pole, times, times less than a millisecond apart, GPX 1.0, private elements, empty elements, links without an address, incomplete author emails, extension and private elements without a namespace, a wrong encoding label, links, extensions and metadata at every level, existing waypoints, zero length, tied extremes, the 50,000-point threshold, 200,000 points). `api/tests/test_v1_analysis_report.py` checks the API against independent references; `frontend/src/verify/verify.test.ts` runs the browser checks on real API output and on tampered copies, and `frontend/src/verify/steps.test.ts` confirms that running the review checks in slices gives the same results. After changing generation or analysis, regenerate that output with `python scripts/gen_verify_fixtures.py` (`--check` reports stale fixtures).
- Brand palette: `frontend/brand/trailone.palette.json` is a byte-identical copy of `brand/visual-identity/color/trailone.palette.json` in `nestrada88/trailone-brand-context` (SHA-256 `9b146dca89cf77d107d7efe48c9cb786738c6fdf9fbd57f1a2f470b0e2d8e554`), which also holds the source images `T1001.png`–`T1004.png`. All eight colours occur exactly in `T1001.png`–`T1003.png`. `python scripts/sync_palette.py --check` verifies the pinned copy and the interface scheme derived from it.

## Logos and icons

The TrailOne names, logos and icons, including `frontend/public/TRAILONE_GPX_APP_ICON_APPROVED_v1.0.0.png`, are not covered by any open-source license of this repository's code, now or later. All rights in them are reserved.
