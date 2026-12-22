// Reads a GPX document (1.0 or 1.1) into plain numbers and text, namespace-agnostic.
// Values are read as written; nothing is rounded.
import type { GeoPoint } from "./geo";

export interface TrackPoint extends GeoPoint {
  /** UTC milliseconds; a time without an offset is read as UTC (GPX 1.1 schema). */
  time: number | null;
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
  for (const node of Array.from(element.children)) if (node.localName === name) return node;
  return null;
}

function children(element: Element, name: string): Element[] {
  return Array.from(element.children).filter(node => node.localName === name);
}

function number(text: string | null | undefined, what: string): number {
  const value = Number(text);
  if (text === null || text === undefined || text.trim() === "" || !Number.isFinite(value)) {
    throw new GpxReadError(`Unreadable ${what}: "${text ?? ""}"`);
  }
  return value;
}

export function parseTime(text: string): number {
  const trimmed = text.trim();
  const hasOffset = /(Z|[+-]\d{2}:?\d{2})$/i.test(trimmed);
  const value = Date.parse(hasOffset ? trimmed : `${trimmed}Z`);
  if (!Number.isFinite(value)) throw new GpxReadError(`Unreadable time: "${text}"`);
  return value;
}

function point(element: Element): GeoPoint {
  const ele = child(element, "ele");
  return {
    lat: number(element.getAttribute("lat"), "latitude"),
    lon: number(element.getAttribute("lon"), "longitude"),
    ele: ele ? number(ele.textContent, "elevation") : null,
  };
}

function text(element: Element, name: string): string | null {
  const node = child(element, name);
  return node ? (node.textContent ?? "") : null;
}

export function parseGpx(source: string): ParsedGpx {
  const xml = new DOMParser().parseFromString(source, "application/xml");
  const root = xml.documentElement;
  if (xml.getElementsByTagName("parsererror").length || !root || root.localName !== "gpx") {
    throw new GpxReadError("The document is not GPX XML.");
  }
  const tracks = children(root, "trk").map(trk =>
    children(trk, "trkseg").map(seg =>
      children(seg, "trkpt").map(element => {
        const time = text(element, "time");
        return { ...point(element), time: time === null ? null : parseTime(time) };
      })
    )
  );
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
