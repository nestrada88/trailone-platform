export type DistanceMethod = "auto" | "geodesic" | "haversine";

export interface TrackMeasureReport {
  total_distance_m: number;
  gap_distance_m: number;
}

export interface SourcePointReport {
  latitude: number;
  longitude: number;
  elevation: number | null;
}

export interface AnalyzeResponse {
  tracks: number;
  segments: number;
  total_points: number;
  waypoints_generated?: number | null;
  /** null when the track has no elevation data */
  elevation_statistics: {
    total_ascent: number;
    total_descent: number;
    max_elevation: number;
    min_elevation: number;
    elevation_range: number;
  } | null;
  points_with_elevation: number;
  source_waypoints: number;
  start_point: SourcePointReport;
  end_point: SourcePointReport;
  bounds: { min_latitude: number; min_longitude: number; max_latitude: number; max_longitude: number };
  /** null when no point has a time */
  time: { points_with_time: number; first: string; last: string; backward_steps: number } | null;
  distance: {
    auto_method: "geodesic" | "haversine";
    gap_count: number;
    haversine: TrackMeasureReport;
    /** null above 50,000 points: the API computes it at generation */
    geodesic: TrackMeasureReport | null;
  };
  limits: {
    max_generated_waypoints: number;
    reverse_geocode_max_waypoints: number;
    reverse_geocode_time_budget_s: number;
    reverse_geocode_min_interval_s: number;
  };
}

const API_BASE = "/v1/gpx";

/** Same limit as the API (TRAILONE_MAX_UPLOAD_SIZE_BYTES); the API stays authoritative. */
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

async function ensureOk(response: Response) {
  if (!response.ok) {
    let message = `Request failed with status ${response.status}`;
    try {
      const payload = await response.json();
      message = payload?.detail || payload?.message || message;
    } catch {
      // Keep default fallback
    }
    throw new Error(message);
  }
  return response;
}

export async function analyzeGpx(file: File): Promise<AnalyzeResponse> {
  const formData = new FormData();
  formData.append("file", file);

  const response = await fetch(`${API_BASE}/analyze`, {
    method: "POST",
    body: formData
  });

  await ensureOk(response);
  return response.json();
}

export interface GeocodingSummary {
  resolved: number;
  unresolved: number;
  skipped: number;
}

export const GEOCODING_NOTICE =
  "Place names come from OpenStreetMap Nominatim (at least 1 second per waypoint) and are appended to each waypoint description. Data © OpenStreetMap contributors, ODbL.";

function readCount(response: Response, header: string): number {
  const value = Number(response.headers.get(header));
  return Number.isInteger(value) && value >= 0 ? value : 0;
}

export function describeGeocoding(summary: GeocodingSummary): string {
  const parts = [`${summary.resolved} place name(s) added`];
  if (summary.unresolved) parts.push(`${summary.unresolved} unresolved`);
  if (summary.skipped) parts.push(`${summary.skipped} skipped (waypoint or time limit)`);
  return parts.join(", ");
}

/** Real name from filename* (RFC 6266, UTF-8), else the ASCII filename= fallback. */
export function filenameFromDisposition(disposition: string | null): string | null {
  if (!disposition) return null;
  const extended = disposition.match(/filename\*=UTF-8''([^;\s]+)/i);
  if (extended) {
    try {
      return decodeURIComponent(extended[1]);
    } catch {
      // malformed percent-encoding: use the fallback below
    }
  }
  return disposition.match(/filename="([^"]+)"/)?.[1] ?? null;
}

/** Progress of the reverse-geocoding phase: lookups done out of total planned. */
export interface GenerationProgress {
  done: number;
  total: number;
}

type GenerationResult = {
  blob: Blob;
  filename: string | null;
  generatedCount: string | null;
  geocoding: GeocodingSummary | null;
  /** the track distance the API placed the markers on, and its method */
  totalDistanceM: number | null;
  distanceMethod: "geodesic" | "haversine" | null;
};

function readMethod(value: unknown): "geodesic" | "haversine" | null {
  return value === "geodesic" || value === "haversine" ? value : null;
}

function readDistance(value: unknown): number | null {
  const number = typeof value === "string" ? Number(value) : value;
  return typeof number === "number" && Number.isFinite(number) && number >= 0 ? number : null;
}

type StreamEvent =
  | { type: "start"; total: number }
  | { type: "progress"; done: number; total: number }
  | {
      type: "result";
      filename: string;
      waypoints_generated: number;
      total_distance_m?: number | null;
      distance_method_used?: string | null;
      reverse_geocoding: "on" | "off";
      geocoding: GeocodingSummary | null;
      gpx: string;
    }
  | { type: "error"; detail: string };

const NDJSON = "application/x-ndjson";

/** Calls onEvent for each line of an NDJSON body; lines and UTF-8 characters may span chunks. */
async function readNdjson(response: Response, onEvent: (event: StreamEvent) => void): Promise<void> {
  if (!response.body) throw new Error("The response has no body to read.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const flush = (final: boolean) => {
    const parts = buffer.split("\n");
    buffer = final ? "" : parts.pop() ?? "";
    for (const line of parts) if (line.trim()) onEvent(JSON.parse(line) as StreamEvent);
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    flush(false);
  }
  buffer += decoder.decode();
  flush(true);
}

async function readStreamedResult(
  response: Response,
  onProgress: (progress: GenerationProgress) => void
): Promise<GenerationResult> {
  let result: GenerationResult | null = null;
  let failure: string | null = null;
  await readNdjson(response, event => {
    if (event.type === "start") onProgress({ done: 0, total: event.total });
    else if (event.type === "progress") onProgress({ done: event.done, total: event.total });
    else if (event.type === "error") failure = event.detail;
    else if (event.type === "result") {
      result = {
        blob: new Blob([event.gpx], { type: "application/gpx+xml" }),
        filename: event.filename,
        generatedCount: String(event.waypoints_generated),
        geocoding: event.reverse_geocoding === "on" ? event.geocoding : null,
        totalDistanceM: readDistance(event.total_distance_m),
        distanceMethod: readMethod(event.distance_method_used)
      };
    }
  });
  if (failure) throw new Error(failure);
  if (!result) throw new Error("The connection closed before the result arrived.");
  return result;
}

/**
 * Generate the enriched GPX. With reverse geocoding and an onProgress callback, the
 * API streams progress (Accept: application/x-ndjson); otherwise it answers with the file.
 */
export async function generateWaypoints(
  file: File,
  trailPrefix: string,
  stepSize: number,
  distanceMethod: DistanceMethod = "auto",
  reverseGeocode = false,
  onProgress?: (progress: GenerationProgress) => void
): Promise<GenerationResult> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("trail_prefix", trailPrefix);
  formData.append("step_size", String(stepSize));
  formData.append("distance_method", distanceMethod);
  formData.append("reverse_geocode", reverseGeocode ? "true" : "false");

  const streaming = reverseGeocode && onProgress !== undefined;
  const response = await fetch(`${API_BASE}/generate-waypoints`, {
    method: "POST",
    body: formData,
    headers: streaming ? { Accept: NDJSON } : undefined
  });

  await ensureOk(response);
  if (streaming && onProgress && (response.headers.get("Content-Type") ?? "").includes(NDJSON)) {
    return readStreamedResult(response, onProgress);
  }
  const disposition = response.headers.get("Content-Disposition");
  const filename = filenameFromDisposition(disposition);
  return {
    blob: await response.blob(),
    filename,
    generatedCount: response.headers.get("X-Waypoints-Generated"),
    totalDistanceM: readDistance(response.headers.get("X-Total-Distance-M")),
    distanceMethod: readMethod(response.headers.get("X-Distance-Method")),
    geocoding:
      response.headers.get("X-Reverse-Geocoding") === "on"
        ? {
            resolved: readCount(response, "X-Geocoded-Resolved"),
            unresolved: readCount(response, "X-Geocoded-Unresolved"),
            skipped: readCount(response, "X-Geocoded-Skipped")
          }
        : null
  };
}
