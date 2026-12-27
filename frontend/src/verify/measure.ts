// Browser re-computation of what the API reports and generates, from the file alone.
import { GeoPoint, Method, MethodChoice, distance3d, interpolate, resolveMethod } from "./geo";
import { ParsedGpx, TrackPoint, segmentsOf } from "./gpx";
import { MARKER_COUNT_FLOOR_M, MARKER_COUNT_RELATIVE } from "./tolerance";

export interface TrackMeasure {
  method: Method;
  totalM: number;
  gapCount: number;
  gapM: number;
  /** per segment, distance of each consecutive pair */
  pairs: number[][];
}

export function measureTrack(segments: TrackPoint[][], method: Method): TrackMeasure {
  let totalM = 0;
  const pairs = segments.map(segment => {
    const distances: number[] = [];
    for (let i = 1; i < segment.length; i++) {
      const d = distance3d(segment[i - 1], segment[i], method);
      distances.push(d);
      totalM += d;
    }
    return distances;
  });
  let gapM = 0;
  for (let i = 1; i < segments.length; i++) {
    gapM += distance3d(segments[i - 1][segments[i - 1].length - 1], segments[i][0], method);
  }
  return { method, totalM, gapCount: Math.max(segments.length - 1, 0), gapM, pairs };
}

export interface ElevationStats {
  ascent: number;
  descent: number;
  max: number;
  min: number;
}

/** Ascent/descent within segments only; points without elevation are skipped. */
export function elevationStats(segments: TrackPoint[][]): ElevationStats | null {
  let ascent = 0, descent = 0, max: number | null = null, min: number | null = null;
  for (const segment of segments) {
    let previous: number | null = null;
    for (const { ele } of segment) {
      if (ele === null) continue;
      if (max === null || ele > max) max = ele;
      if (min === null || ele < min) min = ele;
      if (previous !== null) {
        if (ele > previous) ascent += ele - previous;
        else descent += previous - ele;
      }
      previous = ele;
    }
  }
  return max === null || min === null ? null : { ascent, descent, max, min };
}

export interface SourceFacts {
  tracks: number;
  segments: number;
  points: number;
  pointsWithElevation: number;
  sourceWaypoints: number;
  start: TrackPoint;
  end: TrackPoint;
  bounds: { minLat: number; minLon: number; maxLat: number; maxLon: number };
  times: { count: number; first: number; last: number; backwardSteps: number } | null;
  elevation: ElevationStats | null;
  geodesic: TrackMeasure;
  haversine: TrackMeasure;
}

export function sourceFacts(gpx: ParsedGpx): SourceFacts {
  const segments = segmentsOf(gpx);
  const points = segments.flat();
  if (points.length < 2) throw new Error("The track needs at least two points.");
  const timed = points.map(p => p.time).filter((t): t is number => t !== null);
  let backwardSteps = 0;
  for (let i = 1; i < timed.length; i++) if (timed[i] < timed[i - 1]) backwardSteps++;
  let minLat = Infinity, minLon = Infinity, maxLat = -Infinity, maxLon = -Infinity;
  for (const p of points) {
    minLat = Math.min(minLat, p.lat); maxLat = Math.max(maxLat, p.lat);
    minLon = Math.min(minLon, p.lon); maxLon = Math.max(maxLon, p.lon);
  }
  return {
    tracks: gpx.tracks.length,
    segments: gpx.tracks.reduce((n, t) => n + t.length, 0),
    points: points.length,
    pointsWithElevation: points.filter(p => p.ele !== null).length,
    sourceWaypoints: gpx.waypoints.length,
    start: points[0],
    end: points[points.length - 1],
    bounds: { minLat, minLon, maxLat, maxLon },
    times: timed.length ? { count: timed.length, first: timed[0], last: timed[timed.length - 1], backwardSteps } : null,
    elevation: elevationStats(segments),
    geodesic: measureTrack(segments, "geodesic"),
    haversine: measureTrack(segments, "haversine"),
  };
}

/** Markers the API creates: the largest k with k * stepM <= totalM (its comparison rule). */
export function countDistanceMarkers(totalM: number, stepM: number): number {
  if (!(stepM > 0) || !(totalM > 0)) return 0;
  let k = Math.floor(totalM / stepM);
  while ((k + 1) * stepM <= totalM) k++;
  while (k > 0 && k * stepM > totalM) k--;
  return k;
}

/**
 * Marker counts the browser's own total allows: equal, except when the last marker falls
 * within rounding of the end of the track, where the API may or may not have placed it.
 */
export function distanceMarkerRange(totalM: number, stepM: number): { min: number; max: number } {
  const slack = totalM > 0 ? Math.max(totalM * MARKER_COUNT_RELATIVE, MARKER_COUNT_FLOOR_M) : 0;
  return { min: countDistanceMarkers(totalM - slack, stepM), max: countDistanceMarkers(totalM + slack, stepM) };
}

/** Decimals needed to write every multiple of the step exactly (API: marker_decimals). */
export function markerDecimals(stepKm: number): number {
  for (let decimals = 0; decimals < 7; decimals++) {
    const scaled = stepKm * 10 ** decimals;
    if (Math.abs(scaled - Math.round(scaled)) < 1e-6) return decimals;
  }
  return 6;
}

/** API: marker_label. KM001 for whole km, KM000.5 otherwise. */
export function markerLabel(distanceKm: number, decimals: number, prefix: string): { name: string; desc: string } {
  if (decimals === 0) {
    const whole = Math.round(distanceKm);
    return { name: `${prefix}_KM${String(whole).padStart(3, "0")}`, desc: `${whole} km Marker` };
  }
  const fixed = distanceKm.toFixed(decimals);
  return { name: `${prefix}_KM${fixed.padStart(4 + decimals, "0")}`, desc: `${fixed} km Marker` };
}

export type MarkerKind = "TH" | "KM" | "MP" | "TE" | "HE" | "LE";

export interface ExpectedMarker extends GeoPoint {
  kind: MarkerKind;
  name: string;
  desc: string;
  /** distance from the start along the track, metres */
  atM: number;
  /** the pair the marker lies between (interpolated markers only) */
  between?: [GeoPoint, GeoPoint];
}

/**
 * Finds the position at `targetM` along the track; past the end it is the last point.
 * One walk serves every call, so targets must not decrease: a pair that ends before one
 * target also ends before the next.
 */
function locator(segments: TrackPoint[][], measure: TrackMeasure) {
  let cumulative = 0, s = 0, i = 1;
  return (targetM: number) => {
    for (; s < segments.length; s++, i = 1) {
      for (; i < segments[s].length; i++) {
        const d = measure.pairs[s][i - 1];
        if (d > 0 && cumulative + d >= targetM) {
          const a = segments[s][i - 1], b = segments[s][i];
          return { point: interpolate(a, b, Math.max(0, targetM - cumulative) / d, measure.method), between: [a, b] as [GeoPoint, GeoPoint] };
        }
        cumulative += d;
      }
    }
    const last = segments[segments.length - 1];
    const b = last[last.length - 1];
    return { point: { lat: b.lat, lon: b.lon, ele: b.ele }, between: undefined };
  };
}

export interface ExpectationInput {
  source: ParsedGpx;
  prefix: string;
  stepKm: number;
  method: MethodChoice;
  /** distance markers in the output; used only to choose within distanceMarkerRange */
  generatedMarkers?: number;
  /** the source measured with the same method, when the caller already has it */
  measure?: TrackMeasure;
}

/** The waypoints the API should generate, in its order, from the browser's own arithmetic. */
export function expectedMarkers({ source, prefix, stepKm, method, generatedMarkers, measure: measured }: ExpectationInput): ExpectedMarker[] {
  const segments = segmentsOf(source);
  const points = segments.flat();
  const measure = measured ?? measureTrack(segments, resolveMethod(method, points.length));
  const stepM = stepKm * 1000;
  const decimals = markerDecimals(stepKm);
  const range = distanceMarkerRange(measure.totalM, stepM);
  const markerCount = Math.min(range.max, Math.max(range.min, generatedMarkers ?? range.max));
  const halfM = measure.totalM / 2;
  const start = points[0], end = points[points.length - 1];
  const result: ExpectedMarker[] = [{ kind: "TH", name: `${prefix}_TH`, desc: "Trail Head", lat: start.lat, lon: start.lon, ele: start.ele, atM: 0 }];

  // Halfway goes in after the markers up to its pair, as the API inserts it.
  const kms: ExpectedMarker[] = [];
  const locate = locator(segments, measure);
  for (let k = 1; k <= markerCount; k++) {
    const atM = k * stepM;
    const { point, between } = locate(atM);
    const label = markerLabel(k * stepKm, decimals, prefix);
    kms.push({ kind: "KM", ...label, ...point, atM, between });
  }
  let halfway: ExpectedMarker | null = null;
  if (measure.totalM > 0) {
    const { point, between } = locator(segments, measure)(halfM);
    halfway = { kind: "MP", name: `${prefix}_MP`, desc: "Halfway Point", ...point, atM: halfM, between };
  }
  if (halfway) {
    // API order: within the pair that reaches halfway, its distance markers come first.
    const halfPairEnd = pairEndDistance(segments, measure, halfM);
    const before = kms.filter(m => m.atM <= halfPairEnd);
    result.push(...before, halfway, ...kms.slice(before.length));
  } else {
    result.push(...kms);
  }
  result.push({ kind: "TE", name: `${prefix}_TE`, desc: "Trail End", lat: end.lat, lon: end.lon, ele: end.ele, atM: measure.totalM });
  const withElevation = points.filter(p => p.ele !== null);
  if (withElevation.length) {
    const highest = withElevation.reduce((a, b) => ((b.ele as number) > (a.ele as number) ? b : a));
    const lowest = withElevation.reduce((a, b) => ((b.ele as number) < (a.ele as number) ? b : a));
    result.push({ kind: "HE", name: `${prefix}_HE`, desc: "Highest Point", lat: highest.lat, lon: highest.lon, ele: highest.ele, atM: distanceTo(segments, measure, highest) });
    result.push({ kind: "LE", name: `${prefix}_LE`, desc: "Lowest Point", lat: lowest.lat, lon: lowest.lon, ele: lowest.ele, atM: distanceTo(segments, measure, lowest) });
  }
  return result;
}

/** Cumulative distance at the end of the first pair that reaches targetM. */
function pairEndDistance(segments: TrackPoint[][], measure: TrackMeasure, targetM: number): number {
  let cumulative = 0;
  for (let s = 0; s < segments.length; s++) {
    for (let i = 1; i < segments[s].length; i++) {
      const d = measure.pairs[s][i - 1];
      if (cumulative + d >= targetM) return cumulative + d;
      cumulative += d;
    }
  }
  return cumulative;
}

function distanceTo(segments: TrackPoint[][], measure: TrackMeasure, target: TrackPoint): number {
  let cumulative = 0;
  for (let s = 0; s < segments.length; s++) {
    if (segments[s][0] === target) return cumulative;
    for (let i = 1; i < segments[s].length; i++) {
      cumulative += measure.pairs[s][i - 1];
      if (segments[s][i] === target) return cumulative;
    }
  }
  return cumulative;
}
