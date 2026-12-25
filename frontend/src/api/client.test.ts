// Streaming mode of generateWaypoints: progress while place names are looked up.
import { afterEach, describe, expect, it, vi } from "vitest";
import { analyzeGpx, generateWaypoints } from "./client";

const GPX = '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><wpt lat="12" lon="-86"><name>Volcán</name></wpt></gpx>';
const encoder = new TextEncoder();

function ndjsonResponse(chunks: Uint8Array[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) { chunks.forEach(chunk => controller.enqueue(chunk)); controller.close(); }
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "application/x-ndjson" } });
}

function lines(...events: object[]): string {
  return events.map(event => JSON.stringify(event)).join("\n") + "\n";
}

const RESULT = {
  type: "result", filename: "Volcán_1.0_wpt.gpx", waypoints_generated: 3, reverse_geocoding: "on",
  geocoding: { resolved: 2, unresolved: 1, skipped: 0 }, gpx: GPX
};
const file = new File(["<gpx/>"], "Volcán.gpx");

afterEach(() => { vi.unstubAllGlobals(); });

describe("generateWaypoints streaming", () => {
  it("reports progress and returns the result, with lines and characters split across chunks", async () => {
    const text = lines({ type: "start", total: 3 }, { type: "progress", done: 1, total: 3 }, { type: "progress", done: 2, total: 3 },
      { type: "progress", done: 3, total: 3 }, RESULT);
    const bytes = encoder.encode(text);
    const split = bytes.indexOf(encoder.encode("á")[0]) + 1; // inside the two-byte "á"
    const fetchMock = vi.fn(async () => ndjsonResponse([bytes.slice(0, 7), bytes.slice(7, split), bytes.slice(split)]));
    vi.stubGlobal("fetch", fetchMock);
    const seen: Array<[number, number]> = [];
    const result = await generateWaypoints(file, "ABC", 1, "auto", true, p => seen.push([p.done, p.total]));
    expect(seen).toEqual([[0, 3], [1, 3], [2, 3], [3, 3]]);
    expect(result.filename).toBe("Volcán_1.0_wpt.gpx");
    expect(result.generatedCount).toBe("3");
    expect(result.geocoding).toEqual({ resolved: 2, unresolved: 1, skipped: 0 });
    expect(await result.blob.text()).toBe(GPX);
    const init = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect(new Headers(init.headers).get("Accept")).toBe("application/x-ndjson");
  });

  it("rejects with the server's message on an error line", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ndjsonResponse([encoder.encode(lines({ type: "start", total: 2 }, { type: "error", detail: "Internal server error." }))])));
    await expect(generateWaypoints(file, "ABC", 1, "auto", true, () => {})).rejects.toThrow("Internal server error.");
  });

  it("rejects when the stream ends without a result", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ndjsonResponse([encoder.encode(lines({ type: "start", total: 2 }, { type: "progress", done: 1, total: 2 }))])));
    await expect(generateWaypoints(file, "ABC", 1, "auto", true, () => {})).rejects.toThrow("The connection closed before the result arrived.");
  });

  it("does not ask for a stream without reverse geocoding", async () => {
    const fetchMock = vi.fn(async () => new Response(GPX, {
      status: 200, headers: { "Content-Type": "application/gpx+xml", "X-Waypoints-Generated": "1", "X-Reverse-Geocoding": "off" }
    }));
    vi.stubGlobal("fetch", fetchMock);
    const result = await generateWaypoints(file, "ABC", 1, "auto", false, () => {});
    const init = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect(new Headers(init.headers).get("Accept")).toBeNull();
    expect(result.generatedCount).toBe("1");
  });

  it("falls back to the plain response if the server does not stream", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(GPX, {
      status: 200,
      headers: { "Content-Type": "application/gpx+xml", "X-Waypoints-Generated": "1", "X-Reverse-Geocoding": "on",
        "X-Geocoded-Resolved": "1", "X-Geocoded-Unresolved": "0", "X-Geocoded-Skipped": "0" }
    })));
    const result = await generateWaypoints(file, "ABC", 1, "auto", true, () => {});
    expect(result.geocoding).toEqual({ resolved: 1, unresolved: 0, skipped: 0 });
    expect(await result.blob.text()).toBe(GPX);
  });
});

describe("error messages", () => {
  const answer = (body: string, status: number, type = "application/json") =>
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status, headers: { "Content-Type": type } })));

  it("shows the API's message", async () => {
    answer('{"detail":"Uploaded GPX file is empty."}', 400);
    await expect(analyzeGpx(file)).rejects.toThrow(/^Uploaded GPX file is empty\.$/);
  });

  it("turns the list of a 422 into text that names each field", async () => {
    answer(JSON.stringify({ detail: [
      { type: "float_parsing", loc: ["body", "step_size"], msg: "Input should be a valid number", input: "x" },
      { type: "extra_forbidden", loc: ["body", "extra"], msg: "Extra inputs are not permitted", input: "1" },
    ] }), 422);
    await expect(generateWaypoints(file, "ABC", 1)).rejects.toThrow(
      "The server refused the request. step_size: Input should be a valid number; extra: Extra inputs are not permitted");
  });

  it("says that the API is not answering when nginx sends its own 502 or 504", async () => {
    for (const status of [502, 504]) {
      answer("<html>Bad Gateway</html>", status, "text/html");
      await expect(analyzeGpx(file)).rejects.toThrow(`The API is not answering (status ${status}).`);
    }
    answer("<html></html>", 418, "text/html");
    await expect(analyzeGpx(file)).rejects.toThrow("Request failed with status 418");
  });

  it("tells an unreachable server from a file that can no longer be read", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await expect(analyzeGpx(file)).rejects.toThrow("The server could not be reached.");
    const moved = new File(["<gpx/>"], "moved.gpx");
    moved.text = async () => { throw new DOMException("not readable", "NotReadableError"); };
    await expect(analyzeGpx(moved)).rejects.toThrow("The file could not be read.");
  });

  it("explains an analysis that is not JSON", async () => {
    answer("<html></html>", 200, "text/html");
    await expect(analyzeGpx(file)).rejects.toThrow("The server's answer could not be read.");
  });

  it("explains a stream cut off in the middle of a line", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ndjsonResponse([encoder.encode('{"type":"start","total":2}\n{"type":"res')])));
    await expect(generateWaypoints(file, "ABC", 1, "auto", true, () => {})).rejects.toThrow("The connection closed before the result arrived.");
  });
});
