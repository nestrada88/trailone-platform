// F2: a response for a file that is no longer selected must never be shown or exported.
// Step verification: import checks, the estimate and review checks gate each step.
// Source, analysis and output are real API data (scripts/gen_verify_fixtures.py).
import { act, cleanup, createEvent, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import GuidedGPXWorkflow from "./GuidedGPXWorkflow";
import fixture from "../verify/__fixtures__/two_points.json";

const SOURCE: string = fixture.source;
let OUTPUT: string = fixture.output;
let ANALYSIS: unknown = fixture.analysis;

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
  await checked();
}

/** The review checks run in slices after the response; wait until they end. */
const checked = () => waitFor(() => expect(screen.queryByRole("button", { name: /Checking…/ })).toBeNull());

function analysisResponse() {
  return new Response(JSON.stringify(ANALYSIS), { status: 200, headers: { "Content-Type": "application/json" } });
}

function outputResponse() {
  return new Response(OUTPUT, {
    status: 200,
    headers: {
      "Content-Type": "application/gpx+xml",
      "Content-Disposition": "attachment; filename=\"a_1.0_wpt.gpx\"; filename*=UTF-8''a_1.0_wpt.gpx",
      "X-Waypoints-Generated": fixture.headers.waypoints_generated,
      "X-Total-Distance-M": fixture.headers.total_distance_m,
      "X-Distance-Method": fixture.headers.distance_method,
      "X-Reverse-Geocoding": "off"
    }
  });
}

beforeEach(() => { pending = []; OUTPUT = fixture.output; ANALYSIS = fixture.analysis; vi.stubGlobal("fetch", deferredFetch()); });

/** The fixture was generated with prefix BAT and a 0.25 km interval. */
function configure(interval = fixture.step_km) {
  fireEvent.change(document.getElementById("prefix") as HTMLInputElement, { target: { value: fixture.prefix } });
  fireEvent.change(document.getElementById("interval") as HTMLInputElement, { target: { value: interval } });
}

async function toReview() {
  render(<GuidedGPXWorkflow />);
  chooseFile("a.gpx");
  fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
  await settle(0, analysisResponse());
  configure();
  fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
  fireEvent.click(screen.getByRole("button", { name: "Generate waypoints" }));
  await settle(1, outputResponse());
}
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
    configure();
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
    configure();
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
    fireEvent.click(screen.getByRole("button", { name: "Generate waypoints" }));
    await settle(1, outputResponse());
    expect(screen.getByRole("button", { name: /Proceed to export/ })).toBeTruthy();
    expect(screen.getByRole("status").textContent).toMatch(/GPX generated and verified: \d+ review checks passed/);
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
    configure();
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
      push({ type: "result", filename: "a_1.0_wpt.gpx", waypoints_generated: Number(fixture.headers.waypoints_generated),
        total_distance_m: Number(fixture.headers.total_distance_m), distance_method_used: fixture.headers.distance_method,
        reverse_geocoding: "on", geocoding: { resolved: 4, unresolved: 0, skipped: 0 }, gpx: OUTPUT });
      close();
      await new Promise(r => setTimeout(r, 0));
    });
    await checked();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.getByRole("button", { name: /Proceed to export/ })).toBeTruthy();
    expect(screen.getByText(/Reverse geocoding: 4 place name\(s\) added/)).toBeTruthy();
  });
});

describe("GuidedGPXWorkflow step verification", () => {
  it("shows the source track and the import checks, all passing", async () => {
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    expect(screen.getByRole("status").textContent).toMatch(/GPX validated: \d+ import checks passed/);
    expect(screen.getByText(/0 failed/)).toBeTruthy();
    expect(screen.getByText("Elevation coverage")).toBeTruthy();
  });

  it("blocks Configure when the API's analysis disagrees with the file", async () => {
    const tampered = structuredClone(fixture.analysis);
    tampered.total_points += 1;
    ANALYSIS = tampered;
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    expect(screen.getAllByRole("alert")[0].textContent).toContain("import check(s) failed");
    expect((screen.getByRole("button", { name: /Continue/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("predicts the waypoint count and blocks an interval over the cap before generation", async () => {
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    configure();
    expect(screen.getByText(`${fixture.headers.waypoints_generated} of at most 5,000`)).toBeTruthy();
    configure("0.0001");
    expect(screen.getByText(/Over the maximum of 5,000 waypoints\. Use an interval of at least/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Continue/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(1); // nothing was sent to generation
  });

  it("verifies real output and lists every marker", async () => {
    await toReview();
    expect(screen.getAllByText(/0 failed/).length).toBe(1);
    expect(screen.getByText("BAT_TH")).toBeTruthy();
    expect(screen.getByText("BAT_KM000.25")).toBeTruthy();
    expect(screen.getByRole("img", { name: /Elevation profile over/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /Track plot, north up/ })).toBeTruthy();
    // hovering a table row highlights that waypoint in both views
    fireEvent.mouseEnter(screen.getByText("BAT_KM000.25").closest("tr") as HTMLElement);
    expect(document.querySelectorAll("circle.route-marker.is-selected").length).toBe(2);
    expect((screen.getByRole("checkbox", { name: /I have reviewed/ }) as HTMLInputElement).disabled).toBe(false);
  });

  it("says that it is checking, and stays locked, until the review checks end", async () => {
    render(<GuidedGPXWorkflow />);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    configure();
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
    fireEvent.click(screen.getByRole("button", { name: "Generate waypoints" }));
    await act(async () => { pending[1].resolve(outputResponse()); await new Promise(r => setTimeout(r, 0)); });
    expect((screen.getByRole("button", { name: /Checking…/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: /Back/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("status").textContent).toContain("Checking the generated file against the source");
    await checked();
    expect(screen.getByRole("status").textContent).toMatch(/GPX generated and verified/);
  });

  it("reports an output that is not GPX, and can generate again", async () => {
    OUTPUT = "<html/>";
    await toReview();
    expect(screen.getByRole("alert").textContent).toContain("The document is not GPX XML.");
    expect((screen.getByRole("button", { name: /Generate waypoints/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("blocks confirmation and export when the output was altered", async () => {
    OUTPUT = fixture.output.replace(/<trkpt lat="12.01"/, '<trkpt lat="12.0100001"');
    await toReview();
    expect(screen.getAllByRole("alert")[0].textContent).toContain("review check(s) failed");
    expect(screen.getByRole("checkbox", { name: /Confirmation is blocked/ })).toHaveProperty("disabled", true);
    expect((screen.getByRole("button", { name: /Proceed to export/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows the SHA-256 of the exact file at export", async () => {
    await toReview();
    fireEvent.click(screen.getByRole("checkbox", { name: /I have reviewed/ }));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /Proceed to export/ })); await new Promise(r => setTimeout(r, 10)); });
    const bytes = new TextEncoder().encode(fixture.output);
    const expected = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), x => x.toString(16).padStart(2, "0")).join("");
    expect(screen.getByText(expected)).toBeTruthy();
  });
});

describe("GuidedGPXWorkflow keyboard and file handling", () => {
  it("moves focus to the heading of each new stage, but not on first load", async () => {
    render(<GuidedGPXWorkflow />);
    expect(document.activeElement).toBe(document.body);
    chooseFile("a.gpx");
    fireEvent.click(screen.getByRole("button", { name: "Validate GPX" }));
    await settle(0, analysisResponse());
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Configure" }));
    configure();
    fireEvent.click(screen.getByRole("button", { name: /Continue/ }));
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Generate" }));
    fireEvent.click(screen.getByRole("button", { name: "Generate waypoints" }));
    await settle(1, outputResponse());
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Review" }));
  });

  it("does not let the browser open a file dropped beside the drop zone", () => {
    render(<GuidedGPXWorkflow />);
    const drop = (types: string[]) => {
      const event = createEvent.drop(document.body, { dataTransfer: { types, files: [], dropEffect: "copy" } });
      fireEvent(document.body, event);
      return event.defaultPrevented;
    };
    expect(drop(["Files"])).toBe(true);
    expect(drop(["text/plain"])).toBe(false); // text dropped into a field still works
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("clears the picker before it opens, so the same file can be chosen again", () => {
    render(<GuidedGPXWorkflow />);
    const input = document.getElementById("gpx-file") as HTMLInputElement;
    let value = "C:\\fakepath\\a.gpx"; // the browser fires no change event while this stays the same
    Object.defineProperty(input, "value", { configurable: true, get: () => value, set: next => { value = next; } });
    fireEvent.click(input);
    expect(value).toBe("");
  });
});
