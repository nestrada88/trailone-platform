// F2: a response for a file that is no longer selected must never be shown or exported.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import GuidedGPXWorkflow from "./GuidedGPXWorkflow";

const NS = "http://www.topografix.com/GPX/1/1";
const SOURCE = `<gpx version="1.1" creator="t" xmlns="${NS}"><trk><trkseg>` +
  `<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>` +
  `</trkseg></trk></gpx>`;
const OUTPUT = `<gpx version="1.1" creator="t" xmlns="${NS}">` +
  `<wpt lat="12" lon="-86"><name>ABC_TH</name></wpt><wpt lat="12.01" lon="-86"><name>ABC_TE</name></wpt>` +
  `<trk><trkseg><trkpt lat="12" lon="-86"/><trkpt lat="12.01" lon="-86"/></trkseg></trk></gpx>`;
const ANALYSIS = {
  tracks: 1, segments: 1, total_points: 2,
  elevation_statistics: { total_ascent: 1, total_descent: 0, max_elevation: 2, min_elevation: 1, elevation_range: 1 }
};

type Pending = { resolve: (response: Response) => void };
let pending: Pending[] = [];

function deferredFetch() {
  return vi.fn(() => new Promise<Response>(resolve => { pending.push({ resolve }); }));
}

function gpxFile(name: string) {
  return new File([SOURCE], name, { type: "application/gpx+xml" });
}

function chooseFile(name: string) {
  const input = document.getElementById("gpx-file") as HTMLInputElement;
  fireEvent.change(input, { target: { files: [gpxFile(name)] } });
  return input;
}

async function settle(index: number, response: Response) {
  await act(async () => { pending[index].resolve(response); await new Promise(r => setTimeout(r, 0)); });
}

function analysisResponse() {
  return new Response(JSON.stringify(ANALYSIS), { status: 200, headers: { "Content-Type": "application/json" } });
}

function outputResponse() {
  return new Response(OUTPUT, {
    status: 200,
    headers: {
      "Content-Type": "application/gpx+xml",
      "Content-Disposition": "attachment; filename=\"a_1.0_wpt.gpx\"; filename*=UTF-8''a_1.0_wpt.gpx",
      "X-Waypoints-Generated": "2",
      "X-Reverse-Geocoding": "off"
    }
  });
}

beforeEach(() => { pending = []; vi.stubGlobal("fetch", deferredFetch()); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("GuidedGPXWorkflow request/file consistency", () => {
  it("disables the file picker while a request runs", async () => {
    render(<GuidedGPXWorkflow />);
    const input = chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    expect(input.disabled).toBe(true);
    await settle(0, analysisResponse());
    expect((document.getElementById("gpx-file") as HTMLInputElement | null)?.disabled ?? false).toBe(false);
  });

  it("discards an analysis that finishes after another file was chosen", async () => {
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    chooseFile("b.gpx"); // e.g. a scripted change while the request for a.gpx is open
    await settle(0, analysisResponse());
    expect(screen.queryByRole("status")).toBeNull(); // no "validation completed" for b.gpx
    expect(screen.getByRole("button", { name: "Validate GPX" })).toBeTruthy(); // still at Import
  });

  it("keeps the file fixed while waypoints are generated", async () => {
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
    fireEvent.click(screen.getByRole("button", { name: "Generate waypoints" }));
    // The file picker lives on the Import stage, which cannot be reached while busy.
    expect(document.getElementById("gpx-file")).toBeNull();
    expect((screen.getByRole("button", { name: /Import/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: /Back/ }) as HTMLButtonElement).disabled).toBe(true);
    await settle(1, outputResponse());
    expect(screen.getByRole("button", { name: /Proceed to export/ })).toBeTruthy();
  });

  it("still completes the normal flow", async () => {
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
    fireEvent.click(screen.getByRole("button", { name: "Generate waypoints" }));
    await settle(1, outputResponse());
    expect(screen.getByRole("button", { name: /Proceed to export/ })).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("GPX generated and structurally checked");
  });

  it("refuses a file over 20 MiB before uploading it", () => {
    render(<GuidedGPXWorkflow />);
    const input = document.getElementById("gpx-file") as HTMLInputElement;
    const big = new File([new Uint8Array(20 * 1024 * 1024 + 1)], "big.gpx", { type: "application/gpx+xml" });
    fireEvent.change(input, { target: { files: [big] } });
    expect(screen.getByRole("alert").textContent).toContain("The file is 20.00 MB; the maximum is 20 MiB (20,971,520 bytes).");
    expect((screen.getByRole("button", { name: "Validate GPX" }) as HTMLButtonElement).disabled).toBe(true);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("accepts a file of exactly 20 MiB", () => {
    render(<GuidedGPXWorkflow />);
    const input = document.getElementById("gpx-file") as HTMLInputElement;
    const max = new File([new Uint8Array(20 * 1024 * 1024)], "max.gpx", { type: "application/gpx+xml" });
    fireEvent.change(input, { target: { files: [max] } });
    expect(screen.queryByRole("alert")).toBeNull();
    expect((screen.getByRole("button", { name: "Validate GPX" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("shows reverse-geocoding progress while place names are looked up", async () => {
    let push: (event: object) => void = () => {};
    let close: () => void = () => {};
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        const encoder = new TextEncoder();
        push = event => controller.enqueue(encoder.encode(JSON.stringify(event) + "\n"));
        close = () => controller.close();
      }
    });
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    fireEvent.click(screen.getByRole("checkbox", { name: /Reverse-geocode waypoint coordinates/ }));
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
    fireEvent.click(screen.getByRole("button", { name: "Generate waypoints" }));
    expect(new Headers((vi.mocked(fetch).mock.calls[1] as unknown as [string, RequestInit])[1].headers).get("Accept")).toBe("application/x-ndjson");

    const bar = () => screen.getByRole("progressbar", { name: "Place names looked up" }) as HTMLProgressElement;
    expect(bar().hasAttribute("value")).toBe(false); // indeterminate until the total is known
    await settle(1, new Response(body, { status: 200, headers: { "Content-Type": "application/x-ndjson" } }));
    await act(async () => { push({ type: "start", total: 4 }); push({ type: "progress", done: 1, total: 4 }); await new Promise(r => setTimeout(r, 0)); });
    expect(bar().value).toBe(1);
    expect(bar().max).toBe(4);
    expect(screen.getByText("Looking up place names: 1 of 4")).toBeTruthy();
    await act(async () => { push({ type: "progress", done: 3, total: 4 }); await new Promise(r => setTimeout(r, 0)); });
    expect(bar().value).toBe(3);
    expect(screen.getByText(/^Elapsed \d+:\d{2}$/)).toBeTruthy();

    await act(async () => {
      push({ type: "progress", done: 4, total: 4 });
      push({ type: "result", filename: "a_1.0_wpt.gpx", waypoints_generated: 2, reverse_geocoding: "on",
        geocoding: { resolved: 4, unresolved: 0, skipped: 0 }, gpx: OUTPUT });
      close();
      await new Promise(r => setTimeout(r, 0));
    });
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.getByRole("button", { name: /Proceed to export/ })).toBeTruthy();
    expect(screen.getByText(/Reverse geocoding: 4 place name\(s\) added/)).toBeTruthy();
  });
});
