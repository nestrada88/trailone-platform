// Independent browser-side distance arithmetic, mirroring the API's definitions:
// 3D distance = hypot(horizontal, elevation difference), elevation difference only when
// both points have one. Geodesic uses GeographicLib (Karney, WGS-84), the same algorithm
// geopy uses on the server; haversine uses a 6,371,000 m sphere.
import { Geodesic } from "geographiclib-geodesic";

export type Method = "geodesic" | "haversine";
export type MethodChoice = "auto" | Method;

export const EARTH_RADIUS_M = 6_371_000;
/** Above this many points, "auto" means haversine (API: AUTO_METHOD_THRESHOLD). */
export const AUTO_METHOD_THRESHOLD = 50_000;
const DEG = Math.PI / 180;

export interface GeoPoint {
  lat: number;
  lon: number;
  ele: number | null;
}

export function resolveMethod(method: MethodChoice, pointCount: number): Method {
  if (method === "auto") return pointCount > AUTO_METHOD_THRESHOLD ? "haversine" : "geodesic";
  return method;
}

export function horizontalDistance(a: GeoPoint, b: GeoPoint, method: Method): number {
  if (method === "geodesic") return Geodesic.WGS84.Inverse(a.lat, a.lon, b.lat, b.lon).s12 ?? NaN;
  const lat1 = a.lat * DEG, lat2 = b.lat * DEG;
  const dlat = lat2 - lat1, dlon = b.lon * DEG - a.lon * DEG;
  const h = Math.sin(dlat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dlon / 2) ** 2;
  return EARTH_RADIUS_M * 2 * Math.atan2(Math.sqrt(h), Math.sqrt(1 - h));
}

export function distance3d(a: GeoPoint, b: GeoPoint, method: Method): number {
  const horizontal = horizontalDistance(a, b, method);
  const dz = a.ele !== null && b.ele !== null ? b.ele - a.ele : 0;
  return Math.sqrt(horizontal ** 2 + dz ** 2);
}

/**
 * Point at `fraction` of the way from a to b. Longitude moves the short way round, so a
 * pair that crosses 180 degrees stays on the track (the API interpolates linearly; the
 * Review checks expose the difference).
 */
export function interpolate(a: GeoPoint, b: GeoPoint, fraction: number): GeoPoint {
  let dlon = b.lon - a.lon;
  if (dlon > 180) dlon -= 360;
  else if (dlon < -180) dlon += 360;
  let lon = a.lon + fraction * dlon;
  if (lon > 180) lon -= 360;
  else if (lon < -180) lon += 360;
  return {
    lat: a.lat + fraction * (b.lat - a.lat),
    lon,
    ele: a.ele === null || b.ele === null ? null : a.ele + fraction * (b.ele - a.ele),
  };
}
