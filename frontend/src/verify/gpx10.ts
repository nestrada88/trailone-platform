// W2 check: what GPX 1.1 has no element for must survive a GPX 1.0 file's conversion.
// Read independently of the API: speed and course of every point, and every private
// (other-namespace) element, from the source; the same values from the output's
// <extensions> (TrackPointExtension v2 for track points, GPX 1.0 elements elsewhere).
import { BATCH, Steps } from "./steps";

const GPX10 = "http://www.topografix.com/GPX/1/0";
const TPX = "http://www.garmin.com/xmlschemas/TrackPointExtension/v2";
const TPX_ORDER = ["hr", "atemp", "wtemp", "depth", "cad", "speed", "course", "bearing"];

export interface Carried {
  /** location -> ordered "name=value" list of speed/course (and the rest of TrackPointExtension) */
  fields: Map<string, string[]>;
  /** location -> private elements, as written by describe() */
  privates: Map<string, string[]>;
}

const kids = (el: Element) => Array.from(el.children);
const named = (el: Element, ns: string, name: string) => kids(el).filter(c => c.namespaceURI === ns && c.localName === name);
const text = (el: Element) => (el.textContent ?? "").trim();

/** A private or extension element with everything inside it: namespace, name, attributes, text, children. */
export function describe(el: Element): string {
  const attributes = Array.from(el.attributes).filter(a => a.name !== "xmlns" && !a.name.startsWith("xmlns:"))
    .map(a => `${a.namespaceURI ? `{${a.namespaceURI}}` : ""}${a.localName}=${JSON.stringify(a.value)}`).sort().join(",");
  const content = Array.from(el.childNodes).map(node => {
    if (node.nodeType === 1) return describe(node as Element);
    return node.nodeType === 3 || node.nodeType === 4 ? (node.textContent ?? "").trim() : "";
  }).join("");
  return `{${el.namespaceURI ?? ""}}${el.localName}[${attributes}](${content})`;
}

/** Every container and point, with a stable location label, in document order. */
function walk(root: Element, ns: string, skipWaypointsAfter: number | null) {
  const out: { where: string; kind: string; el: Element }[] = [{ where: "gpx", kind: "gpx", el: root }];
  named(root, ns, "wpt").forEach((w, i) => { if (skipWaypointsAfter === null || i < skipWaypointsAfter) out.push({ where: `wpt[${i}]`, kind: "wpt", el: w }); });
  named(root, ns, "rte").forEach((r, i) => {
    out.push({ where: `rte[${i}]`, kind: "rte", el: r });
    named(r, ns, "rtept").forEach((p, k) => out.push({ where: `rte[${i}]/rtept[${k}]`, kind: "rtept", el: p }));
  });
  named(root, ns, "trk").forEach((t, i) => {
    out.push({ where: `trk[${i}]`, kind: "trk", el: t });
    named(t, ns, "trkseg").forEach((s, j) => {
      out.push({ where: `trk[${i}]/trkseg[${j}]`, kind: "trkseg", el: s });
      named(s, ns, "trkpt").forEach((p, k) => out.push({ where: `trk[${i}]/trkseg[${j}]/trkpt[${k}]`, kind: "trkpt", el: p }));
    });
  });
  return out;
}

const isPoint = (kind: string) => kind === "wpt" || kind === "rtept" || kind === "trkpt";
const isTpx = (el: Element) => el.namespaceURI === TPX && el.localName === "TrackPointExtension";

/** What the output must carry, derived from a GPX 1.0 source; null for other versions. */
export function* expectedFromGpx10(source: Document): Steps<Carried | null> {
  const root = source.documentElement;
  if (root.namespaceURI !== GPX10) return null;
  const fields = new Map<string, string[]>(), privates = new Map<string, string[]>();
  for (const [i, { where, kind, el }] of walk(root, GPX10, null).entries()) {
    if (i % BATCH === 0) yield;
    const own = kids(el).filter(c => c.namespaceURI !== GPX10);
    const speed = named(el, GPX10, "speed")[0], course = named(el, GPX10, "course")[0];
    if (kind === "trkpt") {
      const tpx = own.find(isTpx);
      const values = new Map<string, string>();
      if (tpx) for (const c of kids(tpx)) values.set(c.localName, text(c));
      // a value already in the extension wins over the GPX 1.0 element
      if (speed && !values.has("speed")) values.set("speed", text(speed));
      if (course && !values.has("course")) values.set("course", text(course));
      if (values.size) fields.set(where, [...values].sort((a, b) => TPX_ORDER.indexOf(a[0]) - TPX_ORDER.indexOf(b[0])).map(([k, v]) => `${k}=${v}`));
      const rest = own.filter(c => !isTpx(c)).map(describe);
      if (rest.length) privates.set(where, rest);
      continue;
    }
    if (isPoint(kind) && (speed || course)) {
      fields.set(where, [course && `course=${text(course)}`, speed && `speed=${text(speed)}`].filter((v): v is string => !!v));
    }
    if (own.length) privates.set(where, own.map(describe));
  }
  return { fields, privates };
}

const GPX11 = "http://www.topografix.com/GPX/1/1";

/** The same structure, read from the output's <extensions>. */
export function* carriedInOutput(output: Document, sourceWaypoints: number): Steps<Carried> {
  const root = output.documentElement;
  const fields = new Map<string, string[]>(), privates = new Map<string, string[]>();
  for (const [i, { where, kind, el }] of walk(root, GPX11, sourceWaypoints).entries()) {
    if (i % BATCH === 0) yield;
    const extensions = named(el, GPX11, "extensions")[0];
    if (!extensions) continue;
    const items = kids(extensions);
    if (kind === "trkpt") {
      const tpx = items.find(isTpx);
      if (tpx && tpx.children.length) fields.set(where, kids(tpx).map(c => `${c.localName}=${text(c)}`));
      const rest = items.filter(c => !isTpx(c)).map(describe);
      if (rest.length) privates.set(where, rest);
      continue;
    }
    const g10 = isPoint(kind) ? items.filter(c => c.namespaceURI === GPX10 && (c.localName === "speed" || c.localName === "course")) : [];
    if (g10.length) fields.set(where, g10.map(c => `${c.localName}=${text(c)}`));
    const rest = items.filter(c => !g10.includes(c)).map(describe);
    if (rest.length) privates.set(where, rest);
  }
  return { fields, privates };
}

/** First location where the two differ, or null. */
export function* firstDifference(expected: Map<string, string[]>, actual: Map<string, string[]>): Steps<string | null> {
  let compared = 0;
  for (const key of new Set([...expected.keys(), ...actual.keys()])) {
    if (++compared % BATCH === 0) yield;
    const a = (expected.get(key) ?? []).join(" ; "), b = (actual.get(key) ?? []).join(" ; ");
    if (a !== b) return `${key}: expected "${a || "nothing"}", found "${b || "nothing"}"`;
  }
  return null;
}
