// Descriptive content the export must keep: names, comments, links, symbols, accuracy
// values and extensions of routes, waypoints, tracks and points, and the file's metadata.
// Read from the two documents alone, never from the API. Positions, elevations and times
// of track points are R3; GPX 1.0 speed, course and private elements are R17.
import { describe, firstDifference } from "./gpx10";
import { exactTime, parseTime } from "./gpx";
import { BATCH, Steps, runNow } from "./steps";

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
/** The same for the elements read by name in metadataOf, and for links. */
const DEFINED_10_ROOT = ["name", "desc", "author", "email", "url", "urlname", "time", "keywords", "bounds", "wpt", "rte", "trk"];
const DEFINED_11_ROOT = ["metadata", "wpt", "rte", "trk", "extensions"];
const DEFINED_METADATA = ["name", "desc", "author", "copyright", "link", "time", "keywords", "bounds", "extensions"];
const DEFINED_AUTHOR = ["name", "email", "link"];
const DEFINED_COPYRIGHT = ["year", "license"];
const DEFINED_LINK = ["text", "type"];
/** Children read on their own, or by another check. */
const STRUCTURE = ["metadata", "wpt", "rte", "rtept", "trk", "trkseg", "trkpt"];
const NUMERIC = new Set(["ele", "magvar", "geoidheight", "sat", "hdop", "vdop", "pdop", "ageofdgpsdata", "dgpsid", "number"]);

type Fields = Map<string, string[]>;

const kids = (el: Element) => Array.from(el.children);
const trimmed = (el: Element | undefined) => (el?.textContent ?? "").trim();

/** A value as written, except that 1.10 and 1.1, or two spellings of one instant, are equal. */
function normal(name: string, value: string): string {
  if (NUMERIC.has(name) && Number.isFinite(Number(value))) return String(Number(value));
  if (name === "time") {
    try { return exactTime(parseTime(value)); } catch { return value; }
  }
  return value;
}

const linkText = (href: string, text: string, type: string) => `link=${[href.trim(), text, type].filter(Boolean).join(" | ")}`;

/** Both parts, kept apart: "a@b" at "c" is not "a" at "b@c". A missing part is empty. */
const emailText = (id: string | null, domain: string | null) => `id=${JSON.stringify(id ?? "")} domain=${JSON.stringify(domain ?? "")}`;

class Reader {
  readonly root: Element;
  private readonly ns: string | null;
  /** Elements that GPX does not define where they stand, by name, with their count. */
  readonly undefinedElements = new Map<string, number>();

  constructor(xml: Document) {
    this.root = xml.documentElement;
    this.ns = this.root.namespaceURI;
  }

  get isGpx10() { return this.ns === GPX10 || this.root.getAttribute("version") === "1.0"; }

  own(el: Element, name?: string): Element[] {
    return kids(el).filter(c => c.namespaceURI === this.ns && (name === undefined || c.localName === name));
  }

  private noteUndefined(el: Element) {
    const name = el.namespaceURI === this.ns ? el.localName : el.nodeName;
    this.undefinedElements.set(name, (this.undefinedElements.get(name) ?? 0) + 1);
  }

  /**
   * Notes the children from other namespaces, or from none. GPX 1.1 allows them only inside
   * <extensions>; in GPX 1.0 they are private elements, which R17 checks.
   */
  noteForeign(el: Element) {
    if (this.isGpx10) return;
    for (const child of kids(el)) {
      // An <extensions> without a namespace is exported as the GPX one.
      const exported = child.namespaceURI === null && child.localName === "extensions";
      if (child.namespaceURI !== this.ns && !exported) this.noteUndefined(child);
    }
  }

  /** Notes every child GPX does not define, given the names it does. */
  noteUnlisted(el: Element | undefined, defined: string[]) {
    if (!el) return;
    this.noteForeign(el);
    for (const child of this.own(el)) if (!defined.includes(child.localName)) this.noteUndefined(child);
  }

  link(el: Element): string {
    this.noteUnlisted(el, DEFINED_LINK);
    return linkText(el.getAttribute("href") ?? "", trimmed(this.own(el, "text")[0]), trimmed(this.own(el, "type")[0]));
  }

  extensions(el: Element): string[] {
    return this.own(el, "extensions").flatMap(kids).map(e => `extension ${describe(e)}`);
  }

  /** "name=value" of every child GPX defines for `kind`; `skip` names are left to other checks. */
  fields(el: Element, kind: string, skip: string[], withExtensions: boolean): string[] {
    const found: [string, string][] = [];
    this.noteForeign(el);
    for (const child of this.own(el)) {
      const name = child.localName;
      if (skip.includes(name) || STRUCTURE.includes(name)) continue;
      if (name === "extensions") continue;
      if (name === "link") { found.push([name, this.link(child)]); continue; }
      if (this.isGpx10 && ["url", "urlname", "speed", "course"].includes(name)) continue;
      if (!isDefined(kind, name, this.isGpx10)) {
        this.noteUndefined(child);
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

function* contentOf(reader: Reader, waypointLimit: number, withExtensions: boolean): Steps<Content> {
  const content: Content = { routes: new Map(), waypoints: new Map(), track: new Map() };
  const put = (map: Fields, where: string, values: string[]) => { if (values.length) map.set(where, values); };
  const { root } = reader;
  for (const [i, w] of reader.own(root, "wpt").slice(0, waypointLimit).entries()) {
    put(content.waypoints, `waypoint ${i + 1}`, [...position(w), ...reader.fields(w, "wpt", [], withExtensions)]);
    if (i % BATCH === 0) yield;
  }
  for (const [i, r] of reader.own(root, "rte").entries()) {
    put(content.routes, `route ${i + 1}`, reader.fields(r, "rte", [], withExtensions));
    for (const [k, p] of reader.own(r, "rtept").entries()) {
      put(content.routes, `route ${i + 1} point ${k + 1}`, [...position(p), ...reader.fields(p, "rtept", [], withExtensions)]);
      if (k % BATCH === 0) yield;
    }
  }
  for (const [i, t] of reader.own(root, "trk").entries()) {
    put(content.track, `track ${i + 1}`, reader.fields(t, "trk", [], withExtensions));
    for (const [j, s] of reader.own(t, "trkseg").entries()) {
      put(content.track, `track ${i + 1} segment ${j + 1}`, reader.fields(s, "trkseg", [], withExtensions));
      for (const [k, p] of reader.own(s, "trkpt").entries()) {
        put(content.track, `track ${i + 1} segment ${j + 1} point ${k + 1}`, reader.fields(p, "trkpt", ["ele", "time"], withExtensions));
        if (k % BATCH === 0) yield;
      }
    }
  }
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
  reader.noteUnlisted(reader.root, reader.isGpx10 ? DEFINED_10_ROOT : DEFINED_11_ROOT);
  if (reader.isGpx10) {
    set("author name", trimmed(one(holder, "author")));
    // GPX 1.1 needs a domain: an address without "@" is written with domain "unknown"
    const email = trimmed(one(holder, "email"));
    const at = email.indexOf("@");
    if (email) set("author email", at < 0 ? emailText(email, "unknown") : emailText(email.slice(0, at), email.slice(at + 1)));
    const url = trimmed(one(holder, "url")), text = trimmed(one(holder, "urlname"));
    if (url || text) links = [linkText(url, text, "")];
  } else {
    const author = one(holder, "author"), email = one(author, "email"), authorLink = one(author, "link");
    reader.noteUnlisted(holder, DEFINED_METADATA);
    reader.noteUnlisted(author, DEFINED_AUTHOR);
    set("author name", trimmed(one(author, "name")));
    if (email) set("author email", emailText(email.getAttribute("id"), email.getAttribute("domain")));
    if (authorLink) set("author link", reader.link(authorLink));
    const copyright = one(holder, "copyright");
    reader.noteUnlisted(copyright, DEFINED_COPYRIGHT);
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
  return runNow(firstDifference(new Map([["extensions", source.extensions]]), new Map([["extensions", output.extensions]])));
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

export function* compareContent(sourceXml: Document, outputXml: Document, sourceWaypoints: number): Steps<ContentComparison> {
  const source = new Reader(sourceXml), output = new Reader(outputXml);
  const withExtensions = !source.isGpx10; // GPX 1.0 has none; what the API moves there is R17
  const a = yield* contentOf(source, sourceWaypoints, withExtensions);
  const b = yield* contentOf(output, sourceWaypoints, withExtensions);
  const sm = metadataOf(source, withExtensions), om = metadataOf(output, withExtensions);
  return {
    routes: yield* firstDifference(a.routes, b.routes),
    waypoints: yield* firstDifference(a.waypoints, b.waypoints),
    track: yield* firstDifference(a.track, b.track),
    metadata: metadataDifference(sm, om),
    trackValues: [...a.track.values()].reduce((n, v) => n + v.length, 0),
    metadataValues: sm.values.size + sm.links.length + sm.keywords.length + sm.extensions.length,
    undefinedElements: [...source.undefinedElements].map(([name, count]) => `${name} (${count})`),
  };
}
