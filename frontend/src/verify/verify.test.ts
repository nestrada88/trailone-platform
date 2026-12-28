/// <reference types="vite/client" />
// Step-verification battery, browser side.
// 1. Real API output (fixtures written by scripts/gen_verify_fixtures.py) passes every check.
// 2. Every kind of tampering fails the check that guards it.
// 3. Parsing, arithmetic and hashing outliers.
import { describe, expect, it } from "vitest";
import type { AnalyzeResponse } from "../api/client";
import { Check, estimate, importChecks, reviewChecks } from "./checks";
import { distance3d, horizontalDistance, interpolate } from "./geo";
import { GpxReadError, exactTime, parseGpx, parseTime, timeMs } from "./gpx";
import { ExpectedMarker, countDistanceMarkers, distanceMarkerRange, expectedMarkers, markerDecimals, markerLabel, sourceFacts } from "./measure";
import { sha256Fallback, sha256Hex } from "./sha256";

type Fixture = {
  case: string; prefix: string; step_km: string; method: "auto" | "geodesic" | "haversine";
  source: string; analysis: AnalyzeResponse; output: string;
  headers: { waypoints_generated: string; total_distance_m: string; distance_method: "geodesic" | "haversine" };
};

const FIXTURES: Fixture[] = Object.values(
  import.meta.glob<string>("./__fixtures__/*.json", { eager: true, query: "?raw", import: "default" })
).map(text => JSON.parse(text) as Fixture);
const fixture = (name: string) => FIXTURES.find(f => f.case === name) as Fixture;

function review(f: Fixture, output = f.output, overrides: Partial<Parameters<typeof reviewChecks>[0]> = {}) {
  const source = parseGpx(f.source);
  const facts = sourceFacts(source);
  const est = estimate(f.analysis, facts, Number(f.step_km), f.method, false);
  return reviewChecks({
    source, report: f.analysis, prefix: f.prefix, stepKm: Number(f.step_km), method: f.method,
    headerCount: Number(f.headers.waypoints_generated), serverTotalM: Number(f.headers.total_distance_m),
    serverMethod: f.headers.distance_method, geocoding: null, estimateTotal: est.total,
    sourceText: f.source, outputText: output, ...overrides,
  });
}

const failed = (checks: Check[]) => checks.filter(c => c.status === "fail").map(c => c.id);

describe("real API output (fixtures)", () => {
  it("covers every battery case", () => {
    expect(FIXTURES.length).toBe(29);
  });

  for (const f of FIXTURES) {
    it(`${f.case}: import checks pass`, () => {
      const checks = importChecks(f.analysis, sourceFacts(parseGpx(f.source)));
      expect(failed(checks)).toEqual([]);
    });

    it(`${f.case}: the Configure estimate equals the generated count`, () => {
      const est = estimate(f.analysis, sourceFacts(parseGpx(f.source)), Number(f.step_km), f.method, false);
      expect(est.total).toBe(Number(f.headers.waypoints_generated));
      expect(est.method).toBe(f.headers.distance_method);
      expect(est.totalM).toBe(Number(f.headers.total_distance_m));
    });

    it(`${f.case}: review checks`, () => {
      const ids = failed(review(f).checks);
      // Since W1 the antimeridian and near-pole cases pass too.
      expect(ids).toEqual([]);
    });
  }

  it("GPX 1.0 speed, course and private elements are checked (R17)", () => {
    const r17 = (name: string) => review(fixture(name)).checks.find(c => c.id === "R17");
    expect(r17("gpx10_fields")?.status).toBe("pass");
    expect(r17("gpx10_fields")?.expected).toBe("11 values, 6 elements") // 2 wpt + 2 rtept + 2 + 3 + 1 + 1 trkpt; root, wpt, rte, trk, trkseg, trkpt;
    expect(r17("gpx10")?.status).toBe("na");
    expect(r17("gaps")?.status).toBe("na");
  });

  it("zero-length and shorter-than-step tracks mark position checks not applicable", () => {
    expect(review(fixture("zero_length")).checks.find(c => c.id === "R14")?.status).toBe("na");
    expect(review(fixture("no_elevation")).checks.find(c => c.id === "R13")?.status).toBe("na");
    expect(review(fixture("two_points")).checks.find(c => c.id === "R5")?.status).toBe("na");
  });
});

// ---------------------------------------------------------------- tampering

const BASE = "source_waypoints";

function mutate(transform: (doc: Document) => void, name = BASE): string {
  const doc = new DOMParser().parseFromString(fixture(name).output, "application/xml");
  transform(doc);
  return new XMLSerializer().serializeToString(doc);
}

const all = (doc: Document, tag: string) => Array.from(doc.getElementsByTagNameNS("*", tag));
const named = (doc: Document, name: string) =>
  all(doc, "wpt").find(w => w.getElementsByTagNameNS("*", "name")[0]?.textContent === name) as Element;
const metresNorth = (el: Element, metres: number) =>
  el.setAttribute("lat", String(Number(el.getAttribute("lat")) + metres / 111_320));

describe("tampered output fails the check that guards it", () => {
  const cases: [string, string, (doc: Document) => void][] = [
    ["track point moved 1e-9 degree", "R3", d => { const p = all(d, "trkpt")[5]; p.setAttribute("lat", String(Number(p.getAttribute("lat")) + 1e-9)); }],
    ["track point elevation changed", "R3", d => { all(d, "trkpt")[3].getElementsByTagNameNS("*", "ele")[0].textContent = "999"; }],
    ["track point removed", "R2", d => { const p = all(d, "trkpt")[4]; p.parentNode?.removeChild(p); }],
    ["track point added", "R2", d => { const p = all(d, "trkpt")[4]; p.parentNode?.insertBefore(p.cloneNode(true), p); }],
    ["track points swapped", "R3", d => { const [a, b] = all(d, "trkpt").slice(2, 4); a.parentNode?.insertBefore(b, a); }],
    ["segment split (same points)", "R2", d => {
      const seg = all(d, "trkseg")[0]; const split = seg.cloneNode(false) as Element;
      const pts = all(d, "trkpt").slice(10); pts.forEach(p => split.appendChild(p)); seg.parentNode?.appendChild(split);
    }],
    ["original waypoint renamed", "R5", d => { all(d, "wpt")[0].getElementsByTagNameNS("*", "name")[0].textContent = "Other"; }],
    ["original waypoint removed", "R5", d => { const w = all(d, "wpt")[1]; w.parentNode?.removeChild(w); }],
    ["distance marker removed", "R8", d => { const w = named(d, "BAT_KM000.50"); w.parentNode?.removeChild(w); }],
    ["extra marker added", "R8", d => { const w = named(d, "BAT_KM000.50"); w.parentNode?.insertBefore(w.cloneNode(true), w); }],
    ["marker renamed", "R9", d => { named(d, "BAT_KM000.50").getElementsByTagNameNS("*", "name")[0].textContent = "BAT_KM000.55"; }],
    ["marker description changed", "R10", d => { named(d, "BAT_KM000.25").getElementsByTagNameNS("*", "desc")[0].textContent = "1 km"; }],
    ["marker moved 0.6 m", "R14", d => metresNorth(named(d, "BAT_KM000.50"), 0.6)],
    ["marker elevation off by 1 m", "R15", d => {
      const e = named(d, "BAT_KM000.75").getElementsByTagNameNS("*", "ele")[0]; e.textContent = String(Number(e.textContent) + 1);
    }],
    ["halfway moved 2 m", "R14", d => metresNorth(named(d, "BAT_MP"), 2)],
    ["trail head moved", "R11", d => metresNorth(named(d, "BAT_TH"), 0.01)],
    ["trail end moved", "R12", d => metresNorth(named(d, "BAT_TE"), 0.01)],
    ["highest point at another track point", "R13", d => {
      const h = named(d, "BAT_HE"), l = named(d, "BAT_LE");
      h.setAttribute("lat", l.getAttribute("lat") as string);
    }],
    ["track point time changed", "R3", d => {
      const p = all(d, "trkpt")[0]; const t = d.createElementNS(p.namespaceURI, "time"); t.textContent = "2026-01-01T00:00:00Z"; p.appendChild(t);
    }],
    ["version downgraded", "R1", d => { d.documentElement.setAttribute("version", "1.0"); }],
  ];

  for (const [what, id, transform] of cases) {
    it(`${what} → ${id}`, () => {
      const ids = failed(review(fixture(BASE), mutate(transform)).checks);
      expect(ids).toContain(id);
    });
  }

  const g10: [string, (doc: Document) => void][] = [
    ["track point speed dropped", d => { const s = d.getElementsByTagNameNS("http://www.garmin.com/xmlschemas/TrackPointExtension/v2", "speed")[0]; s.parentNode?.removeChild(s); }],
    ["track point course changed", d => { d.getElementsByTagNameNS("http://www.garmin.com/xmlschemas/TrackPointExtension/v2", "course")[0].textContent = "46"; }],
    ["waypoint speed dropped", d => { const s = d.getElementsByTagNameNS("http://www.topografix.com/GPX/1/0", "speed")[0]; s.parentNode?.removeChild(s); }],
    ["private element dropped", d => { const s = d.getElementsByTagNameNS("urn:x", "s")[0]; s.parentNode?.removeChild(s); }],
    ["private attribute changed", d => { d.getElementsByTagNameNS("urn:x", "priv")[0].setAttribute("kind", "other"); }],
    ["heart rate dropped from an existing extension", d => { const s = d.getElementsByTagNameNS("http://www.garmin.com/xmlschemas/TrackPointExtension/v2", "hr")[0]; s.parentNode?.removeChild(s); }],
  ];
  for (const [what, transform] of g10) {
    it(`GPX 1.0: ${what} → R17`, () => {
      const f = fixture("gpx10_fields");
      expect(failed(review(f, mutate(transform, "gpx10_fields")).checks)).toEqual(["R17"]);
    });
  }

  const inPrivate = (d: Document, name: string) => d.getElementsByTagNameNS("urn:x", name)[0];
  const nested: [string, (doc: Document) => void][] = [
    ["attribute changed", d => inPrivate(d, "data").setAttributeNS("urn:x", "ns1:kind", "fuel")],
    ["nested attribute changed", d => inPrivate(d, "flow").setAttribute("unit", "l/h")],
    ["nested element renamed", d => {
      const flow = inPrivate(d, "flow"), other = d.createElementNS("urn:x", "depth");
      other.setAttribute("unit", "l/s"); other.textContent = "2"; flow.parentNode?.replaceChild(other, flow);
    }],
  ];
  for (const [what, transform] of nested) {
    it(`GPX 1.0 private element: ${what} → R17`, () => {
      expect(failed(review(fixture("gpx10_private"), mutate(transform, "gpx10_private")).checks)).toEqual(["R17"]);
    });
  }

  it("a waypoint name emptied in the output → R5", () => {
    const output = mutate(d => { all(d, "wpt")[1].getElementsByTagNameNS("*", "name")[0].textContent = ""; }, "empty_elements");
    expect(failed(review(fixture("empty_elements"), output).checks)).toEqual(["R5"]);
  });

  // Everything the export must keep besides geometry (E1): each loss fails its check, and only that one.
  const TPX2 = "http://www.garmin.com/xmlschemas/TrackPointExtension/v2";
  const drop = (el: Element | undefined) => { if (!el) throw new Error("nothing to drop"); el.parentNode?.removeChild(el); };
  const inside = (d: Document, parent: string, tag: string) => all(d, tag).filter(e => (e.parentNode as Element).localName === parent);
  const rich: [string, string, (doc: Document) => void][] = [
    ["heart rate changed", "R18", d => { d.getElementsByTagNameNS(TPX2, "hr")[1].textContent = "126"; }],
    ["track point extension dropped", "R18", d => drop(inside(d, "trkpt", "extensions")[1])],
    ["second track point link dropped", "R18", d => drop(inside(d, "trkpt", "link")[1])],
    ["track point accuracy changed", "R18", d => { inside(d, "trkpt", "hdop")[0].textContent = "9"; }],
    ["track name changed", "R18", d => { inside(d, "trk", "name")[0].textContent = "Other"; }],
    ["second track link dropped", "R18", d => drop(inside(d, "trk", "link")[1])],
    ["segment extension dropped", "R18", d => drop(inside(d, "trkseg", "extensions")[0])],
    ["extension added to a track point", "R18", d => {
      const e = d.createElementNS("http://www.topografix.com/GPX/1/1", "extensions"); e.appendChild(d.createElementNS("urn:x", "n"));
      all(d, "trkpt")[2].appendChild(e);
    }],
    ["route point moved", "R4", d => metresNorth(all(d, "rtept")[1], 5)],
    ["route point removed", "R4", d => drop(all(d, "rtept")[1])],
    ["route name changed", "R4", d => { inside(d, "rte", "name")[0].textContent = "Other"; }],
    ["route extension dropped", "R4", d => drop(inside(d, "rte", "extensions")[0])],
    ["second route point link dropped", "R4", d => drop(inside(d, "rtept", "link")[1])],
    ["waypoint time changed", "R5", d => { inside(d, "wpt", "time")[0].textContent = "2026-01-01T09:00:01Z"; }],
    ["waypoint symbol changed", "R5", d => { inside(d, "wpt", "sym")[0].textContent = "Flag"; }],
    ["second waypoint link dropped", "R5", d => drop(inside(d, "wpt", "link")[1])],
    ["waypoint extension attribute changed", "R5", d => { d.getElementsByTagNameNS("urn:x", "w")[0].setAttribute("k", "1"); }],
    ["file name changed", "R19", d => { inside(d, "metadata", "name")[0].textContent = "Other"; }],
    ["author email changed", "R19", d => { all(d, "email")[0].setAttribute("id", "eva"); }],
    ["author link dropped", "R19", d => drop(inside(d, "author", "link")[0])],
    ["copyright year changed", "R19", d => { all(d, "year")[0].textContent = "2021"; }],
    ["second file link dropped", "R19", d => drop(inside(d, "metadata", "link")[1])],
    ["file keyword dropped", "R19", d => { all(d, "keywords")[0].textContent = "ridge"; }],
    ["metadata extension dropped", "R19", d => drop(inside(d, "metadata", "extensions")[0])],
    ["file extension dropped", "R19", d => drop(inside(d, "gpx", "extensions")[0])],
  ];
  for (const [what, id, transform] of rich) {
    it(`rich GPX 1.1: ${what} → ${id}`, () => {
      expect(failed(review(fixture("rich"), mutate(transform, "rich")).checks)).toEqual([id]);
    });
  }

  // Empty, incomplete and unqualified details: what the export used to do to them, and other losses.
  const NS11 = "http://www.topografix.com/GPX/1/1";
  const requalify = (el: Element) => {
    const copy = el.ownerDocument.createElementNS(NS11, el.localName);
    Array.from(el.attributes).filter(a => a.name !== "xmlns").forEach(a => copy.setAttribute(a.name, a.value));
    copy.append(...Array.from(el.childNodes));
    el.replaceWith(copy);
  };
  const unqualified = (d: Document, name: string) => d.getElementsByTagNameNS(null, name)[0];
  const unusual: [string, string, (doc: Document) => void][] = [
    ["\"None\" as the email domain", "R19", d => { all(d, "email")[0].setAttribute("domain", "None"); }],
    ["email split at the wrong @", "R19", d => { all(d, "email")[0].setAttribute("id", "ana"); all(d, "email")[0].setAttribute("domain", "home@"); }],
    ["empty author link dropped", "R19", d => drop(inside(d, "author", "link")[0])],
    ["empty file link dropped", "R19", d => drop(inside(d, "metadata", "link")[0])],
    ["empty waypoint link dropped", "R5", d => drop(inside(d, "wpt", "link")[0])],
    ["empty route link dropped", "R4", d => drop(inside(d, "rte", "link")[0])],
    ["empty track point link dropped", "R18", d => drop(inside(d, "trkpt", "link")[0])],
    ["metadata extension moved to the GPX namespace", "R19", d => requalify(unqualified(d, "meta"))],
    ["file extension moved to the GPX namespace", "R19", d => requalify(unqualified(d, "root"))],
    ["waypoint extension moved to the GPX namespace", "R5", d => requalify(unqualified(d, "w"))],
    ["route point extension moved to the GPX namespace", "R4", d => requalify(unqualified(d, "rp"))],
    ["track point extension moved to the GPX namespace", "R18", d => requalify(unqualified(d, "p"))],
    ["nested element moved to the GPX namespace", "R18", d => requalify(unqualified(d, "p").getElementsByTagNameNS(null, "part")[1])],
  ];
  for (const [what, id, transform] of unusual) {
    it(`unusual GPX 1.1: ${what} → ${id}`, () => {
      expect(failed(review(fixture("unusual_elements"), mutate(transform, "unusual_elements")).checks)).toEqual([id]);
    });
  }

  it("an email id and domain joined differently → R19", () => {
    const f = fixture("rich");
    const source = f.source.replace('id="ana" domain="example.com"', 'id="a@b" domain="c"');
    const output = (id: string, domain: string) => f.output.replace('id="ana" domain="example.com"', `id="${id}" domain="${domain}"`);
    const ids = (text: string) => failed(review(f, text, { sourceText: source }).checks);
    expect(source).not.toBe(f.source);
    expect(ids(output("a@b", "c"))).toEqual([]);
    expect(ids(output("a", "b@c"))).toEqual(["R19"]);
  });

  // UTF-8 bytes read as ISO-8859-1, which the export did where the file's label said so.
  const garble = (el: Element) => {
    el.textContent = String.fromCharCode(...new TextEncoder().encode(el.textContent ?? ""));
  };
  const labelled: [string, string, string, (doc: Document) => Element][] = [
    ["file link", "R19", "encoding_label", d => inside(d, "metadata", "link")[1]],
    ["waypoint link", "R5", "encoding_label", d => inside(d, "wpt", "link")[1]],
    ["route link", "R4", "encoding_label", d => inside(d, "rte", "link")[1]],
    ["track link", "R18", "encoding_label", d => inside(d, "trk", "link")[1]],
    ["track point link", "R18", "encoding_label", d => inside(d, "trkpt", "link")[1]],
    ["private element", "R17", "gpx10_encoding_label", d => all(d, "p")[0]],
  ];
  for (const [what, id, name, find] of labelled) {
    it(`wrong encoding label: garbled ${what} → ${id}`, () => {
      const output = mutate(d => { const el = find(d); garble(el.getElementsByTagNameNS("*", "text")[0] ?? el); }, name);
      expect(output).toContain("VolcÃ¡n");
      expect(failed(review(fixture(name), output).checks)).toEqual([id]);
    });
  }

  it("GPX 1.0: a private element moved to the GPX namespace → R17", () => {
    const output = mutate(d => requalify(unqualified(d, "p")), "gpx10_no_namespace");
    expect(failed(review(fixture("gpx10_no_namespace"), output).checks)).toEqual(["R17"]);
  });

  it("the count of distance markers comes from the browser's own distance", () => {
    // The API reports a total 0.009 % too long, inside the total's tolerance, and places one
    // marker past the true end: every API figure agrees with every other.
    const f = fixture("exact_multiple");
    const source = parseGpx(f.source), facts = sourceFacts(source), real = facts.geodesic.totalM;
    const stepKm = (real * 1.00005) / 4 / 1000, reported = real * 1.00009;
    const honest = expectedMarkers({ source, prefix: "BAT", stepKm, method: "geodesic" });
    expect(honest.filter(m => m.kind === "KM")).toHaveLength(3);
    const end = honest.find(m => m.kind === "TE") as ExpectedMarker;
    const false4 = { ...end, ...markerLabel(4 * stepKm, markerDecimals(stepKm), "BAT") };
    const markers = honest.flatMap(m => (m.kind === "TE" ? [false4, m] : [m]));
    const wpts = markers.map(m => `<wpt lat="${m.lat}" lon="${m.lon}"><ele>${m.ele}</ele><name>${m.name}</name><desc>${m.desc}</desc></wpt>`).join("");
    const output = `<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">${wpts}${f.source.slice(f.source.indexOf("<trk>"))}`;
    const report: AnalyzeResponse = JSON.parse(JSON.stringify(f.analysis));
    report.distance.geodesic = { total_distance_m: reported, gap_distance_m: 0 };
    const result = failed(review(f, output, { report, stepKm, headerCount: markers.length, serverTotalM: reported, estimateTotal: markers.length }).checks);
    expect(result).toEqual(expect.arrayContaining(["R8", "R9"]));
  });

  it("a marker on the very end may be placed or not, within rounding", () => {
    const f = fixture("exact_multiple");
    const total = sourceFacts(parseGpx(f.source)).geodesic.totalM;
    expect(distanceMarkerRange(total, total / 4)).toEqual({ min: 3, max: 4 });
    expect(distanceMarkerRange(total, total / 4 + 0.001)).toEqual({ min: 3, max: 3 });
    expect(distanceMarkerRange(total, total / 4 - 0.001)).toEqual({ min: 4, max: 4 });
    expect(distanceMarkerRange(0, 1)).toEqual({ min: 0, max: 0 });
  });

  it("says which source elements GPX does not define and were not exported", () => {
    const f = fixture("two_points");
    const source = f.source.replace("</trkpt>", "<speed>1.5</speed></trkpt>");
    const r18 = review({ ...f, source }).checks.find(c => c.id === "R18");
    expect(r18?.status).toBe("pass");
    expect(r18?.actual).toContain("speed (1)");
  });

  it("names them at every level and from every namespace", () => {
    const f = fixture("rich"), other = '<x:other/><x:extensions/><plain xmlns=""/><unknown/>';
    const levels = ["metadata", "author", "copyright", "wpt", "rte", "rtept", "trk", "trkseg", "trkpt", "link", "gpx"];
    for (const level of levels) {
      const source = f.source.replace(new RegExp(`</${level}>`), `${other}</${level}>`);
      expect(source, level).not.toBe(f.source);
      const r18 = review({ ...f, source }).checks.find(c => c.id === "R18");
      expect(r18?.status, level).toBe("pass");
      expect(r18?.actual, level).toMatch(/not exported: (?=.*x:other \(1\))(?=.*x:extensions \(1\))(?=.*plain \(1\))(?=.*unknown \(1\))/);
    }
  });

  it("names nothing in files that hold only what GPX defines", () => {
    for (const f of FIXTURES) {
      expect(review(f).checks.find(c => c.id === "R18")?.actual, f.case).not.toContain("not exported");
    }
  });

  it("a marker name one unit off in its last decimal fails", () => {
    const rename = (d: Document) => {
      named(d, "BAT_KM000.007813").getElementsByTagNameNS("*", "name")[0].textContent = "BAT_KM000.007812";
    };
    expect(failed(review(fixture("half_step"), mutate(rename, "half_step")).checks)).toContain("R9");
  });

  it("a marker moved 0.4 m stays within tolerance", () => {
    expect(failed(review(fixture(BASE), mutate(d => metresNorth(named(d, "BAT_KM000.50"), 0.4))).checks)).toEqual([]);
  });

  it("reported count, distance and method disagreements fail", () => {
    const f = fixture(BASE);
    expect(failed(review(f, f.output, { headerCount: 99 }).checks)).toContain("R8");
    expect(failed(review(f, f.output, { serverTotalM: Number(f.headers.total_distance_m) * 1.001 }).checks)).toContain("R7");
    expect(failed(review(f, f.output, { serverMethod: "haversine" }).checks)).toContain("R6");
    expect(failed(review(f, f.output, { serverTotalM: null }).checks)).toContain("R7");
  });

  it("place names are accepted only when geocoding was on", () => {
    const f = fixture(BASE);
    const withPlace = mutate(d => { named(d, "BAT_KM000.25").getElementsByTagNameNS("*", "desc")[0].textContent = "0.25 km Marker \u2014 San Juan"; });
    expect(failed(review(f, withPlace).checks)).toContain("R10");
    expect(failed(review(f, withPlace, { geocoding: { resolved: 1, unresolved: 0, skipped: 0 } }).checks)).toEqual([]);
  });

  it("a time off by one microsecond fails, in the output and in the analysis", () => {
    const f = fixture("microsecond_times");
    const shifted = (parent: string) => mutate(d => {
      const time = inside(d, parent, "time")[0];
      time.textContent = exactTime(parseTime(time.textContent as string) + 1n);
    }, "microsecond_times");
    expect(failed(review(f, shifted("trkpt")).checks)).toEqual(["R3"]);
    expect(failed(review(f, shifted("wpt")).checks)).toEqual(["R5"]);

    const facts = sourceFacts(parseGpx(f.source));
    const time = f.analysis.time as NonNullable<AnalyzeResponse["time"]>;
    const i9 = (change: Partial<typeof time>) =>
      importChecks({ ...f.analysis, time: { ...time, ...change } }, facts).find(c => c.id === "I9") as Check;
    expect(i9({ backward_steps: 1 }).status).toBe("fail");
    const first = i9({ first: "2026-01-01T10:00:00.000501Z" });
    expect(first.status).toBe("fail");
    expect(first.expected).toContain("10:00:00.000500Z"); // the exact values show the difference
    expect(first.actual).toContain("10:00:00.000501Z");
  });

  it("server analysis that disagrees with the file fails the import checks", () => {
    const f = fixture("gaps");
    const facts = sourceFacts(parseGpx(f.source));
    const tampered: AnalyzeResponse = JSON.parse(JSON.stringify(f.analysis));
    tampered.total_points += 1;
    tampered.distance.haversine.total_distance_m *= 1.0002;
    tampered.distance.gap_count = 0;
    tampered.start_point.latitude += 1e-12;
    expect(failed(importChecks(tampered, facts))).toEqual(expect.arrayContaining(["I1", "I5", "I10", "I11"]));
    const ok = JSON.parse(JSON.stringify(f.analysis)) as AnalyzeResponse;
    ok.distance.haversine.total_distance_m *= 1.00009; // inside 0.01 %
    expect(failed(importChecks(ok, facts))).toEqual([]);
  });
});

// ---------------------------------------------------------------- estimate

describe("Configure estimate", () => {
  it("predicts the cap before generation, with the API's minimum step", () => {
    const f = fixture("exact_multiple");
    const facts = sourceFacts(parseGpx(f.source));
    const total = f.analysis.distance.geodesic?.total_distance_m as number;
    const tight = estimate(f.analysis, facts, total / 4996 / 1000, "geodesic", false);
    expect(tight.total).toBe(5001); // the boundary the API used to let through
    expect(tight.overCap).toBe(true);
    expect(tight.minimumStepKm).toBe(Math.ceil(total / 4995) / 1000);
    expect(estimate(f.analysis, facts, tight.minimumStepKm as number, "geodesic", false).overCap).toBe(false);
  });

  it("plans place-name lookups against the server limits", () => {
    const f = fixture("exact_multiple");
    const facts = sourceFacts(parseGpx(f.source));
    const est = estimate(f.analysis, facts, 0.01, "geodesic", true);
    expect(est.total).toBeGreaterThan(200);
    expect(est.geocodePlanned).toBe(200);
    expect(est.geocodeSkipped).toBe(est.total - 200);
    expect(est.geocodeMinSeconds).toBe(200);
  });

  it("uses the browser figure where the API skipped geodesic (over 50,000 points)", () => {
    const f = fixture("gaps");
    const facts = sourceFacts(parseGpx(f.source));
    const report: AnalyzeResponse = { ...f.analysis, distance: { ...f.analysis.distance, geodesic: null } };
    const est = estimate(report, facts, 1, "geodesic", false);
    expect(est.totalSource).toBe("browser");
    expect(est.totalM).toBe(facts.geodesic.totalM);
  });
});

// ---------------------------------------------------------------- arithmetic and parsing

describe("arithmetic", () => {
  it("measures half a turn between opposite points, where rounding passes 1", () => {
    const a = { lat: 86.9738, lon: -73.2269, ele: null }, b = { lat: -86.9738, lon: 106.7731, ele: null };
    expect(horizontalDistance(a, b, "haversine")).toBeCloseTo(Math.PI * 6_371_000, 0);
  });

  it("counts markers with the API's rule at the floating-point boundary", () => {
    const total = 11062.720533084492, step = 2.2143155590641497;
    // Python's total // step is exact (4995); the placement loop compares the rounded k * step.
    expect(countDistanceMarkers(total, step)).toBe(4996);
    expect(countDistanceMarkers(0, step)).toBe(0);
    expect(countDistanceMarkers(10, 2.5)).toBe(4);
    expect(countDistanceMarkers(9.999, 2.5)).toBe(3);
  });

  it("labels markers like the API", () => {
    expect(markerDecimals(1)).toBe(0);
    expect(markerDecimals(0.25)).toBe(2);
    expect(markerDecimals(0.123456789)).toBe(6);
    expect(markerLabel(3, 0, "ABC")).toEqual({ name: "ABC_KM003", desc: "3 km Marker" });
    expect(markerLabel(120, 0, "ABC").name).toBe("ABC_KM120");
    expect(markerLabel(0.5, 1, "ABC")).toEqual({ name: "ABC_KM000.5", desc: "0.5 km Marker" });
    expect(markerLabel(0.30000000000000004, 1, "ABC").name).toBe("ABC_KM000.3");
    // An exact half in the last decimal rounds up on both sides.
    expect(markerLabel(0.0078125, 6, "ABC")).toEqual({ name: "ABC_KM000.007813", desc: "0.007813 km Marker" });
    expect(markerLabel(0.0234375, 6, "ABC").name).toBe("ABC_KM000.023438");
  });

  it("agrees with GeographicLib reference values", () => {
    const a = { lat: 12, lon: -86, ele: null }, b = { lat: 12.001, lon: -86, ele: null };
    expect(horizontalDistance(a, b, "geodesic")).toBe(110.62229407237123); // Python geographiclib, same digits
    expect(distance3d({ ...a, ele: 0 }, { ...b, ele: 10 }, "geodesic")).toBeCloseTo(Math.hypot(110.62229407237123, 10), 12);
  });

  for (const method of ["geodesic", "haversine"] as const) {
    it(`interpolates on the ${method} path: across 180 degrees, over the pole`, () => {
      const across = interpolate({ lat: 10, lon: 179.9999, ele: 1 }, { lat: 10, lon: -179.9999, ele: 3 }, 0.5, method);
      expect(Math.abs(across.lon)).toBeCloseTo(180, 9);
      expect(across.ele).toBe(2);
      expect(interpolate({ lat: 89.9, lon: 0, ele: null }, { lat: 89.9, lon: 180, ele: null }, 0.5, method).lat).toBeCloseTo(90, 9);
      // on the path: d(a,m) = f * d(a,b) and d(m,b) = (1 - f) * d(a,b)
      const a = { lat: 60, lon: 10, ele: null }, b = { lat: 60.3, lon: 10.6, ele: null };
      const m = interpolate(a, b, 0.3, method), total = horizontalDistance(a, b, method);
      expect(horizontalDistance(a, m, method)).toBeCloseTo(0.3 * total, 6);
      expect(horizontalDistance(m, b, method)).toBeCloseTo(0.7 * total, 6);
    });
  }
});

/** Microseconds of a UTC date, as the browser reads them. */
const utc = (...parts: Parameters<typeof Date.UTC>) => BigInt(Date.UTC(...parts)) * 1000n;

describe("GPX reading outliers", () => {
  it("reads signs, exponents, padding, GPX 1.0 and CDATA", () => {
    const f = fixture("high_precision");
    const pts = parseGpx(f.source).tracks[0][0];
    expect(pts.map(p => p.lat)).toEqual([12.123456789012345, 12.1244567890123456789, 12.1254567890123]);
    expect(pts[1].lon).toBe(-86.0000002);
    expect(pts[1].ele).toBe(124.5);
    expect(Object.is(pts[2].ele, -0)).toBe(true);
    expect(parseGpx(fixture("gpx10").source).version).toBe("1.0");
    expect(parseGpx(fixture("source_waypoints").source).waypoints[1].name).toBe("Camp <A&B>");
  });

  it("reads times with Z, offsets, fractions and no offset (UTC)", () => {
    const times = parseGpx(fixture("times").source).tracks[0][0].map(p => p.time);
    expect(times).toEqual([
      utc(2026, 0, 1, 10, 0, 0, 250), utc(2026, 0, 1, 10, 0, 5), null,
      utc(2026, 0, 1, 10, 0, 3), utc(2026, 0, 1, 10, 0, 10),
    ]);
  });

  it("reads times to the microsecond, in every year the API accepts", () => {
    const base = utc(2026, 0, 1, 10, 0, 0);
    expect(parseTime("2026-01-01T10:00:00.0005Z")).toBe(base + 500n);
    expect(parseTime("2026-01-01T12:00:00.000199+02:00")).toBe(base + 199n);
    expect(parseTime(" 2026-01-01T10:00:00.5 ")).toBe(base + 500_000n);
    expect(parseTime("2026-01-01T10:00:00.9999999Z")).toBe(base + 999_999n); // cut, not rounded
    for (const text of ["0001-01-01T00:00:00.000001Z", "1969-12-31T23:59:59.999999Z", "9999-12-31T23:59:59.999999Z"]) {
      expect(exactTime(parseTime(text))).toBe(text);
    }
    expect(parseTime("1969-12-31T23:59:59.999999Z")).toBe(-1n);
    expect(timeMs(-1n)).toBe(-1); // 23:59:59.999, not 00:00:00
    for (const bad of ["noon", "2026-13-01T10:00:00.5Z", "2026-01-01T10:00:00.Z"]) expect(() => parseTime(bad)).toThrow(GpxReadError);
  });

  it("counts steps backwards of less than a millisecond, as the API does", () => {
    const f = fixture("microsecond_times");
    expect(sourceFacts(parseGpx(f.source)).times?.backwardSteps).toBe(2);
    expect(f.analysis.time?.backward_steps).toBe(2);
  });

  it("reads an empty element as no value", () => {
    const { tracks, waypoints } = parseGpx(fixture("empty_elements").source);
    const pts = tracks[0][0];
    expect(pts.map(p => p.time)).toEqual([null, null, null, utc(2026, 0, 1, 8, 0, 3), null, null]);
    expect(pts.map(p => p.ele)).toEqual([100, 101, null, 103, 104, 105]);
    expect(waypoints.map(w => [w.ele, w.name, w.desc])).toEqual([[null, null, "No name"], [null, "No description", null]]);
  });

  it("does not take a private element for the GPX one of the same name", () => {
    const { tracks, waypoints } = parseGpx(fixture("gpx10_private").source);
    expect(tracks[0][0].map(p => [p.ele, p.time])).toEqual([100, 101, 102, 103, 104, 105].map(ele => [ele, null]));
    expect(waypoints.map(w => w.name)).toEqual(["Spring"]);
  });

  it("rejects unreadable values and non-GPX documents", () => {
    const doc = (lat: string) => `<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg><trkpt lat="${lat}" lon="1"/></trkseg></trk></gpx>`;
    for (const bad of ["", "abc", "1_0", "NaN", "Infinity"]) expect(() => parseGpx(doc(bad))).toThrow(GpxReadError);
    expect(() => parseGpx("<kml/>")).toThrow(GpxReadError);
    expect(() => parseGpx("<gpx><unclosed></gpx>")).toThrow(GpxReadError);
  });

  it("handles 50,000 points", () => {
    const pts = Array.from({ length: 50_000 }, (_, i) => `<trkpt lat="${(12 + i * 1e-5).toFixed(6)}" lon="-86"><ele>${i % 300}</ele></trkpt>`).join("");
    const facts = sourceFacts(parseGpx(`<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>${pts}</trkseg></trk></gpx>`));
    expect(facts.points).toBe(50_000);
    expect(facts.geodesic.totalM).toBeGreaterThan(55_000);
  }, 60_000);
});

describe("SHA-256", () => {
  // Reference: Web Crypto (Node's implementation in tests), independent of the fallback.
  const reference = async (bytes: Uint8Array<ArrayBuffer>) =>
    Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), x => x.toString(16).padStart(2, "0")).join("");
  const random = (length: number) => {
    const bytes = new Uint8Array(length);
    for (let i = 0; i < length; i += 65536) crypto.getRandomValues(bytes.subarray(i, Math.min(i + 65536, length)));
    return bytes;
  };
  it("matches the standard vectors", () => {
    expect(sha256Fallback(new Uint8Array())).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    expect(sha256Fallback(new TextEncoder().encode("abc"))).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
  });
  it("matches Web Crypto on block-boundary and random inputs", async () => {
    for (const length of [55, 56, 63, 64, 65, 119, 120, 1000, 100_003]) {
      const bytes = random(length);
      expect(sha256Fallback(bytes)).toBe(await reference(bytes));
    }
  });
  it("hashes a Blob the same way with or without Web Crypto", async () => {
    const bytes = new TextEncoder().encode(fixture("gaps").output);
    expect(await sha256Hex(new Blob([bytes]))).toBe(await reference(bytes));
    expect(sha256Fallback(bytes)).toBe(await reference(bytes));
  });
});

// GPX 1.1 longitudes run from -180 (inclusive) to +180 (exclusive): the API writes a
// source +180 as -180, the same meridian. The review must accept that and nothing else.
describe("longitude +180 written as -180", () => {
  const near = fixture("near_pole");
  const asMinus180 = (text: string) => text.replace(/lon="-?180(\.0*)?"/g, 'lon="-180.0"');

  it("the near-pole export with -180 passes every review check", () => {
    const output = asMinus180(near.output);
    expect(output).toContain('lon="-180.0"');
    expect(output).not.toMatch(/lon="180(\.0*)?"/);
    expect(failed(review(near, output).checks)).toEqual([]);
  });

  it("a different longitude at that point still fails R3", () => {
    const output = asMinus180(near.output).replace(/(<trkpt[^>]*)lon="-180\.0"/, '$1lon="-179.9"');
    expect(failed(review(near, output).checks)).toContain("R3");
  });
});
