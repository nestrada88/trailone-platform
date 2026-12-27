// Step checks: every value shown is compared with an independent computation.
// A failed check blocks the next step; "na" means the data does not exist in the file.
import type { AnalyzeResponse, GeocodingSummary } from "../api/client";
import { GeoPoint, Method, MethodChoice, horizontalDistance, resolveMethod } from "./geo";
import { ParsedGpx, TrackPoint, Waypoint, exactTime, parseTime, parseXml, readGpx, segmentsOf, timeMs } from "./gpx";
import { carriedInOutput, expectedFromGpx10, firstDifference } from "./gpx10";
import { compareContent } from "./content";
import { ExpectedMarker, SourceFacts, TrackMeasure, distanceMarkerRange, expectedMarkers, measureTrack } from "./measure";
import { Steps, runNow } from "./steps";
import { fmtCoord, fmtDistance, fmtElevation, fmtOffset, fmtTime } from "../format";
import { ELEVATION_STAT_M, MARKER_ELEVATION_M, MARKER_POSITION_M, ON_TRACK_EXCESS_M, withinTotal } from "./tolerance";

export type CheckStatus = "pass" | "fail" | "na";

export interface Check {
  id: string;
  label: string;
  status: CheckStatus;
  expected: string;
  actual: string;
}

export function summarize(checks: Check[]) {
  return {
    passed: checks.filter(c => c.status === "pass").length,
    failed: checks.filter(c => c.status === "fail").length,
    na: checks.filter(c => c.status === "na").length,
  };
}

export const allPass = (checks: Check[]) => checks.length > 0 && checks.every(c => c.status !== "fail");

type Pt = { lat: number; lon: number; ele: number | null };
/** Display format (shared with the rest of the interface). */
const coord = (p: Pt) => `${fmtCoord(p.lat, p.lon)}${p.ele === null ? "" : `, ${fmtElevation(p.ele)}`}`;
/** The values as read, unrounded: shown when a check fails. */
const exactCoord = (p: Pt) => `${p.lat}, ${p.lon}${p.ele === null ? "" : `, ${p.ele}`}`;

/**
 * A passing check shows the shared display format. A failing one also shows the exact
 * values, because a difference can be smaller than the display rounding.
 */
function check(id: string, label: string, ok: boolean, expected: string, actual: string, exact?: [string, string]): Check {
  if (!ok && exact) {
    expected = `${expected} (exact: ${exact[0]})`;
    actual = `${actual} (exact: ${exact[1]})`;
  }
  return { id, label, status: ok ? "pass" : "fail", expected, actual };
}

const na = (id: string, label: string, why: string): Check => ({ id, label, status: "na", expected: why, actual: "—" });

const samePoint = (a: GeoPoint, b: GeoPoint) => a.lat === b.lat && a.lon === b.lon && a.ele === b.ele;
// Review only: the API writes a source +180 as -180 (GPX 1.1 allows -180 <= lon < 180),
// the same meridian. Every other value must match exactly.
const sameLon = (a: number, b: number) => a === b || (Math.abs(a) === 180 && Math.abs(b) === 180);
const sameExported = (a: GeoPoint, b: GeoPoint) => a.lat === b.lat && sameLon(a.lon, b.lon) && a.ele === b.ele;

// ---------------------------------------------------------------- Import (step 1)

/** Server analysis vs the browser's own reading of the same file. */
export function importChecks(report: AnalyzeResponse, facts: SourceFacts): Check[] {
  const checks: Check[] = [
    check("I1", "Track points", report.total_points === facts.points, `${facts.points}`, `${report.total_points}`),
    check("I2", "Tracks / segments", report.tracks === facts.tracks && report.segments === facts.segments,
      `${facts.tracks} / ${facts.segments}`, `${report.tracks} / ${report.segments}`),
    check("I3", "Points with elevation", report.points_with_elevation === facts.pointsWithElevation,
      `${facts.pointsWithElevation}`, `${report.points_with_elevation}`),
    check("I4", "Waypoints already in the file", report.source_waypoints === facts.sourceWaypoints,
      `${facts.sourceWaypoints}`, `${report.source_waypoints}`),
  ];
  const s = report.start_point, e = report.end_point;
  const sp = { lat: s.latitude, lon: s.longitude, ele: s.elevation }, ep = { lat: e.latitude, lon: e.longitude, ele: e.elevation };
  checks.push(check("I5", "Start point", samePoint(sp, facts.start), coord(facts.start), coord(sp), [exactCoord(facts.start), exactCoord(sp)]));
  checks.push(check("I6", "End point", samePoint(ep, facts.end), coord(facts.end), coord(ep), [exactCoord(facts.end), exactCoord(ep)]));
  const b = report.bounds, fb = facts.bounds;
  checks.push(check("I7", "Bounding box",
    b.min_latitude === fb.minLat && b.min_longitude === fb.minLon && b.max_latitude === fb.maxLat && b.max_longitude === fb.maxLon,
    `${fmtCoord(fb.minLat, fb.minLon)} → ${fmtCoord(fb.maxLat, fb.maxLon)}`,
    `${fmtCoord(b.min_latitude, b.min_longitude)} → ${fmtCoord(b.max_latitude, b.max_longitude)}`,
    [`${fb.minLat}, ${fb.minLon} → ${fb.maxLat}, ${fb.maxLon}`, `${b.min_latitude}, ${b.min_longitude} → ${b.max_latitude}, ${b.max_longitude}`]));

  const stats = report.elevation_statistics, own = facts.elevation;
  if (!stats && !own) checks.push(na("I8", "Elevation statistics", "No elevation in the file"));
  else {
    const ok = !!stats && !!own &&
      Math.abs(stats.total_ascent - own.ascent) <= ELEVATION_STAT_M &&
      Math.abs(stats.total_descent - own.descent) <= ELEVATION_STAT_M &&
      Math.abs(stats.max_elevation - own.max) <= ELEVATION_STAT_M &&
      Math.abs(stats.min_elevation - own.min) <= ELEVATION_STAT_M;
    checks.push(check("I8", "Elevation statistics (ascent / descent / max / min)", ok,
      own ? [own.ascent, own.descent, own.max, own.min].map(fmtElevation).join(" / ") : "none",
      stats ? [stats.total_ascent, stats.total_descent, stats.max_elevation, stats.min_elevation].map(fmtElevation).join(" / ") : "none",
      [own ? [own.ascent, own.descent, own.max, own.min].join(" / ") : "none",
        stats ? [stats.total_ascent, stats.total_descent, stats.max_elevation, stats.min_elevation].join(" / ") : "none"]));
  }

  const t = report.time, ft = facts.times;
  if (!t && !ft) checks.push(na("I9", "Timestamps", "No times in the file"));
  else {
    let ok = !!t && !!ft;
    if (t && ft) {
      ok = t.points_with_time === ft.count && t.backward_steps === ft.backwardSteps &&
        parseTime(t.first) === ft.first && parseTime(t.last) === ft.last;
    }
    checks.push(check("I9", "Timestamps (count, first, last, backward steps)", ok,
      ft ? `${ft.count}, ${fmtTime(timeMs(ft.first))}, ${fmtTime(timeMs(ft.last))}, ${ft.backwardSteps} backward` : "none",
      t ? `${t.points_with_time}, ${fmtTime(timeMs(parseTime(t.first)))}, ${fmtTime(timeMs(parseTime(t.last)))}, ${t.backward_steps} backward` : "none",
      [ft ? `${exactTime(ft.first)}, ${exactTime(ft.last)}` : "none", t ? `${t.first}, ${t.last}` : "none"]));
  }

  checks.push(check("I10", "Segment gaps", report.distance.gap_count === facts.haversine.gapCount,
    `${facts.haversine.gapCount}`, `${report.distance.gap_count}`));
  for (const method of ["haversine", "geodesic"] as Method[]) {
    const server = report.distance[method], own = facts[method];
    const id = method === "haversine" ? "I11" : "I12";
    if (!server) {
      checks.push(na(id, `Distance (${method})`, `Computed at generation for tracks over 50,000 points; browser value ${fmtDistance(own.totalM)}`));
      continue;
    }
    checks.push(check(id, `Distance and gap length (${method})`,
      withinTotal(server.total_distance_m, own.totalM) && withinTotal(server.gap_distance_m, own.gapM),
      `${fmtDistance(own.totalM)} + gaps ${fmtDistance(own.gapM)}`, `${fmtDistance(server.total_distance_m)} + gaps ${fmtDistance(server.gap_distance_m)}`,
      [`${own.totalM} + ${own.gapM} m`, `${server.total_distance_m} + ${server.gap_distance_m} m`]));
  }
  checks.push(check("I13", "Automatic method for this track", report.distance.auto_method === resolveMethod("auto", facts.points),
    resolveMethod("auto", facts.points), report.distance.auto_method));
  return checks;
}

// ---------------------------------------------------------------- Configure (step 2)

export interface Estimate {
  method: Method;
  totalM: number;
  /** "server" when /analyze computed this method; otherwise the browser's figure */
  totalSource: "server" | "browser";
  markers: number;
  fixed: number;
  total: number;
  cap: number;
  overCap: boolean;
  /** the smallest step that fits the cap (the API's own suggestion rule) */
  minimumStepKm: number | null;
  geocodePlanned: number;
  geocodeSkipped: number;
  geocodeMinSeconds: number;
  geocodeBudgetS: number;
}

export function estimate(report: AnalyzeResponse, facts: SourceFacts, stepKm: number, choice: MethodChoice, geocode: boolean): Estimate {
  const method = resolveMethod(choice, facts.points);
  const server = report.distance[method];
  const totalM = server ? server.total_distance_m : facts[method].totalM;
  // From the browser's own distance; the larger count when a marker falls on the very end.
  const markers = distanceMarkerRange(facts[method].totalM, stepKm * 1000).max;
  const fixed = 2 + (totalM > 0 ? 1 : 0) + (facts.pointsWithElevation > 0 ? 2 : 0);
  const total = markers + fixed;
  const cap = report.limits.max_generated_waypoints;
  const room = cap - fixed;
  const planned = geocode ? Math.min(total, report.limits.reverse_geocode_max_waypoints) : 0;
  return {
    method, totalM, totalSource: server ? "server" : "browser", markers, fixed, total, cap,
    overCap: total > cap,
    minimumStepKm: total > cap && room > 0 ? Math.ceil(totalM / room) / 1000 : null,
    geocodePlanned: planned,
    geocodeSkipped: geocode ? total - planned : 0,
    geocodeMinSeconds: planned * report.limits.reverse_geocode_min_interval_s,
    geocodeBudgetS: report.limits.reverse_geocode_time_budget_s,
  };
}

// ---------------------------------------------------------------- Review (step 4)

export interface ReviewInput {
  source: ParsedGpx;
  report: AnalyzeResponse;
  prefix: string;
  stepKm: number;
  method: MethodChoice;
  headerCount: number | null;
  serverTotalM: number | null;
  serverMethod: Method | null;
  geocoding: GeocodingSummary | null;
  estimateTotal: number;
  /** the documents as text; the source again for what its parsed model does not hold (GPX 1.0 fields) */
  sourceText: string;
  outputText: string;
}

export interface ReviewResult {
  checks: Check[];
  expected: ExpectedMarker[];
  generated: Waypoint[];
  /** track points in the output */
  trackPoints: number;
  /** the source track as measured for these checks */
  measure: TrackMeasure;
}

const DESCRIPTION_SEPARATOR = " \u2014 ";
const placeName = (desc: string | null, base: string) =>
  desc !== null && desc.startsWith(base + DESCRIPTION_SEPARATOR) ? desc.slice(base.length + DESCRIPTION_SEPARATOR.length) : null;

function firstMismatch<T>(a: T[], b: T[], same: (x: T, y: T) => boolean): number {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) if (!same(a[i], b[i])) return i;
  return a.length === b.length ? -1 : n;
}

const sameTrackPoint = (a: TrackPoint, b: TrackPoint) => sameExported(a, b) && a.time === b.time;
const trim = (v: string | null) => (v === null ? null : v.trim());
const sameWaypoint = (a: Waypoint, b: Waypoint) => sameExported(a, b) && trim(a.name) === trim(b.name) && trim(a.desc) === trim(b.desc);

export const reviewChecks = (input: ReviewInput): ReviewResult => runNow(reviewSteps(input));

/** The review checks, in steps. Each document is parsed once: parsing cannot be interrupted. */
export function* reviewSteps(input: ReviewInput): Steps<ReviewResult> {
  const { source, report, prefix, stepKm, method } = input;
  const outputXml = parseXml(input.outputText);
  yield;
  const output = yield* readGpx(outputXml);
  const sourceXml = parseXml(input.sourceText);
  yield;
  const checks: Check[] = [];
  const srcPoints = source.tracks.flat(2), outPoints = output.tracks.flat(2);
  const resolved = resolveMethod(method, srcPoints.length);
  const content = yield* compareContent(sourceXml, outputXml, source.waypoints.length);

  checks.push(check("R1", "Output is GPX 1.1", output.version === "1.1", "1.1", output.version ?? "missing"));

  // Geometry: the route must come back unchanged, value for value.
  const shape = (g: ParsedGpx) => g.tracks.map(t => t.map(s => s.length).join("+")).join(" | ");
  checks.push(check("R2", "Track structure (points per segment, per track)", shape(source) === shape(output), shape(source), shape(output)));
  const pointIndex = firstMismatch(srcPoints, outPoints, sameTrackPoint);
  checks.push(check("R3", "Every track point identical (latitude, longitude, elevation, time)", pointIndex === -1,
    `${srcPoints.length} points unchanged`,
    pointIndex === -1 ? `${outPoints.length} points unchanged` :
      `point ${pointIndex + 1}: ${outPoints[pointIndex] ? exactCoord(outPoints[pointIndex]) : "missing"} (source ${srcPoints[pointIndex] ? exactCoord(srcPoints[pointIndex]) : "none"})`));
  checks.push(check("R4", "Routes kept unchanged (points and details)", output.routes === source.routes && content.routes === null,
    `${source.routes} unchanged`, content.routes ?? `${output.routes} unchanged`));

  const kept = output.waypoints.slice(0, source.waypoints.length);
  const wptIndex = firstMismatch(source.waypoints, kept, sameWaypoint);
  checks.push(source.waypoints.length === 0 ? na("R5", "Original waypoints kept", "No waypoints in the source file") :
    check("R5", "Original waypoints kept unchanged, in order", wptIndex === -1 && content.waypoints === null, `${source.waypoints.length} unchanged`,
      content.waypoints ?? (wptIndex === -1 ? `${kept.length} unchanged` : `waypoint ${wptIndex + 1} differs or is missing`)));

  const generated = output.waypoints.slice(source.waypoints.length);
  const serverTotalM = input.serverTotalM;
  checks.push(check("R6", "Distance method used", input.serverMethod === resolved, resolved, input.serverMethod ?? "not reported"));

  const segments = segmentsOf(source);
  const own = measureTrack(segments, resolved);
  const analysed = report.distance[resolved];
  checks.push(check("R7", "Track distance (API vs browser)",
    serverTotalM !== null && withinTotal(serverTotalM, own.totalM) && (!analysed || analysed.total_distance_m === serverTotalM),
    `${fmtDistance(own.totalM)}${analysed ? `; analysis ${fmtDistance(analysed.total_distance_m)}` : ""}`,
    serverTotalM === null ? "not reported" : fmtDistance(serverTotalM),
    [`${own.totalM} m${analysed ? `; analysis ${analysed.total_distance_m} m` : ""}`, serverTotalM === null ? "not reported" : `${serverTotalM} m`]));

  const generatedMarkers = generated.filter(w => (w.name ?? "").trim().startsWith(`${prefix}_KM`)).length;
  const expected = expectedMarkers({ source, prefix, stepKm, method, generatedMarkers, measure: own });
  yield;
  // The estimate counts a marker that falls on the very end; the API may not have placed it.
  const range = distanceMarkerRange(own.totalM, stepKm * 1000);
  const unplaced = range.max - expected.filter(m => m.kind === "KM").length;
  const estimateOk = input.estimateTotal === expected.length + unplaced;
  checks.push(check("R8", "Generated waypoint count (output / API / estimate / expected)",
    generated.length === input.headerCount && generated.length === expected.length && estimateOk,
    `${expected.length}`, `${generated.length} / ${input.headerCount ?? "—"} / ${input.estimateTotal}`));

  const names = generated.map(w => trim(w.name) ?? "");
  const unique = new Set(names).size === names.length;
  const withoutHalf = (list: string[]) => list.filter(n => n !== `${prefix}_MP`);
  const expectedNames = expected.map(w => w.name);
  const orderOk = withoutHalf(names).join("\n") === withoutHalf(expectedNames).join("\n");
  checks.push(check("R9", "Names: expected set, order, unique, prefix", unique && orderOk && names.length === expectedNames.length,
    `${expectedNames.length} names, ${expectedNames.slice(0, 3).join(", ")}${expectedNames.length > 3 ? ", …" : ""}`,
    `${names.length} names${unique ? "" : ", duplicates present"}${orderOk ? "" : ", order or names differ"}`));

  const byName = new Map(generated.map(w => [trim(w.name) ?? "", w]));
  const geocoded = input.geocoding !== null;
  const descOk = expected.every(e => {
    const w = byName.get(e.name);
    if (!w) return false;
    const desc = trim(w.desc);
    return desc === e.desc || (geocoded && placeName(desc, e.desc) !== null);
  });
  checks.push(check("R10", geocoded ? "Descriptions (label, plus place name where found)" : "Descriptions",
    descOk, geocoded ? "label or label — place" : "label only", descOk ? "as expected" : "a description differs"));

  const fixed = (kind: string) => expected.find(e => e.kind === kind);
  const exact = (label: string, id: string, e: ExpectedMarker | undefined) => {
    const w = e && byName.get(e.name);
    return check(id, label, !!e && !!w && sameExported(e, w), e ? coord(e) : "—", w ? coord(w) : "missing",
      [e ? exactCoord(e) : "—", w ? exactCoord(w) : "missing"]);
  };
  checks.push(exact("Trail head = first track point", "R11", fixed("TH")));
  checks.push(exact("Trail end = last track point", "R12", fixed("TE")));
  if (srcPoints.every(p => p.ele === null)) {
    const absent = !byName.has(`${prefix}_HE`) && !byName.has(`${prefix}_LE`);
    checks.push(absent ? na("R13", "Highest / lowest point", "No elevation in the file: markers correctly omitted") :
      check("R13", "Highest / lowest point", false, "omitted", "present"));
  } else {
    const highest = fixed("HE"), lowest = fixed("LE");
    const wh = highest && byName.get(highest.name), wl = lowest && byName.get(lowest.name);
    const stats = report.elevation_statistics;
    const ok = !!(highest && lowest && wh && wl && stats) && sameExported(highest, wh) && sameExported(lowest, wl) &&
      Math.abs((wh.ele ?? NaN) - stats.max_elevation) <= ELEVATION_STAT_M &&
      Math.abs((wl.ele ?? NaN) - stats.min_elevation) <= ELEVATION_STAT_M;
    checks.push(check("R13", "Highest / lowest point (first occurrence, = analysis max / min)", ok,
      `${highest ? coord(highest) : "—"} / ${lowest ? coord(lowest) : "—"}`, `${wh ? coord(wh) : "missing"} / ${wl ? coord(wl) : "missing"}`,
      [`${highest ? exactCoord(highest) : "—"} / ${lowest ? exactCoord(lowest) : "—"}`, `${wh ? exactCoord(wh) : "missing"} / ${wl ? exactCoord(wl) : "missing"}`]));
  }

  // Interpolated markers: position, elevation and on-track, against the browser's own walk.
  const interpolated = expected.filter(e => e.kind === "KM" || e.kind === "MP");
  let worst = 0, worstEle = 0, worstExcess = 0, missing = 0;
  for (const e of interpolated) {
    const w = byName.get(e.name);
    if (!w) { missing++; continue; }
    worst = Math.max(worst, horizontalDistance(e, w, "haversine"));
    if ((e.ele === null) !== (w.ele === null)) worstEle = Infinity;
    else if (e.ele !== null && w.ele !== null) worstEle = Math.max(worstEle, Math.abs(e.ele - w.ele));
    if (e.between) {
      const [a, b] = e.between;
      // On the same path the distance was measured on (geodesic or great circle).
      const excess = horizontalDistance(a, w, resolved) + horizontalDistance(w, b, resolved) - horizontalDistance(a, b, resolved);
      worstExcess = Math.max(worstExcess, excess);
    }
  }
  if (!interpolated.length) checks.push(na("R14", "Distance and halfway marker positions", "Track shorter than the interval and of zero length"));
  else {
    checks.push(check("R14", `Distance and halfway marker positions (≤ ${MARKER_POSITION_M} m)`, missing === 0 && worst <= MARKER_POSITION_M,
      `${interpolated.length} markers`, missing ? `${missing} missing` : `largest offset ${fmtOffset(worst)}`));
    checks.push(check("R15", `Marker elevations (≤ ${MARKER_ELEVATION_M} m)`, missing === 0 && worstEle <= MARKER_ELEVATION_M,
      "interpolated between the two track points", worstEle === Infinity ? "elevation present/absent mismatch" : `largest difference ${fmtOffset(worstEle)}`));
    checks.push(check("R16", `Markers lie on the track (≤ ${ON_TRACK_EXCESS_M} m off)`, missing === 0 && worstExcess <= ON_TRACK_EXCESS_M,
      "on the segment between their two track points", `largest deviation ${fmtOffset(worstExcess)}`));
  }

  const carried = yield* expectedFromGpx10(sourceXml);
  const count = (m: Map<string, string[]>) => [...m.values()].reduce((n, v) => n + v.length, 0);
  if (!carried || (carried.fields.size === 0 && carried.privates.size === 0)) {
    checks.push(na("R17", "GPX 1.0 speed, course and private elements kept", carried ? "None in this GPX 1.0 file" : "The source is not GPX 1.0"));
  } else {
    const found = yield* carriedInOutput(outputXml, source.waypoints.length);
    const difference = (yield* firstDifference(carried.fields, found.fields)) ?? (yield* firstDifference(carried.privates, found.privates));
    checks.push(check("R17", "GPX 1.0 speed, course and private elements kept (in <extensions>)", difference === null,
      `${count(carried.fields)} values, ${count(carried.privates)} elements`,
      difference ?? `${count(found.fields)} values, ${count(found.privates)} elements`));
  }

  const dropped = content.undefinedElements.length ? `; not part of GPX, not exported: ${content.undefinedElements.join(", ")}` : "";
  const trackLabel = "Track names, links, point details and extensions kept";
  checks.push(content.trackValues === 0 && content.track === null && !dropped ? na("R18", trackLabel, "None in the file") :
    check("R18", trackLabel, content.track === null, `${content.trackValues} values`, `${content.track ?? `${content.trackValues} values`}${dropped}`));
  const metadataLabel = "File metadata and extensions kept";
  checks.push(content.metadataValues === 0 && content.metadata === null ? na("R19", metadataLabel, "None in the file") :
    check("R19", metadataLabel, content.metadata === null, `${content.metadataValues} values`, content.metadata ?? `${content.metadataValues} values`));
  return { checks, expected, generated, trackPoints: outPoints.length, measure: own };
}
