/// <reference types="vite/client" />
// Route views rendered from real API data: what is drawn matches the verified data, the
// markup carries no inline style (CSP) and no NaN/Infinity, and selection is linked.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AnalyzeResponse } from "../api/client";
import { resolveMethod } from "../verify/geo";
import { parseGpx, segmentsOf } from "../verify/gpx";
import { ExpectedMarker, expectedMarkers, measureTrack } from "../verify/measure";
import css from "../styles.css?raw";
import RouteViews from "./RouteViews";

type Fixture = { case: string; prefix: string; step_km: string; method: "auto" | "geodesic" | "haversine"; source: string; output: string; analysis: AnalyzeResponse; headers: { total_distance_m: string } };
const FIXTURES: Fixture[] = Object.values(
  import.meta.glob<string>("../verify/__fixtures__/*.json", { eager: true, query: "?raw", import: "default" })
).map(text => JSON.parse(text) as Fixture);
const fixture = (name: string) => FIXTURES.find(f => f.case === name) as Fixture;

afterEach(cleanup);

function draw(f: Fixture, selected: string | null = null, onSelect = vi.fn()) {
  const source = parseGpx(f.source);
  const method = resolveMethod(f.method, segmentsOf(source).flat().length);
  const markers: ExpectedMarker[] = expectedMarkers({ source, prefix: f.prefix, stepKm: Number(f.step_km), method: f.method });
  const view = render(<RouteViews source={source} measure={measureTrack(segmentsOf(source), method)} markers={markers} selected={selected} onSelect={onSelect} />);
  return { ...view, source, markers, onSelect };
}

describe("route views on every battery case", () => {
  for (const f of FIXTURES) {
    it(`${f.case}: no inline style, no NaN or Infinity, one plot circle per waypoint`, () => {
      const { container, markers, source } = draw(f);
      expect(container.querySelectorAll("[style]").length).toBe(0);
      expect(container.innerHTML).not.toMatch(/NaN|Infinity/);
      const svgs = container.querySelectorAll("svg");
      const plot = svgs[svgs.length - 1];
      expect(plot.querySelectorAll("circle.route-marker").length).toBe(markers.length);
      const segments = segmentsOf(source);
      expect(plot.querySelectorAll("path.route-line").length).toBe(segments.length);
      expect(plot.querySelectorAll("line.route-gap").length).toBe(segments.length - 1);
      const hasElevation = segments.flat().some(p => p.ele !== null);
      expect(svgs.length).toBe(hasElevation ? 2 : 1);
      if (hasElevation) {
        expect(svgs[0].querySelectorAll("circle.route-marker").length).toBe(markers.filter(m => m.ele !== null).length);
        expect(svgs[0].querySelectorAll("line.route-marker-line").length).toBe(markers.length > 100 ? 0 : markers.length);
      }
    });
  }
});

describe("route views details", () => {
  it("says so when there is no elevation", () => {
    draw(fixture("no_elevation"));
    expect(screen.getByText(/No elevation in the file/)).toBeTruthy();
    expect(screen.getAllByRole("img").length).toBe(1);
  });

  it("names both views for assistive technology", () => {
    draw(fixture("gaps"));
    expect(screen.getByRole("img", { name: /Elevation profile over/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /Track plot, north up, 3 segment/ })).toBeTruthy();
  });

  it("profile lines split at gaps and at missing elevation", () => {
    expect(draw(fixture("gaps")).container.querySelectorAll("svg")[0].querySelectorAll("path.route-line").length).toBe(3);
    cleanup();
    expect(draw(fixture("partial_elevation")).container.querySelectorAll("svg")[0].querySelectorAll("path.route-line").length).toBe(10);
  });

  it("labels never overlap and none is cut off, on every battery case", () => {
    for (const f of FIXTURES) {
      const { container } = draw(f, null);
      for (const svg of Array.from(container.querySelectorAll("svg"))) {
        const [, , w, h] = (svg.getAttribute("viewBox") as string).split(" ").map(Number);
        const boxes = Array.from(svg.querySelectorAll("text.route-marker-label")).map(t => {
          const x = Number(t.getAttribute("x")), y = Number(t.getAttribute("y")), width = (t.textContent ?? "").length * 6.6;
          const x0 = t.getAttribute("text-anchor") === "end" ? x - width : x;
          return { x0, x1: x0 + width, y0: y - 10, y1: y + 3 };
        });
        for (let i = 0; i < boxes.length; i++) {
          expect(boxes[i].x0).toBeGreaterThanOrEqual(0); expect(boxes[i].x1).toBeLessThanOrEqual(w);
          expect(boxes[i].y0).toBeGreaterThanOrEqual(0); expect(boxes[i].y1).toBeLessThanOrEqual(h);
          for (let j = i + 1; j < boxes.length; j++) {
            const a = boxes[i], b = boxes[j];
            expect(a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1).toBe(false);
          }
        }
      }
      cleanup();
    }
  });

  it("above 100 waypoints: small points, no marker lines, only fixed and selected labels", () => {
    const dense = draw(fixture("random_11"), "BAT_KM000.123456");
    expect(dense.markers.length).toBeGreaterThan(100);
    const [profile, plot] = Array.from(dense.container.querySelectorAll("svg"));
    expect(profile.querySelectorAll("line.route-marker-line").length).toBe(1); // the selected one
    const labels = Array.from(plot.querySelectorAll("text.route-marker-label")).map(t => t.textContent);
    expect(labels).toContain("KM000.123456");
    expect(labels.filter(l => l?.startsWith("KM")).length).toBe(1);
    expect(plot.querySelector("circle.route-marker:not(.is-selected)")?.getAttribute("r")).toBe("2.5");
  });

  it("the selected waypoint is always labelled", () => {
    const { container } = draw(fixture("gaps"), "BAT_MP");
    for (const svg of Array.from(container.querySelectorAll("svg"))) {
      expect(Array.from(svg.querySelectorAll("text.route-marker-label")).map(t => t.textContent)).toContain("MP");
    }
  });

  it("hover and focus select a waypoint; the selected one is highlighted in both views", () => {
    const onSelect = vi.fn();
    const { container } = draw(fixture("gaps"), "BAT_KM001", onSelect);
    expect(container.querySelectorAll("circle.is-selected").length).toBe(2);
    expect(container.querySelectorAll("line.route-marker-line.is-selected").length).toBe(1);
    const circle = container.querySelectorAll("svg")[1].querySelectorAll("circle.route-marker")[1];
    fireEvent.mouseEnter(circle);
    expect(onSelect).toHaveBeenLastCalledWith("BAT_KM001");
    fireEvent.mouseLeave(circle);
    expect(onSelect).toHaveBeenLastCalledWith(null);
    fireEvent.focus(circle);
    expect(onSelect).toHaveBeenLastCalledWith("BAT_KM001");
  });

  it("draws a scale bar of a round length", () => {
    const { container } = draw(fixture("gaps"));
    const label = container.querySelectorAll("svg")[1].querySelector("line.route-scale + text")?.textContent;
    expect(label).toMatch(/^(1|2|5)(0*)( km| m)$/);
  });

  it("a zero-length track draws without a scale bar", () => {
    const { container } = draw(fixture("zero_length"));
    expect(container.querySelector("line.route-scale")).toBeNull();
  });

  it("every waypoint kind with its own style has a rule for the class it is drawn with", () => {
    const { container } = draw(fixture("gaps"));
    const drawn = new Set(Array.from(container.querySelectorAll("circle.route-marker"))
      .flatMap(c => Array.from(c.classList)).filter(name => name.startsWith("kind-")));
    const styled = new Set(Array.from(css.matchAll(/\.(kind-[a-z]+)/g), m => m[1]));
    expect([...styled].sort()).toEqual(["kind-he", "kind-le", "kind-te", "kind-th"]);
    for (const name of styled) expect(drawn).toContain(name);
  });
});
