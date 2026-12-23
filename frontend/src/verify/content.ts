// Descriptive content the export must keep: names, comments, links, symbols, accuracy
// values and extensions of routes, waypoints, tracks and points, and the file's metadata.
// Read from the two documents alone, never from the API. Positions, elevations and times
// of track points are R3; GPX 1.0 speed, course and private elements are R17.
import { firstDifference } from "./gpx10";
import { parseTime } from "./gpx";

const GPX10 = "http://www.topografix.com/GPX/1/0";

const POINT = ["ele", "time", "magvar", "geoidheight", "name", "cmt", "desc", "src", "link", "sym", "type", "fix", "sat",
  "hdop", "vdop", "pdop", "ageofdgpsdata", "dgpsid", "extensions"];
const LINE = ["name", "cmt", "desc", "src", "link", "number", "type", "extensions"];
/** Elements the GPX 1.1 schema defines, by parent. */
const DEFINED: Record<string, string[]> = {
  gpx: ["extensions"], wpt: POINT, rtept: POINT, trkpt: POINT, rte: LINE, trk: LINE, trkseg: ["extensions"],
};
/** GPX 1.0 has no <type> on routes and tracks. */
const isDefined = (kind: string, name: string, gpx10: boolean) =>
  DEFINED[kind].includes(name) && !(gpx10 && name === "type" && (kind === "rte" || kind === "trk"));
/** Children read on their own, or by another check. */
const STRUCTURE = ["metadata", "wpt", "rte", "rtept", "trk", "trkseg", "trkpt"];
const NUMERIC = new Set(["ele", "magvar", "geoidheight", "sat", "hdop", "vdop", "pdop", "ageofdgpsdata", "dgpsid", "number"]);

type Fields = Map<string, string[]>;

const kids = (el: Element) => Array.from(el.children);
const trimmed = (el: Element | undefined) => (el?.textContent ?? "").trim();

/** An extension element with everything inside it: namespace, name, attributes, text, children. */
function describe(el: Element): string {
  const attributes = Array.from(el.attributes).filter(a => a.name !== "xmlns" && !a.name.startsWith("xmlns:"))
    .map(a => `${a.namespaceURI ? `{${a.namespaceURI}}` : ""}${a.localName}=${JSON.stringify(a.value)}`).sort().join(",");
  const content = Array.from(el.childNodes).map(node => {
    if (node.nodeType === 1) return describe(node as Element);
    return node.nodeType === 3 || node.nodeType === 4 ? (node.textContent ?? "").trim() : "";
  }).join("");
  return `{${el.namespaceURI ?? ""}}${el.localName}[${attributes}](${content})`;
}

/** A value as written, except that 1.10 and 1.1, or two spellings of one instant, are equal. */
function normal(name: string, value: string): string {
  if (NUMERIC.has(name) && Number.isFinite(Number(value))) return String(Number(value));
  if (name === "time") {
    try { return new Date(parseTime(value)).toISOString(); } catch { return value; }
  }
  return value;
}

const linkText = (href: string, text: string, type: string) => `link=${[href.trim(), text, type].filter(Boolean).join(" | ")}`;

class Reader {
  readonly root: Element;
  private readonly ns: string | null;
  /** Elements in the GPX namespace that GPX does not define there, by name, with their count. */
  readonly undefinedElements = new Map<string, number>();

  constructor(text: string) {
    this.root = new DOMParser().parseFromString(text, "application/xml").documentElement;
    this.ns = this.root.namespaceURI;
  }

  get isGpx10() { return this.ns === GPX10 || this.root.getAttribute("version") === "1.0"; }

  own(el: Element, name?: string): Element[] {
    return kids(el).filter(c => c.namespaceURI === this.ns && (name === undefined || c.localName === name));
  }

  link(el: Element): string {
    return linkText(el.getAttribute("href") ?? "", trimmed(this.own(el, "text")[0]), trimmed(this.own(el, "type")[0]));
  }

  extensions(el: Element): string[] {
    return this.own(el, "extensions").flatMap(kids).map(e => `extension ${describe(e)}`);
  }

  /** "name=value" of every child GPX defines for `kind`; `skip` names are left to other checks. */
  fields(el: Element, kind: string, skip: string[], withExtensions: boolean): string[] {
    const found: [string, string][] = [];
    for (const child of this.own(el)) {
      const name = child.localName;
      if (skip.includes(name) || STRUCTURE.includes(name)) continue;
      if (name === "extensions") continue;
      if (name === "link") { found.push([name, this.link(child)]); continue; }
      if (this.isGpx10 && ["url", "urlname", "speed", "course"].includes(name)) continue;
      if (!isDefined(kind, name, this.isGpx10)) {
        this.undefinedElements.set(name, (this.undefinedElements.get(name) ?? 0) + 1);
        continue;
      }
      const value = trimmed(child);
      if (value) found.push([name, `${name}=${normal(name, value)}`]); // an empty element holds nothing to keep
    }
    if (this.isGpx10) {
      const url = trimmed(this.own(el, "url")[0]), text = trimmed(this.own(el, "urlname")[0]);
      if (url || text) found.push(["link", linkText(url, text, "")]);
    }
    if (withExtensions) this.extensions(el).forEach(e => found.push(["~", e]));
    return found.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0)).map(([, text]) => text);
  }
}

function position(el: Element): string[] {
  const lon = Number(el.getAttribute("lon"));
  // +180 is exported as -180, the same meridian
  return [`lat=${Number(el.getAttribute("lat"))}`, `lon=${lon === 180 ? -180 : lon}`];
}

interface Content {
  routes: Fields;
  waypoints: Fields;
  track: Fields;
}

function contentOf(reader: Reader, waypointLimit: number, withExtensions: boolean): Content {
  const content: Content = { routes: new Map(), waypoints: new Map(), track: new Map() };
  const put = (map: Fields, where: string, values: string[]) => { if (values.length) map.set(where, values); };
  const { root } = reader;
  reader.own(root, "wpt").slice(0, waypointLimit).forEach((w, i) =>
    put(content.waypoints, `waypoint ${i + 1}`, [...position(w), ...reader.fields(w, "wpt", [], withExtensions)]));
  reader.own(root, "rte").forEach((r, i) => {
    put(content.routes, `route ${i + 1}`, reader.fields(r, "rte", [], withExtensions));
    reader.own(r, "rtept").forEach((p, k) =>
      put(content.routes, `route ${i + 1} point ${k + 1}`, [...position(p), ...reader.fields(p, "rtept", [], withExtensions)]));
  });
  reader.own(root, "trk").forEach((t, i) => {
    put(content.track, `track ${i + 1}`, reader.fields(t, "trk", [], withExtensions));
    reader.own(t, "trkseg").forEach((s, j) => {
      put(content.track, `track ${i + 1} segment ${j + 1}`, reader.fields(s, "trkseg", [], withExtensions));
      reader.own(s, "trkpt").forEach((p, k) =>
        put(content.track, `track ${i + 1} segment ${j + 1} point ${k + 1}`, reader.fields(p, "trkpt", ["ele", "time"], withExtensions)));
    });
  });
  return content;
}

interface Metadata {
  /** name, desc, author and copyright parts that have a value */
  values: Map<string, string>;
  links: string[];
  keywords: string[];
  extensions: string[];
}

function metadataOf(reader: Reader, withExtensions: boolean): Metadata {
  const values = new Map<string, string>();
  const set = (name: string, value: string) => { if (value) values.set(name, value); };
  const holder = reader.isGpx10 ? reader.root : reader.own(reader.root, "metadata")[0];
  const one = (el: Element | undefined, name: string) => (el ? reader.own(el, name)[0] : undefined);
  set("name", trimmed(one(holder, "name")));
  set("desc", trimmed(one(holder, "desc")));
  let links: string[] = [];
  if (reader.isGpx10) {
    set("author name", trimmed(one(holder, "author")));
    // GPX 1.1 needs a domain: an address without "@" is written with domain "unknown"
    const email = trimmed(one(holder, "email"));
    set("author email", email && !email.includes("@") ? `${email}@unknown` : email);
    const url = trimmed(one(holder, "url")), text = trimmed(one(holder, "urlname"));
    if (url || text) links = [linkText(url, text, "")];
  } else {
    const author = one(holder, "author"), email = one(author, "email"), authorLink = one(author, "link");
    set("author name", trimmed(one(author, "name")));
    if (email) set("author email", `${email.getAttribute("id") ?? ""}@${email.getAttribute("domain") ?? ""}`);
    if (authorLink) set("author link", reader.link(authorLink));
    const copyright = one(holder, "copyright");
    set("copyright holder", (copyright?.getAttribute("author") ?? "").trim());
    set("copyright year", trimmed(one(copyright, "year")));
    set("copyright license", trimmed(one(copyright, "license")));
    if (holder) links = reader.own(holder, "link").map(l => reader.link(l));
  }
  return {
    values, links,
    keywords: trimmed(one(holder, "keywords")).split(",").map(k => k.trim()).filter(Boolean),
    extensions: withExtensions ? [...(holder ? reader.extensions(holder) : []), ...reader.extensions(reader.root).map(e => `file ${e}`)] : [],
  };
}

/** What the source says must still be said. The API may add its link, its keywords and missing fields. */
function metadataDifference(source: Metadata, output: Metadata): string | null {
  for (const [name, value] of source.values) {
    if (output.values.get(name) !== value) return `${name}: expected "${value}", found "${output.values.get(name) ?? "nothing"}"`;
  }
  const kept = output.links.slice(0, source.links.length);
  if (kept.join("\n") !== source.links.join("\n")) return `links: expected "${source.links.join("; ")}", found "${kept.join("; ") || "nothing"}"`;
  if (output.links.length > source.links.length + 1) return `links: ${output.links.length - source.links.length} added, at most 1 expected`;
  const keyword = source.keywords.find(k => !output.keywords.includes(k));
  if (keyword !== undefined) return `keyword "${keyword}" is missing`;
  return firstDifference(new Map([["extensions", source.extensions]]), new Map([["extensions", output.extensions]]));
}

export interface ContentComparison {
  /** first difference, or null when everything is kept */
  routes: string | null;
  waypoints: string | null;
  track: string | null;
  metadata: string | null;
  /** values compared */
  trackValues: number;
  metadataValues: number;
  /** source elements GPX does not define where they stand, for example "speed (120)" */
  undefinedElements: string[];
}

export function compareContent(sourceText: string, outputText: string, sourceWaypoints: number): ContentComparison {
  const source = new Reader(sourceText), output = new Reader(outputText);
  const withExtensions = !source.isGpx10; // GPX 1.0 has none; what the API moves there is R17
  const a = contentOf(source, sourceWaypoints, withExtensions), b = contentOf(output, sourceWaypoints, withExtensions);
  const sm = metadataOf(source, withExtensions), om = metadataOf(output, withExtensions);
  return {
    routes: firstDifference(a.routes, b.routes),
    waypoints: firstDifference(a.waypoints, b.waypoints),
    track: firstDifference(a.track, b.track),
    metadata: metadataDifference(sm, om),
    trackValues: [...a.track.values()].reduce((n, v) => n + v.length, 0),
    metadataValues: sm.values.size + sm.links.length + sm.keywords.length + sm.extensions.length,
    undefinedElements: [...source.undefinedElements].map(([name, count]) => `${name} (${count})`),
  };
}
