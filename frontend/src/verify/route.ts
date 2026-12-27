// Geometry for the route views (W4 elevation profile, W5-A track plot). Pure functions:
// they draw the verified data and add nothing. Distances along the track come from the
// same walk the review checks use; decimation keeps every pixel column's exact extremes;
// the plot uses an azimuthal equidistant projection on the WGS-84 ellipsoid, continuous
// across 180 degrees and at the poles, with one scale for both axes.
import { Geodesic } from "geographiclib-geodesic";
import type { GeoPoint } from "./geo";
import type { TrackPoint } from "./gpx";
import type { TrackMeasure } from "./measure";

export interface XY {
  x: number;
  y: number;
}

/** Distance from the start of every point, per segment; a gap between segments adds nothing. */
export function pointDistances(segments: TrackPoint[][], measure: TrackMeasure): number[][] {
  let cumulative = 0;
  return segments.map((segment, s) =>
    segment.map((_, i) => {
      if (i > 0) cumulative += measure.pairs[s][i - 1];
      return cumulative;
    })
  );
}

/** Elevation against distance, split at every segment gap and every point without elevation. */
export function profileRuns(segments: TrackPoint[][], measure: TrackMeasure): XY[][] {
  const along = pointDistances(segments, measure);
  const runs: XY[][] = [];
  segments.forEach((segment, s) => {
    let run: XY[] = [];
    segment.forEach((point, i) => {
      if (point.ele === null) {
        if (run.length) runs.push(run);
        run = [];
      } else {
        run.push({ x: along[s][i], y: point.ele });
      }
    });
    if (run.length) runs.push(run);
  });
  return runs;
}

/**
 * At most four points per pixel column: the first, the lowest, the highest and the last,
 * in order. Peaks and dips are never smoothed away; only real points are returned.
 */
export function decimate(run: XY[], x0: number, x1: number, columns: number): XY[] {
  if (run.length <= 4 * columns + 2) return run.slice();
  const width = (x1 - x0) / columns || 1;
  const keep = new Set<number>([0, run.length - 1]);
  let column = -1, first = 0, last = 0, low = 0, high = 0;
  const flush = () => { if (column >= 0) [first, low, high, last].forEach(i => keep.add(i)); };
  run.forEach((p, i) => {
    const c = Math.min(columns - 1, Math.max(0, Math.floor((p.x - x0) / width)));
    if (c !== column) { flush(); column = c; first = last = low = high = i; return; }
    last = i;
    if (p.y < run[low].y) low = i;
    if (p.y > run[high].y) high = i;
  });
  flush();
  return [...keep].sort((a, b) => a - b).map(i => run[i]);
}

/** Round axis values (1, 2 or 5 × 10^n apart) inside [min, max]. */
export function niceTicks(min: number, max: number, target: number): number[] {
  if (!(max > min) || !Number.isFinite(min) || !Number.isFinite(max)) return [min];
  const raw = (max - min) / Math.max(1, target);
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(m => m * power).find(s => s >= raw) ?? 10 * power;
  const decimals = Math.max(0, -Math.floor(Math.log10(step)));
  const ticks: number[] = [];
  for (let k = Math.ceil(min / step); k <= Math.floor(max / step); k++) {
    const value = Number((k * step).toFixed(Math.min(decimals, 20)));
    if (value >= min && value <= max) ticks.push(value);
  }
  return ticks.length ? ticks : [min];
}

export interface Projection {
  project(point: GeoPoint): XY;
  /** the points it was fitted to, projected, in order */
  points: XY[];
  /** pixels per metre */
  scale: number;
}

/** Centre of the points: their mean direction on the unit sphere. */
function centre(points: GeoPoint[]): { lat: number; lon: number } {
  let x = 0, y = 0, z = 0;
  const d = Math.PI / 180;
  for (const p of points) {
    x += Math.cos(p.lat * d) * Math.cos(p.lon * d);
    y += Math.cos(p.lat * d) * Math.sin(p.lon * d);
    z += Math.sin(p.lat * d);
  }
  if (Math.hypot(x, y, z) < 1e-12) return { lat: points[0].lat, lon: points[0].lon };
  return { lat: Math.atan2(z, Math.hypot(x, y)) / d, lon: Math.atan2(y, x) / d };
}

/**
 * Azimuthal equidistant projection about the track's centre, on the WGS-84 ellipsoid
 * (GeographicLib): distance and bearing from the centre are exact, so a track-sized area
 * keeps its shape; north is up, east is right. Fitted into width x height minus padding.
 */
export function fitProjection(points: GeoPoint[], width: number, height: number, padding: number): Projection {
  const c = points.length ? centre(points) : { lat: 0, lon: 0 };
  const plane = (p: GeoPoint): XY => {
    const r = Geodesic.WGS84.Inverse(c.lat, c.lon, p.lat, p.lon);
    const s = r.s12 ?? 0, a = ((r.azi1 ?? 0) * Math.PI) / 180;
    return { x: s * Math.sin(a), y: s * Math.cos(a) };
  };
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  const planed = points.map(plane);
  for (const q of planed) {
    minX = Math.min(minX, q.x); maxX = Math.max(maxX, q.x);
    minY = Math.min(minY, q.y); maxY = Math.max(maxY, q.y);
  }
  const spanX = maxX - minX, spanY = maxY - minY;
  const innerW = width - 2 * padding, innerH = height - 2 * padding;
  const scale = spanX > 0 || spanY > 0 ? Math.min(spanX > 0 ? innerW / spanX : Infinity, spanY > 0 ? innerH / spanY : Infinity) : 0;
  const midX = Number.isFinite(minX) ? (minX + maxX) / 2 : 0, midY = Number.isFinite(minY) ? (minY + maxY) / 2 : 0;
  const place = (q: XY): XY => ({ x: width / 2 + (q.x - midX) * scale, y: height / 2 - (q.y - midY) * scale });
  return { scale, project: p => place(plane(p)), points: planed.map(place) };
}

/** Drop consecutive points that fall on the same pixel; the first and last are kept. */
export function simplifyPixels(points: XY[]): XY[] {
  if (points.length <= 2) return points.slice();
  const out: XY[] = [points[0]];
  let px = Math.round(points[0].x), py = Math.round(points[0].y);
  for (let i = 1; i < points.length - 1; i++) {
    const x = Math.round(points[i].x), y = Math.round(points[i].y);
    if (x !== px || y !== py) { out.push(points[i]); px = x; py = y; }
  }
  out.push(points[points.length - 1]);
  return out;
}

export function svgPath(points: XY[]): string {
  return points.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(2)} ${p.y.toFixed(2)}`).join("");
}

/** The largest 1, 2 or 5 × 10^n not above `value` (a scale-bar length); 0 for value <= 0. */
export function niceBelow(value: number): number {
  if (!(value > 0) || !Number.isFinite(value)) return 0;
  const power = 10 ** Math.floor(Math.log10(value));
  const best = [5, 2, 1].map(m => m * power).find(v => v <= value * (1 + 1e-12)) ?? power;
  return best;
}

export interface LabelCandidate {
  key: string;
  text: string;
  x: number;
  y: number;
  /** lower is placed first */
  priority: number;
}

export interface PlacedLabel {
  key: string;
  text: string;
  x: number;
  y: number;
  anchor: "start" | "end";
}

const CHAR_W = 6.6, LABEL_H = 13, GAP = 6;

/** Text box of a label, for collision tests. */
export function labelBox(l: PlacedLabel) {
  const w = l.text.length * CHAR_W;
  const x0 = l.anchor === "start" ? l.x : l.x - w;
  return { x0, x1: x0 + w, y0: l.y - LABEL_H + 3, y1: l.y + 3 };
}

/**
 * Greedy, by priority: a label goes to the right of its point, or to the left near the
 * right edge; one that would overlap a placed label or leave the frame is skipped (it
 * still shows on hover). No two placed labels overlap.
 */
export function placeLabels(candidates: LabelCandidate[], width: number, height: number): PlacedLabel[] {
  const placed: PlacedLabel[] = [];
  const order = [...candidates].sort((a, b) => a.priority - b.priority);
  for (const c of order) {
    const w = c.text.length * CHAR_W;
    const anchor: "start" | "end" = c.x + GAP + w > width ? "end" : "start";
    const label: PlacedLabel = { key: c.key, text: c.text, x: anchor === "start" ? c.x + GAP : c.x - GAP, y: c.y - GAP, anchor };
    const box = labelBox(label);
    if (box.x0 < 0 || box.x1 > width || box.y0 < 0 || box.y1 > height) continue;
    const clash = placed.some(p => {
      const o = labelBox(p);
      return box.x0 < o.x1 && o.x0 < box.x1 && box.y0 < o.y1 && o.y0 < box.y1;
    });
    if (!clash) placed.push(label);
  }
  return placed;
}
