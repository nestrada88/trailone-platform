/// <reference types="vite/client" />
// Look-and-feel battery (L1–L9), written before the changes. Layout properties that need a
// real browser (no broken words, no horizontal overflow at 390 px) are checked end to end
// in headless Chrome; here: markup, formatting and the stylesheet rules that produce them.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AnalyzeResponse } from "../api/client";
import App from "../App";
import css from "../styles.css?raw";
import { fmtCoord, fmtDistance, fmtElevation, fmtOffset, fmtTime } from "../format";
import { Check, importChecks } from "../verify/checks";
import { parseGpx } from "../verify/gpx";
import { sourceFacts } from "../verify/measure";
import CheckList from "./CheckList";
import GuidedGPXWorkflow, { Digest } from "./GuidedGPXWorkflow";
import gaps from "../verify/__fixtures__/gaps.json";
import times from "../verify/__fixtures__/times.json";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** The declarations of every rule whose selector list contains `selector`, inside `scope`. */
function rules(selector: string, scope = css): string[] {
  const found: string[] = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(scope))) if (m[1].split(",").map(s => s.trim()).includes(selector)) found.push(m[2]);
  return found;
}
function media(query: string): string {
  const start = css.indexOf(`@media (${query})`);
  expect(start).toBeGreaterThanOrEqual(0);
  let depth = 0, i = css.indexOf("{", start);
  const open = i;
  for (; i < css.length; i++) { if (css[i] === "{") depth++; else if (css[i] === "}" && --depth === 0) break; }
  return css.slice(open + 1, i);
}

const passing: Check[] = [
  { id: "I1", label: "Track points", status: "pass", expected: "60", actual: "60" },
  { id: "I9", label: "Timestamps", status: "na", expected: "No times in the file", actual: "—" },
];
const failing: Check[] = [...passing, { id: "I5", label: "Start point", status: "fail", expected: "a", actual: "b" }];

// ---------------------------------------------------------------- L1, L2, L5: check lists

describe("L1/L2/L5 check lists", () => {
  it("collapse to a one-line summary when every check passes", () => {
    const { container } = render(<CheckList title="IMPORT CHECKS" checks={passing} />);
    const details = container.querySelector("details.check-list") as HTMLDetailsElement;
    expect(details).toBeTruthy();
    expect(details.open).toBe(false);
    expect(container.querySelector("summary")?.textContent).toMatch(/1 passed · 0 failed · 1 not applicable/);
  });

  it("open by themselves when a check fails, failed rows first", () => {
    const { container } = render(<CheckList title="REVIEW CHECKS" checks={failing} />);
    expect((container.querySelector("details.check-list") as HTMLDetailsElement).open).toBe(true);
    expect(container.querySelector("tbody tr")?.className).toContain("check-fail");
  });

  it("label every cell, so rows can become cards on narrow screens", () => {
    const { container } = render(<CheckList title="X" checks={passing} />);
    const labels = Array.from(container.querySelectorAll("tbody td")).map(td => td.getAttribute("data-label"));
    expect(labels).toEqual(["Check", "Result", "Expected (independent)", "Actual", "Check", "Result", "Expected (independent)", "Actual"]);
  });

  it("are not clipped by a fixed-height scroll box", () => {
    const { container } = render(<CheckList title="X" checks={failing} />);
    expect(container.querySelector(".check-list .table-scroll")).toBeNull();
    const wrap = rules(".check-table-wrap").join(";");
    expect(wrap).toMatch(/overflow-x:\s*auto/);
    expect(wrap).not.toMatch(/max-height/);
  });

  it("keep each date on one line (browsers may wrap after a hyphen)", () => {
    const { container } = render(<CheckList title="X" checks={[{ id: "I9", label: "Timestamps", status: "pass", expected: "4, 2026-01-01 10:00:00 UTC, 2026-01-01 10:03:00 UTC", actual: "same" }]} />);
    const kept = Array.from(container.querySelectorAll("td span.nowrap")).map(s => s.textContent);
    expect(kept).toEqual(["2026-01-01", "2026-01-01"]);
    expect(container.querySelector("td[data-label='Expected (independent)']")?.textContent).toBe("4, 2026-01-01 10:00:00 UTC, 2026-01-01 10:03:00 UTC");
    expect(rules(".nowrap").join(";")).toMatch(/white-space:\s*nowrap/);
  });

  it("never break a word in the middle (stylesheet)", () => {
    // table cells keep whole words: the table widens and its wrapper scrolls instead
    expect(rules(".check-table td").join(";")).toMatch(/overflow-wrap:\s*normal/);
    expect(css).not.toMatch(/overflow-wrap:\s*anywhere/);
    expect(css).not.toMatch(/word-break:\s*break-all/);
  });

  it("turn table rows into labelled cards at 640 px and below (stylesheet)", () => {
    const narrow = media("max-width: 640px");
    expect(rules(".check-table thead", narrow).join(";")).toMatch(/display:\s*none/);
    expect(rules(".check-table tr", narrow).join(";")).toMatch(/display:\s*block/);
    expect(rules(".check-table td::before", narrow).join(";")).toMatch(/content:\s*attr\(data-label\)/);
  });
});

// ---------------------------------------------------------------- L3: disabled buttons

describe("L3 disabled buttons", () => {
  it("are an outline with muted text, not a faded fill", () => {
    const decl = rules(".primary-button:disabled").join(";");
    expect(decl).toMatch(/background:\s*transparent/);
    expect(decl).toMatch(/color:\s*var\(--ui-text-2\)/);
    expect(decl).toMatch(/border-color:\s*var\(--ui-border\)/);
    expect(css).not.toMatch(/\.primary-button:disabled[^{]*\{[^}]*opacity/);
  });
});

// ---------------------------------------------------------------- L4: one number format

describe("L4 number formatting", () => {
  it("formats each quantity one way", () => {
    expect(fmtElevation(57)).toBe("57.0 m");
    expect(fmtElevation(118.149)).toBe("118.1 m");
    expect(fmtElevation(-0.04)).toBe("0.0 m");
    expect(fmtElevation(8848.86)).toBe("8,848.9 m");
    expect(fmtCoord(12, -86)).toBe("12.000000, -86.000000");
    expect(fmtCoord(13.5190004, -86.0000001)).toBe("13.519000, -86.000000");
    expect(fmtDistance(6306.126)).toBe("6.306 km");
    expect(fmtDistance(999.96)).toBe("1,000.0 m");
    expect(fmtDistance(43.856)).toBe("43.9 m");
    expect(fmtDistance(162570.4)).toBe("162.570 km");
    expect(fmtOffset(0.0004)).toBe("0.000 m");
    expect(fmtOffset(0.4567)).toBe("0.457 m");
  });

  it("writes times as date, time and UTC, with milliseconds only when present", () => {
    expect(fmtTime(Date.UTC(2026, 0, 1, 10, 3, 0))).toBe("2026-01-01 10:03:00 UTC");
    expect(fmtTime(Date.UTC(2026, 0, 1, 10, 0, 0, 250))).toBe("2026-01-01 10:00:00.250 UTC");
    expect(fmtTime(Date.parse("2026-01-01T12:00:05+02:00"))).toBe("2026-01-01 10:00:05 UTC");
  });

  it("the time check and the summary use the time format", () => {
    const facts = sourceFacts(parseGpx(times.source));
    const i9 = importChecks(times.analysis as unknown as AnalyzeResponse, facts).find(c => c.id === "I9") as Check;
    expect(i9.status).toBe("pass");
    expect(i9.expected).toBe("4, 2026-01-01 10:00:00.250 UTC, 2026-01-01 10:00:10 UTC, 1 backward");
    expect(i9.actual).toBe(i9.expected);
  });

  it("import checks use the shared formats", () => {
    const facts = sourceFacts(parseGpx(gaps.source));
    const checks = importChecks(gaps.analysis as unknown as AnalyzeResponse, facts);
    const by = (id: string) => checks.find(c => c.id === id) as Check;
    expect(by("I5").expected).toBe("12.000000, -86.000000, 100.0 m");
    expect(by("I6").actual).toBe("13.519000, -86.000000, 69.0 m");
    expect(by("I7").expected).toBe("12.000000, -86.000000 → 13.519000, -86.000000");
    expect(by("I8").expected).toBe("57.0 m / 0.0 m / 519.0 m / 50.0 m");
    expect(by("I11").expected).toMatch(/^6\.\d{3} km \+ gaps 162\.\d{3} km$/);
  });

  it("a failing check shows the exact values, not just the rounded ones", () => {
    const facts = sourceFacts(parseGpx(gaps.source));
    const tampered = JSON.parse(JSON.stringify(gaps.analysis)) as AnalyzeResponse;
    tampered.start_point.latitude += 1e-9; // invisible at 6 decimals
    const i5 = importChecks(tampered, facts).find(c => c.id === "I5") as Check;
    expect(i5.status).toBe("fail");
    expect(i5.actual).toContain("12.000000001");
    expect(i5.expected).toContain("exact: 12, -86, 100");
  });
});

// ---------------------------------------------------------------- L6, L7: page shell

describe("L6/L7 page shell", () => {
  it("has no filler labels or repeated branding", () => {
    const { container } = render(<App />);
    const text = container.textContent ?? "";
    for (const filler of ["TO / GPX / 01", "ROUTE DATA · WAYPOINTS · GPX 1.1", "TRAILONE / NAVIGATION DATA", "TRAILONE / GPX TOOLKIT", "STEP 1 OF 5", "TRAIL PROCESSING"]) {
      expect(text).not.toContain(filler);
    }
    expect(container.querySelector(".panel-bottom")).toBeNull();
    expect(container.querySelector(".document-identifier")).toBeNull();
  });

  it("shows the approved GPX Toolkit app icon, presented as a rounded card", () => {
    render(<App />);
    const logo = screen.getByRole("img", { name: "TrailOne GPX Toolkit app icon" }) as HTMLImageElement;
    expect(logo.getAttribute("src")).toBe("/TRAILONE_GPX_APP_ICON_APPROVED_v1.0.0.png");
    const decl = rules(".brand-logo").join(";");
    expect(decl).toMatch(/border-radius:\s*\d+px/);
    expect(decl).toMatch(/background:\s*var\(--trailone-canvas\)/); // the emblem's required background
    expect(decl).not.toMatch(/border:\s*3px/);
  });
});

// ---------------------------------------------------------------- L8: file drop zone

describe("L8 file drop zone", () => {
  const gpx = (name: string) => new File([gaps.source], name, { type: "application/gpx+xml" });

  it("offers drag and drop around the file input", () => {
    render(<GuidedGPXWorkflow />);
    const zone = document.querySelector(".drop-zone") as HTMLElement;
    expect(zone).toBeTruthy();
    expect(zone.contains(document.getElementById("gpx-file"))).toBe(true);
    expect(zone.textContent).toMatch(/drop a \.gpx file here/i);
  });

  it("highlights while a file is dragged over it", () => {
    render(<GuidedGPXWorkflow />);
    const zone = document.querySelector(".drop-zone") as HTMLElement;
    fireEvent.dragOver(zone, { dataTransfer: { files: [] } });
    expect(zone.className).toContain("is-dragging");
    fireEvent.dragLeave(zone);
    expect(zone.className).not.toContain("is-dragging");
  });

  it("a dropped .gpx file is selected like a chosen one", async () => {
    render(<GuidedGPXWorkflow />);
    const zone = document.querySelector(".drop-zone") as HTMLElement;
    await act(async () => { fireEvent.drop(zone, { dataTransfer: { files: [gpx("dropped.gpx")] } }); });
    expect(screen.getByText("dropped.gpx")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Validate GPX" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("a dropped file of another type is refused with a message", async () => {
    render(<GuidedGPXWorkflow />);
    const zone = document.querySelector(".drop-zone") as HTMLElement;
    await act(async () => { fireEvent.drop(zone, { dataTransfer: { files: [new File(["x"], "notes.txt")] } }); });
    expect(screen.getByRole("alert").textContent).toContain("Choose a file with the .gpx extension.");
  });
});

// ---------------------------------------------------------------- export fingerprint

describe("SHA-256 fingerprint", () => {
  it("wraps between 16-character groups and copies as one unbroken value", async () => {
    const { container } = render(<Digest value={"a".repeat(16) + "b".repeat(16) + "c".repeat(16) + "d".repeat(16)} />);
    const dd = container.querySelector(".digest") as HTMLElement;
    expect(dd.textContent).toBe("a".repeat(16) + "b".repeat(16) + "c".repeat(16) + "d".repeat(16));
    expect(dd.querySelectorAll("wbr").length).toBe(3);
  });
});

// ---------------------------------------------------------------- L9: metric cards on mobile

describe("L9 metric cards on narrow screens", () => {
  it("reflow by width and never split a value", () => {
    expect(rules(".metric-grid").join(";")).toMatch(/repeat\(auto-fit, minmax\(200px, 1fr\)\)/);
    expect(rules(".metric strong").join(";")).toMatch(/white-space:\s*nowrap/);
  });

  it("stay two per row at 475 px and below", () => {
    const narrow = media("max-width: 475px");
    expect(rules(".analysis-summary .metric-grid", narrow).join(";")).toMatch(/grid-template-columns:\s*repeat\(2,/);
    expect(rules(".metric-grid", narrow).join(";")).toMatch(/grid-template-columns:\s*repeat\(2,/);
  });
});
