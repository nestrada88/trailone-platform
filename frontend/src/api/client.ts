export type DistanceMethod = "auto" | "geodesic" | "haversine";

export interface PointPayload {
  latitude: number;
  longitude: number;
  elevation?: number | null;
}

export interface DistanceRequest {
  point1: PointPayload;
  point2: PointPayload;
  distance_method: DistanceMethod;
  dataset_size?: number;
}

export interface DistanceResponse {
  distance_m: number;
  distance_km: number;
  distance_method_used: DistanceMethod | "geodesic" | "haversine";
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
}

const API_BASE = "/v1/gpx";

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

export async function getReadyHealth(): Promise<Record<string, unknown>> {
  const response = await fetch(`${API_BASE}/health/ready`);
  await ensureOk(response);
  return response.json();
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

export async function generateWaypoints(
  file: File,
  trailPrefix: string,
  stepSize: number,
  distanceMethod: DistanceMethod = "auto",
  reverseGeocode = false
): Promise<{
  blob: Blob;
  filename: string | null;
  generatedCount: string | null;
  geocoding: GeocodingSummary | null;
}> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("trail_prefix", trailPrefix);
  formData.append("step_size", String(stepSize));
  formData.append("distance_method", distanceMethod);
  formData.append("reverse_geocode", reverseGeocode ? "true" : "false");

  const response = await fetch(`${API_BASE}/generate-waypoints`, {
    method: "POST",
    body: formData
  });

  await ensureOk(response);
  const disposition = response.headers.get("Content-Disposition");
  const filename = filenameFromDisposition(disposition);
  return {
    blob: await response.blob(),
    filename,
    generatedCount: response.headers.get("X-Waypoints-Generated"),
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

export async function calculateDistance(payload: DistanceRequest): Promise<DistanceResponse> {
  const response = await fetch(`${API_BASE}/distance`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(payload)
  });

  await ensureOk(response);
  return response.json();
}
