// Reads a GPX document (1.0 or 1.1) into plain numbers and text. Any GPX namespace is
// accepted, but only elements in the document's own one count: GPX 1.0 allows private
// elements anywhere, and <x:time> is not the point's time.
// Values are read as written; nothing is rounded. An empty element has no value.
import type { GeoPoint } from "./geo";
import { BATCH, Steps, runNow } from "./steps";

export interface TrackPoint extends GeoPoint {
  /** UTC microseconds; a time without an offset is read as UTC (GPX 1.1 schema). */
  time: bigint | null;
}

export interface Waypoint extends GeoPoint {
  name: string | null;
  desc: string | null;
}

export interface ParsedGpx {
  version: string | null;
  /** tracks -> segments -> points, empty segments included */
  tracks: TrackPoint[][][];
  waypoints: Waypoint[];
  routes: number;
}

export class GpxReadError extends Error {}

function child(element: Element, name: string): Element | null {
  return children(element, name)[0] ?? null;
}

function children(element: Element, name: string): Element[] {
  return Array.from(element.children).filter(node => node.localName === name && node.namespaceURI === element.namespaceURI);
}

function number(text: string | null | undefined, what: string): number {
  const value = Number(text);
  if (text === null || text === undefined || text.trim() === "" || !Number.isFinite(value)) {
    throw new GpxReadError(`Unreadable ${what}: "${text ?? ""}"`);
  }
  return value;
}

/**
 * UTC microseconds, the precision the export keeps; further digits are cut, not rounded.
 * Date.parse keeps only milliseconds, so it reads the whole seconds and the fraction is
 * read here. A bigint, because a number cannot hold the microseconds of every year from
 * 1 to 9999.
 */
export function parseTime(text: string): bigint {
  const trimmed = text.trim();
  const fraction = /:\d{1,2}\.(\d+)/.exec(trimmed)?.[1] ?? "";
  const whole = fraction ? trimmed.replace(`.${fraction}`, "") : trimmed;
  const hasOffset = /(Z|[+-]\d{2}:?\d{2})$/i.test(whole);
  const seconds = Date.parse(hasOffset ? whole : `${whole}Z`);
  if (!Number.isFinite(seconds)) throw new GpxReadError(`Unreadable time: "${text}"`);
  return BigInt(seconds) * 1000n + BigInt(fraction.slice(0, 6).padEnd(6, "0"));
}

/** The milliseconds and the microseconds beyond them (0 to 999), also before 1970. */
function splitTime(time: bigint): [number, number] {
  const beyond = ((time % 1000n) + 1000n) % 1000n;
  return [Number((time - beyond) / 1000n), Number(beyond)];
}

/** For the display format, which shows milliseconds. */
export const timeMs = (time: bigint): number => splitTime(time)[0];

/** Every digit read, such as 2026-01-31T08:30:00.000500Z. */
export function exactTime(time: bigint): string {
  const [ms, beyond] = splitTime(time);
  return new Date(ms).toISOString().replace("Z", `${String(beyond).padStart(3, "0")}Z`);
}

function point(element: Element): GeoPoint {
  const ele = text(element, "ele");
  return {
    lat: number(element.getAttribute("lat"), "latitude"),
    lon: number(element.getAttribute("lon"), "longitude"),
    ele: ele === null ? null : number(ele, "elevation"),
  };
}

/** The text as written; null when the element is missing or blank. */
function text(element: Element, name: string): string | null {
  const value = child(element, name)?.textContent ?? "";
  return value.trim() ? value : null;
}

export function parseXml(source: string): Document {
  return new DOMParser().parseFromString(source, "application/xml");
}

export function parseGpx(source: string): ParsedGpx {
  return runNow(readGpx(parseXml(source)));
}

/** The document's plain model, in steps. */
export function* readGpx(xml: Document): Steps<ParsedGpx> {
  const root = xml.documentElement;
  if (xml.getElementsByTagName("parsererror").length || !root || root.localName !== "gpx") {
    throw new GpxReadError("The document is not GPX XML.");
  }
  const tracks: TrackPoint[][][] = [];
  for (const trk of children(root, "trk")) {
    const segments: TrackPoint[][] = [];
    for (const seg of children(trk, "trkseg")) {
      const points: TrackPoint[] = [];
      for (const element of children(seg, "trkpt")) {
        const time = text(element, "time");
        points.push({ ...point(element), time: time === null ? null : parseTime(time) });
        if (points.length % BATCH === 0) yield;
      }
      segments.push(points);
    }
    tracks.push(segments);
  }
  const waypoints = children(root, "wpt").map(element => ({
    ...point(element),
    name: text(element, "name"),
    desc: text(element, "desc"),
  }));
  return { version: root.getAttribute("version"), tracks, waypoints, routes: children(root, "rte").length };
}

/** Non-empty segments in document order, across tracks (the API's segment list). */
export function segmentsOf(gpx: ParsedGpx): TrackPoint[][] {
  return gpx.tracks.flat().filter(segment => segment.length > 0);
}
