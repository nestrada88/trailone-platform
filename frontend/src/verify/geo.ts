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

/** Rounding can put the haversine of two opposite points just above 1. */
const centralAngle = (h: number) => 2 * Math.atan2(Math.sqrt(h), Math.sqrt(Math.max(0, 1 - h)));

export function horizontalDistance(a: GeoPoint, b: GeoPoint, method: Method): number {
  if (method === "geodesic") return Geodesic.WGS84.Inverse(a.lat, a.lon, b.lat, b.lon).s12 ?? NaN;
  const lat1 = a.lat * DEG, lat2 = b.lat * DEG;
  const dlat = lat2 - lat1, dlon = b.lon * DEG - a.lon * DEG;
  const h = Math.sin(dlat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dlon / 2) ** 2;
  return EARTH_RADIUS_M * centralAngle(h);
}

export function distance3d(a: GeoPoint, b: GeoPoint, method: Method): number {
  const horizontal = horizontalDistance(a, b, method);
  const dz = a.ele !== null && b.ele !== null ? b.ele - a.ele : 0;
  return Math.sqrt(horizontal ** 2 + dz ** 2);
}

/**
 * Point at `fraction` of the way from a to b on the path the method measures: the
 * WGS-84 geodesic (GeographicLib) or the great circle (spherical interpolation). This is
 * the API's rule since W1; elevation is interpolated linearly. Written independently of
 * the API's code; the Review checks compare the two.
 */
export function interpolate(a: GeoPoint, b: GeoPoint, fraction: number, method: Method): GeoPoint {
  const ele = a.ele === null || b.ele === null ? null : a.ele + fraction * (b.ele - a.ele);
  if (fraction <= 0) return { lat: a.lat, lon: a.lon, ele };
  if (fraction >= 1) return { lat: b.lat, lon: b.lon, ele };
  if (method === "geodesic") {
    const line = Geodesic.WGS84.InverseLine(a.lat, a.lon, b.lat, b.lon);
    const p = line.Position(fraction * (line.s13 ?? NaN));
    return { lat: p.lat2 ?? NaN, lon: p.lon2 ?? NaN, ele };
  }
  const p1 = a.lat * DEG, l1 = a.lon * DEG, p2 = b.lat * DEG, l2 = b.lon * DEG;
  const h = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin((l2 - l1) / 2) ** 2;
  const delta = centralAngle(h);
  if (delta < 1e-15) return { lat: a.lat, lon: a.lon, ele };
  const wa = Math.sin((1 - fraction) * delta) / Math.sin(delta), wb = Math.sin(fraction * delta) / Math.sin(delta);
  const x = wa * Math.cos(p1) * Math.cos(l1) + wb * Math.cos(p2) * Math.cos(l2);
  const y = wa * Math.cos(p1) * Math.sin(l1) + wb * Math.cos(p2) * Math.sin(l2);
  const z = wa * Math.sin(p1) + wb * Math.sin(p2);
  return { lat: Math.atan2(z, Math.hypot(x, y)) / DEG, lon: Math.atan2(y, x) / DEG, ele };
}
