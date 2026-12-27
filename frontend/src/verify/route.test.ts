/// <reference types="vite/client" />
// Route-view battery (W4 elevation profile, W5-A track plot), written before the code.
// Every drawn value must come from the verified data, unchanged: positions along the track
// from the same walk the review checks use, extremes kept by the decimation, markers placed
// exactly, and the geometry finite and continuous for every outlier track.
import { describe, expect, it } from "vitest";
import type { AnalyzeResponse } from "../api/client";
import { GeoPoint, horizontalDistance, resolveMethod } from "./geo";
import { parseGpx, segmentsOf } from "./gpx";
import { expectedMarkers, measureTrack } from "./measure";
import { decimate, fitProjection, labelBox, niceBelow, niceTicks, placeLabels, pointDistances, profileRuns, simplifyPixels, svgPath } from "./route";

type Fixture = { case: string; prefix: string; step_km: string; method: "auto" | "geodesic" | "haversine"; source: string; analysis: AnalyzeResponse; headers: { total_distance_m: string } };
const FIXTURES: Fixture[] = Object.values(
  import.meta.glob<string>("./__fixtures__/*.json", { eager: true, query: "?raw", import: "default" })
).map(text => JSON.parse(text) as Fixture);
const fixture = (name: string) => FIXTURES.find(f => f.case === name) as Fixture;

function setup(f: Fixture) {
  const source = parseGpx(f.source);
  const segments = segmentsOf(source);
  const method = resolveMethod(f.method, segments.flat().length);
  const measure = measureTrack(segments, method);
  const markers = expectedMarkers({ source, prefix: f.prefix, stepKm: Number(f.step_km), method: f.method });
  return { source, segments, method, measure, markers };
}

/** Deterministic pseudo-random numbers (mulberry32). */
function rng(seed: number) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---------------------------------------------------------------- distance along the track

describe("distance along the track", () => {
  for (const f of FIXTURES) {
    it(`${f.case}: starts at 0, never decreases, ends at the measured total`, () => {
      const { segments, measure } = setup(f);
      const along = pointDistances(segments, measure);
      expect(along.map(s => s.length)).toEqual(segments.map(s => s.length));
      const flat = along.flat();
      expect(flat[0]).toBe(0);
      for (let i = 1; i < flat.length; i++) expect(flat[i]).toBeGreaterThanOrEqual(flat[i - 1]);
      expect(flat[flat.length - 1]).toBeCloseTo(measure.totalM, 9);
    });
  }

  it("a gap adds no distance: the next segment starts where the previous ended", () => {
    const { segments, measure } = setup(fixture("gaps"));
    const along = pointDistances(segments, measure);
    for (let s = 1; s < along.length; s++) expect(along[s][0]).toBe(along[s - 1][along[s - 1].length - 1]);
  });
});

// ---------------------------------------------------------------- profile runs (W4)

describe("elevation profile runs", () => {
  it("one run per segment when every point has elevation", () => {
    const { segments, measure } = setup(fixture("gaps"));
    expect(profileRuns(segments, measure).length).toBe(3);
  });

  it("a point without elevation breaks the line; nothing is invented", () => {
    const { segments, measure } = setup(fixture("partial_elevation"));
    const runs = profileRuns(segments, measure);
    const points = segments.flat();
    // points 0, 3, 6, … have no elevation: runs are the pairs between them
    expect(runs.length).toBe(10);
    expect(runs.every(r => r.length === 2)).toBe(true);
    expect(runs.flat().length).toBe(points.filter(p => p.ele !== null).length);
  });

  it("a track without elevation has no runs", () => {
    const { segments, measure } = setup(fixture("no_elevation"));
    expect(profileRuns(segments, measure)).toEqual([]);
  });

  it("a lone point with elevation between gaps is kept as a one-point run", () => {
    const gpx = `<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>
      <trkpt lat="12" lon="-86"/><trkpt lat="12.001" lon="-86"><ele>5</ele></trkpt><trkpt lat="12.002" lon="-86"/>
      </trkseg></trk></gpx>`;
    const segments = segmentsOf(parseGpx(gpx));
    const runs = profileRuns(segments, measureTrack(segments, "geodesic"));
    expect(runs.length).toBe(1);
    expect(runs[0].length).toBe(1);
    expect(runs[0][0].y).toBe(5);
  });

  for (const f of FIXTURES) {
    it(`${f.case}: every profile point is a file point, at its distance along the track`, () => {
      const { segments, measure } = setup(f);
      const along = pointDistances(segments, measure).flat();
      const points = segments.flat();
      const expected = points.map((p, i) => (p.ele === null ? null : { x: along[i], y: p.ele })).filter(p => p !== null);
      expect(profileRuns(segments, measure).flat()).toEqual(expected);
    });

    it(`${f.case}: markers sit at their verified distance along the track`, () => {
      const { markers, measure } = setup(f);
      const step = Number(f.step_km) * 1000;
      let k = 0;
      for (const m of markers) {
        expect(m.atM).toBeGreaterThanOrEqual(0);
        expect(m.atM).toBeLessThanOrEqual(measure.totalM + 1e-6);
        if (m.kind === "KM") expect(m.atM).toBe(++k * step);
      }
    });
  }
});

// ---------------------------------------------------------------- decimation (W4)

function envelope(run: { x: number; y: number }[], x0: number, x1: number, columns: number) {
  const width = (x1 - x0) / columns;
  const cells = new Map<number, { min: number; max: number }>();
  for (const p of run) {
    const c = Math.min(columns - 1, Math.max(0, Math.floor((p.x - x0) / (width || 1))));
    const cell = cells.get(c) ?? { min: Infinity, max: -Infinity };
    cell.min = Math.min(cell.min, p.y); cell.max = Math.max(cell.max, p.y);
    cells.set(c, cell);
  }
  return cells;
}

describe("profile decimation", () => {
  const spiky = (n: number) => {
    const r = rng(42);
    const run = Array.from({ length: n }, (_, i) => ({ x: i * 1.7, y: 500 + 100 * Math.sin(i / 900) + r() * 3 }));
    run[123_457 % n].y = 4000; // one-point spike
    run[77_777 % n].y = -50; // one-point dip
    return run;
  };

  for (const columns of [1, 2, 37, 300, 640, 1200]) {
    it(`keeps every column's exact min and max, the ends and the order (${columns} columns, 200,000 points)`, () => {
      const run = spiky(200_000);
      const x0 = run[0].x, x1 = run[run.length - 1].x;
      const out = decimate(run, x0, x1, columns);
      expect(out.length).toBeLessThanOrEqual(4 * columns + 2);
      expect(out[0]).toEqual(run[0]);
      expect(out[out.length - 1]).toEqual(run[run.length - 1]);
      for (let i = 1; i < out.length; i++) expect(out[i].x).toBeGreaterThanOrEqual(out[i - 1].x);
      expect(Math.max(...out.map(p => p.y))).toBe(4000);
      expect(Math.min(...out.map(p => p.y))).toBe(-50);
      const original = envelope(run, x0, x1, columns), kept = envelope(out, x0, x1, columns);
      expect([...kept.entries()].sort()).toEqual([...original.entries()].sort());
      const real = new Set(run);
      for (const p of out) expect(real.has(p)).toBe(true); // only real points, none invented
    });
  }

  it("keeps the envelope on 200 random runs (property test)", () => {
    const r = rng(7);
    for (let t = 0; t < 200; t++) {
      const n = 1 + Math.floor(r() * 3000);
      let x = r() * 1000;
      const run = Array.from({ length: n }, () => ({ x: (x += r() < 0.05 ? 0 : r() * 50), y: (r() - 0.5) * 9000 }));
      const columns = 1 + Math.floor(r() * 400);
      const x0 = run[0].x - r() * 100, x1 = run[n - 1].x + r() * 100;
      const out = decimate(run, x0, x1, columns);
      expect(envelope(out, x0, x1, columns)).toEqual(envelope(run, x0, x1, columns));
      expect(out[0]).toBe(run[0]);
      expect(out[out.length - 1]).toBe(run[n - 1]);
    }
  });

  it("returns short runs unchanged, and handles a zero-length domain", () => {
    const run = [{ x: 0, y: 1 }, { x: 0, y: 2 }, { x: 0, y: 3 }];
    expect(decimate(run, 0, 0, 10)).toEqual(run);
    expect(decimate([{ x: 5, y: 9 }], 0, 10, 100)).toEqual([{ x: 5, y: 9 }]);
    expect(decimate([], 0, 10, 100)).toEqual([]);
  });
});

// ---------------------------------------------------------------- axis ticks

describe("axis ticks", () => {
  const cases: [number, number][] = [[0, 22391], [0, 43.856], [0, 5], [-412.5, 8848.86], [100, 100], [0, 0], [-0.001, 0.002], [1e-9, 2e-9]];
  for (const [min, max] of cases) {
    it(`[${min}, ${max}]: sorted, inside or at the ends, round steps, at most 11`, () => {
      const ticks = niceTicks(min, max, 6);
      expect(ticks.length).toBeGreaterThanOrEqual(1);
      expect(ticks.length).toBeLessThanOrEqual(11);
      for (let i = 1; i < ticks.length; i++) expect(ticks[i]).toBeGreaterThan(ticks[i - 1]);
      for (const t of ticks) expect(Number.isFinite(t)).toBe(true);
      if (max > min) {
        for (const t of ticks) { expect(t).toBeGreaterThanOrEqual(min - 1e-12); expect(t).toBeLessThanOrEqual(max + 1e-12); }
        const step = ticks.length > 1 ? ticks[1] - ticks[0] : 0;
        if (step > 0) {
          const mantissa = step / 10 ** Math.floor(Math.log10(step));
          expect([1, 2, 5, 10].some(v => Math.abs(mantissa - v) < 1e-9)).toBe(true);
        }
      }
    });
  }
});

// ---------------------------------------------------------------- track plot (W5-A)

const W = 800, H = 500, PAD = 24;

describe("track plot projection", () => {
  for (const f of FIXTURES) {
    it(`${f.case}: every point and marker lands inside the frame, finite`, () => {
      const { segments, markers } = setup(f);
      const projection = fitProjection(segments.flat(), W, H, PAD);
      for (const p of [...segments.flat(), ...markers]) {
        const q = projection.project(p);
        expect(Number.isFinite(q.x) && Number.isFinite(q.y)).toBe(true);
        expect(q.x).toBeGreaterThanOrEqual(PAD - 1e-6); expect(q.x).toBeLessThanOrEqual(W - PAD + 1e-6);
        expect(q.y).toBeGreaterThanOrEqual(PAD - 1e-6); expect(q.y).toBeLessThanOrEqual(H - PAD + 1e-6);
      }
    });

    it(`${f.case}: markers lie on the drawn line between their two track points (≤ 0.5 px)`, () => {
      const { segments, markers } = setup(f);
      const projection = fitProjection(segments.flat(), W, H, PAD);
      for (const m of markers.filter(m => m.between)) {
        const [a, b] = (m.between as [GeoPoint, GeoPoint]).map(p => projection.project(p));
        const q = projection.project(m);
        const cross = Math.abs((b.x - a.x) * (q.y - a.y) - (b.y - a.y) * (q.x - a.x));
        const length = Math.hypot(b.x - a.x, b.y - a.y);
        expect(length === 0 ? Math.hypot(q.x - a.x, q.y - a.y) : cross / length).toBeLessThanOrEqual(0.5);
      }
    });
  }

  it("gives the fitted points exactly where project() puts them", () => {
    for (const f of FIXTURES) {
      const points = setup(f).segments.flat();
      const projection = fitProjection(points, W, H, PAD);
      expect(projection.points).toEqual(points.map(p => projection.project(p)));
    }
  });

  it("crossing 180°: the drawn line is continuous (no jump across the frame)", () => {
    const { segments } = setup(fixture("antimeridian"));
    const projection = fitProjection(segments.flat(), W, H, PAD);
    const pts = segments.flat().map(p => projection.project(p));
    for (let i = 1; i < pts.length; i++) expect(Math.abs(pts[i].x - pts[i - 1].x)).toBeLessThan(W / 2);
    // west to east in order: 179.9999 -> -179.9999 -> -179.9997 moves the same way
    expect(Math.sign(pts[1].x - pts[0].x)).toBe(Math.sign(pts[2].x - pts[1].x));
  });

  it("near the pole: shape kept (point-to-point distances proportional, within 0.1 %)", () => {
    const { segments } = setup(fixture("near_pole"));
    const pts = segments.flat();
    const projection = fitProjection(pts, W, H, PAD);
    const ratios = [];
    for (let i = 1; i < pts.length; i++) {
      const a = projection.project(pts[i - 1]), b = projection.project(pts[i]);
      ratios.push(Math.hypot(b.x - a.x, b.y - a.y) / horizontalDistance(pts[i - 1], pts[i], "geodesic"));
    }
    for (const r of ratios) expect(r / ratios[0]).toBeCloseTo(1, 3);
  });

  for (const name of ["gaps", "random_3", "random_11", "exact_multiple"]) {
    it(`${name}: distances are to scale within 0.1 % (one scale for both axes)`, () => {
      const { segments } = setup(fixture(name));
      const pts = segments.flat();
      const projection = fitProjection(pts, W, H, PAD);
      const r = rng(name.length);
      const ratios: number[] = [];
      for (let t = 0; t < 200; t++) {
        const a = pts[Math.floor(r() * pts.length)], b = pts[Math.floor(r() * pts.length)];
        const d = horizontalDistance(a, b, "geodesic");
        if (d < 1) continue;
        const pa = projection.project(a), pb = projection.project(b);
        ratios.push(Math.hypot(pb.x - pa.x, pb.y - pa.y) / d);
      }
      const mean = ratios.reduce((s, v) => s + v, 0) / ratios.length;
      for (const v of ratios) expect(Math.abs(v / mean - 1)).toBeLessThan(1e-3);
    });
  }

  it("north is up and east is right", () => {
    const pts: GeoPoint[] = [{ lat: 12, lon: -86, ele: null }, { lat: 12.01, lon: -86, ele: null }, { lat: 12, lon: -85.99, ele: null }];
    const projection = fitProjection(pts, W, H, PAD);
    const [o, n, e] = pts.map(p => projection.project(p));
    expect(n.y).toBeLessThan(o.y);
    expect(e.x).toBeGreaterThan(o.x);
  });

  it("a zero-length track is drawn at the centre, without NaN", () => {
    const { segments } = setup(fixture("zero_length"));
    const q = fitProjection(segments.flat(), W, H, PAD).project(segments[0][0]);
    expect(q).toEqual({ x: W / 2, y: H / 2 });
  });
});

describe("label placement", () => {
  const overlap = (a: ReturnType<typeof labelBox>, b: ReturnType<typeof labelBox>) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

  it("never overlaps, stays inside the frame, keeps the most important first (1,000 random layouts)", () => {
    const r = rng(99);
    for (let t = 0; t < 1000; t++) {
      const n = 1 + Math.floor(r() * 80);
      const candidates = Array.from({ length: n }, (_, i) => ({ key: `k${i}`, text: `KM${String(i).padStart(2, "0")}`, x: r() * 800, y: r() * 260, priority: Math.floor(r() * 3) }));
      const placed = placeLabels(candidates, 800, 260);
      const boxes = placed.map(labelBox);
      for (let i = 0; i < boxes.length; i++) {
        expect(boxes[i].x0).toBeGreaterThanOrEqual(0); expect(boxes[i].x1).toBeLessThanOrEqual(800);
        expect(boxes[i].y0).toBeGreaterThanOrEqual(0); expect(boxes[i].y1).toBeLessThanOrEqual(260);
        for (let j = i + 1; j < boxes.length; j++) expect(overlap(boxes[i], boxes[j])).toBe(false);
      }
      // the first candidate of the lowest priority is always placed when it fits the frame alone
      const best = [...candidates].sort((a, b) => a.priority - b.priority)[0];
      if (placeLabels([best], 800, 260).length) expect(placed.map(p => p.key)).toContain(best.key);
    }
 }, 60_000);

  it("flips to the left near the right edge instead of being cut off", () => {
    const [l] = placeLabels([{ key: "te", text: "TE", x: 798, y: 100, priority: 0 }], 800, 260);
    expect(l.anchor).toBe("end");
    expect(labelBox(l).x1).toBeLessThanOrEqual(800);
  });

  it("two markers at the same spot get one label", () => {
    const placed = placeLabels([{ key: "a", text: "KM003", x: 400, y: 100, priority: 1 }, { key: "b", text: "MP", x: 401, y: 100, priority: 0 }], 800, 260);
    expect(placed.map(p => p.key)).toEqual(["b"]);
  });
});

describe("scale bar length", () => {
  it("is the largest 1, 2 or 5 × 10^n not above the room", () => {
    expect([0.7, 1, 1.9, 2, 4.99, 5, 9.99, 10, 160, 3_500, 160_934].map(niceBelow)).toEqual([0.5, 1, 1, 2, 2, 5, 5, 10, 100, 2_000, 100_000]);
    expect([0, -1, NaN, Infinity].map(niceBelow)).toEqual([0, 0, 0, 0]);
  });
});

describe("pixel simplification and paths", () => {
  it("drops only consecutive points on the same pixel; keeps the ends", () => {
    const pts = [{ x: 0, y: 0 }, { x: 0.2, y: 0.1 }, { x: 0.3, y: 0.4 }, { x: 5, y: 5 }, { x: 5.1, y: 5.2 }, { x: 9, y: 9 }];
    expect(simplifyPixels(pts)).toEqual([{ x: 0, y: 0 }, { x: 5, y: 5 }, { x: 9, y: 9 }]);
    expect(simplifyPixels([{ x: 1, y: 1 }, { x: 1.1, y: 1.1 }])).toEqual([{ x: 1, y: 1 }, { x: 1.1, y: 1.1 }]);
    expect(simplifyPixels([])).toEqual([]);
  });

  it("200,000 points reduce to at most one per pixel along the path", () => {
    const pts = Array.from({ length: 200_000 }, (_, i) => ({ x: 24 + (i / 200_000) * 752, y: 250 + 100 * Math.sin(i / 5000) }));
    const out = simplifyPixels(pts);
    expect(out.length).toBeLessThan(5_000);
    expect(out[0]).toEqual(pts[0]);
    expect(out[out.length - 1]).toEqual(pts[pts.length - 1]);
  });

  it("writes SVG path data with two decimals", () => {
    expect(svgPath([{ x: 1, y: 2 }, { x: 3.14159, y: 4.5 }])).toBe("M1.00 2.00L3.14 4.50");
    expect(svgPath([{ x: 1, y: 2 }])).toBe("M1.00 2.00");
    expect(svgPath([])).toBe("");
  });
});

describe("performance", () => {
  it("prepares a 200,000-point profile and plot in under 5 s", () => {
    const gpxPoints = Array.from({ length: 200_000 }, (_, i) => `<trkpt lat="${(12 + i * 1e-5).toFixed(6)}" lon="${(-86 + 1e-5 * Math.sin(i / 7)).toFixed(6)}"><ele>${(100 + 5 * Math.sin(i / 50)).toFixed(3)}</ele></trkpt>`).join("");
    const source = parseGpx(`<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>${gpxPoints}</trkseg></trk></gpx>`);
    const started = performance.now();
    const segments = segmentsOf(source);
    const measure = measureTrack(segments, "haversine");
    const runs = profileRuns(segments, measure).map(run => decimate(run, 0, measure.totalM, 800));
    const projection = fitProjection(segments.flat(), W, H, PAD);
    const path = simplifyPixels(segments.flat().map(p => projection.project(p)));
    const elapsed = performance.now() - started;
    expect(runs.flat().length).toBeLessThanOrEqual(4 * 800 + 2);
    expect(path.length).toBeGreaterThan(10);
    expect(elapsed).toBeLessThan(5_000);
  }, 120_000);
});
