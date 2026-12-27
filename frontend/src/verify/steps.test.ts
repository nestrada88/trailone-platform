/// <reference types="vite/client" />
// The Review stage must not freeze the page on very large tracks: each document is parsed
// once, the checks can pause all the way through, and pausing does not change a result.
import { describe, expect, it, vi } from "vitest";
import type { AnalyzeResponse } from "../api/client";
import { ReviewInput, estimate, reviewChecks, reviewSteps } from "./checks";
import { interpolate } from "./geo";
import { parseGpx, segmentsOf } from "./gpx";
import { expectedMarkers, measureTrack, sourceFacts } from "./measure";
import { BATCH, Steps, runInSlices, runNow } from "./steps";

type Fixture = {
  case: string; prefix: string; step_km: string; method: "auto" | "geodesic" | "haversine";
  source: string; analysis: AnalyzeResponse; output: string;
  headers: { waypoints_generated: string; total_distance_m: string; distance_method: "geodesic" | "haversine" };
};
const FIXTURES: Fixture[] = Object.values(
  import.meta.glob<string>("./__fixtures__/*.json", { eager: true, query: "?raw", import: "default" })
).map(text => JSON.parse(text) as Fixture);
const fixture = (name: string) => FIXTURES.find(f => f.case === name) as Fixture;

function input(f: Fixture): ReviewInput {
  const source = parseGpx(f.source);
  return {
    source, report: f.analysis, prefix: f.prefix, stepKm: Number(f.step_km), method: f.method,
    headerCount: Number(f.headers.waypoints_generated), serverTotalM: Number(f.headers.total_distance_m),
    serverMethod: f.headers.distance_method, geocoding: null,
    estimateTotal: estimate(f.analysis, sourceFacts(source), Number(f.step_km), f.method, false).total,
    sourceText: f.source, outputText: f.output,
  };
}

/** Runs the steps with the clock moved on at each one, so that every step ends a slice. */
async function pausingAlways<T>(steps: Steps<T>): Promise<{ value: T; pauses: number }> {
  let now = 0, pauses = 0;
  vi.spyOn(performance, "now").mockImplementation(() => (now += 1000));
  const value = await runInSlices(steps, async () => { pauses++; });
  return { value, pauses };
}

describe("running in slices", () => {
  it("pauses after a long step, not after short ones, and returns the result", async () => {
    let now = 0;
    vi.spyOn(performance, "now").mockImplementation(() => now);
    const pause = vi.fn(async () => {});
    function* steps(): Steps<string> {
      now += 1; yield;
      now += 1; yield;
      expect(pause).not.toHaveBeenCalled();
      now += 1000; yield;
      expect(pause).toHaveBeenCalledTimes(1);
      now += 1; yield;
      return "done";
    }
    expect(await runInSlices(steps(), pause)).toBe("done");
    expect(pause).toHaveBeenCalledTimes(1);
  });

  it("lets other work run between slices", async () => {
    const order: string[] = [];
    function* steps(): Steps<void> {
      order.push("first");
      setTimeout(() => order.push("page"), 0);
      for (const end = performance.now() + 200; performance.now() < end;) yield;
      order.push("last");
    }
    await runInSlices(steps());
    expect(order).toEqual(["first", "page", "last"]);
  });

  it("passes on an error from a step", async () => {
    function* steps(): Steps<void> { yield; throw new Error("broken step"); }
    await expect(runInSlices(steps())).rejects.toThrow("broken step");
    expect(() => runNow(steps())).toThrow("broken step");
  });
});

describe("review checks in slices", () => {
  for (const f of FIXTURES) {
    it(`${f.case}: the same result with a pause at every step`, async () => {
      const { value, pauses } = await pausingAlways(reviewSteps(input(f)));
      expect(value).toEqual(reviewChecks(input(f)));
      expect(pauses).toBeGreaterThan(0);
    });
  }

  it("parses each document once", () => {
    for (const name of ["two_points", "gpx10_fields"]) {
      const f = fixture(name), given = input(f);
      const parse = vi.spyOn(DOMParser.prototype, "parseFromString");
      reviewChecks(given);
      expect(parse.mock.calls.map(([text]) => text).sort()).toEqual([f.source, f.output].sort());
      parse.mockRestore();
    }
  });

  for (const version of ["1.1", "1.0"]) {
    it(`GPX ${version}: can pause throughout a long track`, async () => {
      const points = 20 * BATCH;
      const document = (v: string, extra: (i: number) => string) => {
        const ns = `http://www.topografix.com/GPX/${v.replace(".", "/")}`;
        const body = Array.from({ length: points }, (_, i) => `<trkpt lat="${12 + i / 1e5}" lon="-86"><ele>${i % 7}</ele>${extra(i)}</trkpt>`).join("");
        return `<gpx version="${v}" xmlns="${ns}"><trk><trkseg>${body}</trkseg></trk></gpx>`;
      };
      const tpx = "http://www.garmin.com/xmlschemas/TrackPointExtension/v2";
      const sourceText = document(version, i => (version === "1.0" ? `<speed>${i}</speed>` : ""));
      const outputText = document("1.1", i => (version === "1.0" ? `<extensions><t:TrackPointExtension xmlns:t="${tpx}"><t:speed>${i}</t:speed></t:TrackPointExtension></extensions>` : ""));
      const given = { ...input(fixture("two_points")), source: parseGpx(sourceText), sourceText, outputText };
      const { value, pauses } = await pausingAlways(reviewSteps(given));
      const status = (id: string) => value.checks.find(c => c.id === id)?.status;
      expect(status("R3")).toBe("pass");
      expect(status("R17")).toBe(version === "1.0" ? "pass" : "na");
      // reading the output and comparing the details of both files; for GPX 1.0 also R17
      expect(pauses).toBeGreaterThanOrEqual((version === "1.0" ? 6 : 3) * 20);
    });
  }
});

describe("expected markers in one walk", () => {
  for (const f of FIXTURES) {
    it(`${f.case}: each marker is where a walk from the start finds it`, () => {
      const source = parseGpx(f.source), segments = segmentsOf(source);
      const measure = measureTrack(segments, f.headers.distance_method);
      const markers = expectedMarkers({ source, prefix: f.prefix, stepKm: Number(f.step_km), method: f.method });
      for (const m of markers.filter(m => m.kind === "KM" || m.kind === "MP")) {
        let cumulative = 0, found = null;
        for (let s = 0; s < segments.length && !found; s++) {
          for (let i = 1; i < segments[s].length && !found; i++) {
            const d = measure.pairs[s][i - 1];
            if (d > 0 && cumulative + d >= m.atM) {
              found = interpolate(segments[s][i - 1], segments[s][i], Math.max(0, m.atM - cumulative) / d, measure.method);
            }
            cumulative += d;
          }
        }
        const last = segments[segments.length - 1][segments[segments.length - 1].length - 1];
        const { lat, lon, ele } = found ?? last;
        expect({ lat: m.lat, lon: m.lon, ele: m.ele }).toEqual({ lat, lon, ele });
      }
    });
  }
});
