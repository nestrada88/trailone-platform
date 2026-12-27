import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { AnalyzeResponse, DistanceMethod, GEOCODING_NOTICE, GenerationProgress, GeocodingSummary, MAX_UPLOAD_BYTES, analyzeGpx, describeGeocoding, generateWaypoints, readFileText } from "../api/client";
import { Check, ReviewResult, allPass, estimate, importChecks, reviewSteps, summarize } from "../verify/checks";
import { ParsedGpx, parseGpx } from "../verify/gpx";
import { SourceFacts, sourceFacts } from "../verify/measure";
import { sha256Hex } from "../verify/sha256";
import { runInSlices, shown } from "../verify/steps";
import CheckList, { KeepDates } from "./CheckList";
import { fmtCoord, fmtDistance, fmtElevation, fmtTime } from "../format";
import RouteViews from "./RouteViews";
import type { ExpectedMarker } from "../verify/measure";

type Stage = 0 | 1 | 2 | 3 | 4;
const stages = [
  { label: "Import", detail: "Select & validate" },
  { label: "Configure", detail: "Set marker rules" },
  { label: "Generate", detail: "Create GPX data" },
  { label: "Review", detail: "Verify output" },
  { label: "Export", detail: "Save GPX file" },
] as const;

type GeneratedOutput = {
  blob: Blob;
  filename: string;
  count: number;
  trackPoints: number;
  geocoding: GeocodingSummary | null;
  review: ReviewResult;
};

type SourceState = { text: string; parsed: ParsedGpx; facts: SourceFacts; checks: Check[] };

function fileSize(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(2)} MB` : `${(bytes / 1024).toFixed(1)} KB`;
}

function tooLargeMessage(file: File): string {
  return `The file is ${fileSize(file.size)}; the maximum is 20 MiB (${MAX_UPLOAD_BYTES.toLocaleString("en-US")} bytes).`;
}

function elapsedLabel(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

const displayMeters = fmtElevation;
const displayKm = fmtDistance;
function displayDuration(ms: number): string {
  const s = Math.round(ms / 1000);
  return `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}
const coordinate = fmtCoord;

/** A SHA-256 that may wrap only between 16-character groups; copying it gives one unbroken value. */
export function Digest({ value }: { value: string }) {
  const groups = value.match(/.{1,16}/g) ?? [];
  return <dd className="digest">{groups.map((group, i) => <Fragment key={i}>{i > 0 && <wbr />}{group}</Fragment>)}</dd>;
}

export default function GuidedGPXWorkflow() {
  const [stage, setStage] = useState<Stage>(0);
  const [maxReached, setMaxReached] = useState<Stage>(0);
  const [file, setFile] = useState<File | null>(null);
  const [analysis, setAnalysis] = useState<AnalyzeResponse | null>(null);
  const [source, setSource] = useState<SourceState | null>(null);
  const [prefix, setPrefix] = useState("TRK");
  const [interval, setIntervalValue] = useState("1");
  const [method, setMethod] = useState<DistanceMethod>("auto");
  const [reverseGeocode, setReverseGeocode] = useState(false);
  const [output, setOutput] = useState<GeneratedOutput | null>(null);
  const [digest, setDigest] = useState<string | null>(null);
  const [selectedMarker, setSelectedMarker] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  // Changes whenever another file is chosen; a response for an older file is discarded.
  const fileVersion = useRef(0);
  // Reverse-geocoding progress (streamed by the API) and elapsed time while generating.
  const [progress, setProgress] = useState<GenerationProgress | null>(null);
  const [elapsed, setElapsed] = useState(0);
  // The API has answered and the browser is checking the result.
  const [checking, setChecking] = useState(false);

  // A new stage replaces the button that opened it, which would leave keyboard and
  // screen-reader users at the top of the page: move focus to the stage's heading.
  const heading = useRef<HTMLHeadingElement>(null);
  const shownStage = useRef<Stage>(0);
  useEffect(() => {
    if (shownStage.current !== stage) heading.current?.focus();
    shownStage.current = stage;
  }, [stage]);

  // A file dropped beside the drop zone would make the browser leave the page and lose the work.
  useEffect(() => {
    const ignore = (event: DragEvent) => {
      if (event.defaultPrevented || !event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "none";
    };
    window.addEventListener("dragover", ignore);
    window.addEventListener("drop", ignore);
    return () => { window.removeEventListener("dragover", ignore); window.removeEventListener("drop", ignore); };
  }, []);

  const intervalNumber = Number(interval);
  const formatValid = /^[A-Z]{3,6}$/.test(prefix) && interval.trim() !== "" && Number.isFinite(intervalNumber) && intervalNumber > 0 && intervalNumber <= 100;
  const plan = useMemo(
    () => (analysis && source && formatValid ? estimate(analysis, source.facts, intervalNumber, method, reverseGeocode) : null),
    [analysis, source, formatValid, intervalNumber, method, reverseGeocode]
  );
  const importOk = source !== null && allPass(source.checks);
  const configurationValid = formatValid && plan !== null && !plan.overCap;
  const reviewOk = output !== null && allPass(output.review.checks);
  // The views draw the generated file's own waypoints (position and elevation as written),
  // placed along the track at the distance the review verified for each name.
  const expectedByName = useMemo(() => new Map(output?.review.expected.map(e => [e.name, e])), [output]);
  const drawn = useMemo((): ExpectedMarker[] => (output?.review.generated ?? []).flatMap(w => {
    const e = expectedByName.get((w.name ?? "").trim());
    return e ? [{ ...e, lat: w.lat, lon: w.lon, ele: w.ele }] : [];
  }), [output, expectedByName]);
  const accessible: boolean[] = [true, analysis !== null && importOk, analysis !== null && importOk && configurationValid, output !== null, output !== null && reviewOk && confirmed];

  function clearFeedback() { setError(""); setNotice(""); }
  function invalidateOutput() { setOutput(null); setConfirmed(false); setDigest(null); }
  function chooseFile(next: File | null) {
    fileVersion.current += 1;
    clearFeedback(); setFile(next); setAnalysis(null); setSource(null); invalidateOutput(); setStage(0); setMaxReached(0);
    if (next && !next.name.toLowerCase().endsWith(".gpx")) setError("Choose a file with the .gpx extension.");
    else if (next && next.size > MAX_UPLOAD_BYTES) setError(tooLargeMessage(next));
  }
  function changeConfig() { clearFeedback(); invalidateOutput(); setMaxReached(1); }
  function navigate(target: Stage) {
    if (!busy && target <= maxReached && accessible[target]) { clearFeedback(); setStage(target); }
  }

  async function importFile() {
    if (!file || !file.name.toLowerCase().endsWith(".gpx")) { setError("Select a valid .gpx file before continuing."); return; }
    if (file.size > MAX_UPLOAD_BYTES) { setError(tooLargeMessage(file)); return; }
    setBusy(true); clearFeedback();
    const version = fileVersion.current;
    try {
      const result = await analyzeGpx(file);
      if (version !== fileVersion.current) return; // another file was chosen meanwhile
      // The browser reads the same file itself and checks every value the API reported.
      const text = await readFileText(file);
      const parsed = parseGpx(text);
      const facts = sourceFacts(parsed);
      const checks = importChecks(result, facts);
      if (version !== fileVersion.current) return;
      setAnalysis(result);
      setSource({ text, parsed, facts, checks });
      invalidateOutput();
      setStage(1); setMaxReached(1);
      const { passed, failed } = summarize(checks);
      if (failed) setError(`${failed} import check(s) failed: the API's analysis does not match the file. Continuing is blocked.`);
      else setNotice(`GPX validated: ${passed} import checks passed. Review the source track and configure marker generation.`);
    } catch (cause) {
      if (version !== fileVersion.current) return;
      setError(cause instanceof Error ? cause.message : "GPX validation failed.");
    } finally { setBusy(false); }
  }

  function submitConfiguration() {
    clearFeedback();
    if (!formatValid) { setError("Prefix must contain 3–6 uppercase letters; interval must be greater than 0 and no more than 100 km."); return; }
    if (!importOk) { setError("Import checks failed; generation is blocked."); return; }
    if (plan?.overCap) { setError(`This interval would create ${plan.total.toLocaleString()} waypoints; the maximum is ${plan.cap.toLocaleString()}.`); return; }
    setStage(2); setMaxReached(2);
  }

  async function createOutput() {
    if (!file || !analysis || !source || !plan || !configurationValid) { setError("A validated GPX file and a valid configuration are required."); return; }
    setBusy(true); clearFeedback(); invalidateOutput();
    const version = fileVersion.current;
    setProgress(null); setElapsed(0);
    const started = Date.now();
    const timer = reverseGeocode ? window.setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 1000) : undefined;
    const onProgress = (next: GenerationProgress) => { if (version === fileVersion.current) setProgress(next); };
    try {
      const response = await generateWaypoints(file, prefix, intervalNumber, method, reverseGeocode, onProgress);
      const outputText = await response.blob.text();
      setChecking(true);
      await shown();
      const review = await runInSlices(reviewSteps({
        source: source.parsed, report: analysis, prefix, stepKm: intervalNumber, method,
        headerCount: response.generatedCount === null ? null : Number(response.generatedCount),
        serverTotalM: response.totalDistanceM, serverMethod: response.distanceMethod,
        geocoding: response.geocoding, estimateTotal: plan.total,
        sourceText: source.text, outputText,
      }));
      if (version !== fileVersion.current) return; // defensive: the file cannot change while busy today
      setOutput({
        blob: response.blob, filename: response.filename ?? "trailone_waypoints.gpx", count: review.generated.length,
        trackPoints: review.trackPoints, geocoding: response.geocoding, review,
      });
      setStage(3); setMaxReached(3);
      const { passed, failed } = summarize(review.checks);
      if (failed) setError(`${failed} review check(s) failed. Export is blocked; see the failed checks below.`);
      else setNotice(`GPX generated and verified: ${passed} review checks passed. Review the output before export.`);
    } catch (cause) {
      if (version !== fileVersion.current) return;
      setError(cause instanceof Error ? cause.message : "Waypoint generation failed.");
    } finally { window.clearInterval(timer); setProgress(null); setChecking(false); setBusy(false); }
  }

  async function openExport() {
    if (!output || !reviewOk || !confirmed) return;
    setMaxReached(4); setStage(4); clearFeedback();
    const blob = output.blob;
    setDigest(null);
    try {
      const hex = await sha256Hex(blob);
      setDigest(current => (current === null ? hex : current));
    } catch {
      setError("The SHA-256 fingerprint could not be computed.");
    }
  }

  function exportFile() {
    if (!output || !confirmed || !reviewOk) { setError("Review confirmation is required before export."); return; }
    clearFeedback();
    const url = URL.createObjectURL(output.blob);
    const anchor = document.createElement("a");
    anchor.href = url; anchor.download = output.filename;
    document.body.append(anchor); anchor.click(); anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 3000);
    setNotice(`Export requested for ${output.filename}. Check your browser's download manager to confirm the file was saved, and compare its SHA-256 with the value shown.`);
  }

  const elevation = analysis?.elevation_statistics ?? null;
  const facts = source?.facts ?? null;
  const autoMethod = analysis?.distance.auto_method ?? "geodesic";
  const autoTotal = analysis ? (analysis.distance[autoMethod]?.total_distance_m ?? null) : null;

  return (
    <div className="workflow-layout">
      <nav className="workflow-navigation" aria-label="GPX processing stages">
        <div className="navigation-heading">PROCESS / 05 STAGES</div>
        <ol className="steps">
          {stages.map((item, index) => (
            <li key={item.label}>
              <button className={`step ${stage === index ? "is-current" : ""}`} type="button" aria-current={stage === index ? "step" : undefined} onClick={() => navigate(index as Stage)} disabled={busy || index > maxReached || !accessible[index]}>
                <span className="step-number">{String(index + 1).padStart(2, "0")}</span>
                <span className="step-body"><strong>{item.label}</strong><small>{item.detail}</small></span>
                {index < stage && accessible[index] && <span aria-hidden="true" className="step-check">✓</span>}
              </button>
            </li>
          ))}
        </ol>
        <div className="navigation-note"><strong>Working principle</strong><p>Every value shown is checked against an independent reading of your file. A failed check blocks the next step.</p></div>
      </nav>

      <section className="workflow-panel" aria-labelledby="stage-title">
        <div className="stage-heading">
          <p className="eyebrow">STAGE {String(stage + 1).padStart(2, "0")} / 05</p>
          <h2 id="stage-title" ref={heading} tabIndex={-1}>{stages[stage].label}</h2>
          <p className="stage-detail">{[
            "Load a GPX track. The API analyses it and the browser checks the analysis against its own reading of the file.",
            "Check the source track, then set the marker rules. The estimate shows the result before anything is generated.",
            "Generate the enriched GPX. The result is verified before review.",
            "Every track point, kept waypoint and generated marker is checked against the source file.",
            "Save the verified GPX to your device."
          ][stage]}</p>
        </div>

        {error && <p className="feedback feedback-error" role="alert"><strong>Attention:</strong> {error}</p>}
        {notice && <p className="feedback feedback-status" role="status" aria-live="polite">{notice}</p>}

        {stage === 0 && <div className="stage-content">
          <label className="form-label" htmlFor="gpx-file">GPX track file <span className="field-meta">REQUIRED</span></label>
          <div
            className={`drop-zone ${dragging ? "is-dragging" : ""}`}
            onDragOver={event => { event.preventDefault(); if (!busy) setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={event => { event.preventDefault(); setDragging(false); if (!busy) chooseFile(event.dataTransfer.files?.[0] ?? null); }}
          >
            <input id="gpx-file" type="file" accept=".gpx,application/gpx+xml" disabled={busy} onClick={event => { event.currentTarget.value = ""; /* so the same file, once corrected, can be chosen again */ }} onChange={event => chooseFile(event.target.files?.[0] ?? null)} />
            <span className="drop-hint">or drop a .gpx file here</span>
          </div>
          <p className="field-help">Select an existing .gpx track. The server validates the structure, coordinates, and elevation data.</p>
          {file && <dl className="key-value"><div><dt>File</dt><dd>{file.name}</dd></div><div><dt>File size</dt><dd>{fileSize(file.size)}</dd></div><div><dt>Status</dt><dd>{analysis ? "Validated" : "Not yet validated"}</dd></div></dl>}
          <div className="button-row"><button className="primary-button" disabled={busy || !file || file.size > MAX_UPLOAD_BYTES} onClick={importFile} type="button">{busy ? "Validating…" : "Validate GPX"}<span aria-hidden="true">→</span></button></div>
        </div>}

        {stage === 1 && analysis && facts && source && <div className="stage-content">
          <section className="analysis-summary" aria-labelledby="analysis-title"><h3 id="analysis-title">SOURCE TRACK / ANALYSIS</h3>
            <div className="metric-grid">
              <div className="metric"><span>Track points</span><strong>{analysis.total_points.toLocaleString()}</strong><small>points</small></div>
              <div className="metric"><span>Distance ({autoMethod})</span><strong>{autoTotal === null ? "—" : displayKm(autoTotal)}</strong><small>3D, within segments</small></div>
              <div className="metric"><span>Positive elevation</span><strong>{elevation ? displayMeters(elevation.total_ascent) : "—"}</strong><small>ascent</small></div>
              <div className="metric"><span>Negative elevation</span><strong>{elevation ? displayMeters(elevation.total_descent) : "—"}</strong><small>descent</small></div>
              <div className="metric"><span>Elevation coverage</span><strong>{analysis.points_with_elevation.toLocaleString()} / {analysis.total_points.toLocaleString()}</strong><small>points with elevation</small></div>
              <div className="metric"><span>Segment gaps</span><strong>{analysis.distance.gap_count}</strong><small>{displayKm(analysis.distance.haversine.gap_distance_m)} excluded</small></div>
            </div>
            <dl className="key-value summary-details">
              <div><dt>Tracks / segments</dt><dd>{analysis.tracks} / {analysis.segments}</dd></div>
              <div><dt>Elevation min / max</dt><dd>{elevation ? `${displayMeters(elevation.min_elevation)} / ${displayMeters(elevation.max_elevation)}` : "No elevation data: highest and lowest point markers will be omitted"}</dd></div>
              <div><dt>Start</dt><dd>{coordinate(analysis.start_point.latitude, analysis.start_point.longitude)}</dd></div>
              <div><dt>End</dt><dd>{coordinate(analysis.end_point.latitude, analysis.end_point.longitude)}</dd></div>
              <div><dt>Bounds</dt><dd>{coordinate(analysis.bounds.min_latitude, analysis.bounds.min_longitude)} → {coordinate(analysis.bounds.max_latitude, analysis.bounds.max_longitude)}</dd></div>
              <div><dt>Recorded time</dt><dd><KeepDates text={analysis.time ? `${fmtTime(Date.parse(analysis.time.first))} → ${fmtTime(Date.parse(analysis.time.last))} (${displayDuration(Date.parse(analysis.time.last) - Date.parse(analysis.time.first))})` : "No timestamps in the file"} /></dd></div>
              <div><dt>Waypoints already in the file</dt><dd>{analysis.source_waypoints} (kept unchanged)</dd></div>
            </dl>
            {analysis.points_with_elevation > 0 && analysis.points_with_elevation < analysis.total_points && <p className="notice-band">Only {analysis.points_with_elevation.toLocaleString()} of {analysis.total_points.toLocaleString()} points have an elevation. Ascent, descent, minimum and maximum cover those points only; markers between points without elevation get no elevation.</p>}
            {analysis.time && analysis.time.backward_steps > 0 && <p className="notice-band">{analysis.time.backward_steps} timestamp(s) go backwards. The recording order may be inconsistent; distances follow the point order in the file.</p>}
          </section>
          <CheckList title="IMPORT CHECKS / API VS BROWSER" checks={source.checks} />
          <div className="form-grid">
            <div className="form-field"><label className="form-label" htmlFor="prefix">Waypoint prefix</label><input id="prefix" value={prefix} maxLength={6} minLength={3} pattern="[A-Z]{3,6}" onChange={e => {changeConfig(); setPrefix(e.target.value.toUpperCase().replace(/[^A-Z]/g, "").slice(0, 6));}} aria-describedby="prefix-help"/><p className="field-help" id="prefix-help">3–6 uppercase letters. Example: LCST.</p></div>
            <div className="form-field"><label className="form-label" htmlFor="interval">Waypoint interval <span className="unit">KM</span></label><input id="interval" type="number" min="0.000001" max="100" step="any" value={interval} onChange={e => {changeConfig(); setIntervalValue(e.target.value);}} aria-describedby="interval-help"/><p className="field-help" id="interval-help">Greater than 0 and at most 100 km.</p></div>
            <div className="form-field full-span"><label className="form-label" htmlFor="method">Distance calculation</label><select id="method" value={method} onChange={e => {changeConfig(); setMethod(e.target.value as DistanceMethod);}}><option value="auto">Automatic — {autoMethod} for this track</option><option value="geodesic">Geodesic</option><option value="haversine">Haversine</option></select><p className="field-help">Automatic uses geodesic up to 50,000 points and haversine above.</p></div>
            <div className="form-field full-span"><label className="confirm-control"><input type="checkbox" checked={reverseGeocode} onChange={e => {changeConfig(); setReverseGeocode(e.target.checked);}} aria-describedby="geocode-help"/><span>Reverse-geocode waypoint coordinates (online)</span></label><p className="field-help" id="geocode-help">{GEOCODING_NOTICE}</p></div>
          </div>
          {plan && <section className="analysis-summary estimate" aria-labelledby="estimate-title"><h3 id="estimate-title">ESTIMATE / BEFORE GENERATION</h3>
            <dl className="key-value summary-details">
              <div><dt>Method used</dt><dd>{plan.method}</dd></div>
              <div><dt>Distance basis</dt><dd>{displayKm(plan.totalM)} ({plan.totalSource === "server" ? "API analysis, checked" : "browser figure; the API computes it at generation"})</dd></div>
              <div><dt>Distance markers</dt><dd>{plan.markers.toLocaleString()}</dd></div>
              <div><dt>Fixed points</dt><dd>{plan.fixed} (trail head, trail end{plan.totalM > 0 ? ", halfway" : ""}{facts.pointsWithElevation ? ", highest, lowest" : ""})</dd></div>
              <div><dt>Total waypoints</dt><dd>{plan.total.toLocaleString()} of at most {plan.cap.toLocaleString()}</dd></div>
              {reverseGeocode && <div><dt>Place-name lookups</dt><dd>{plan.geocodePlanned.toLocaleString()} planned{plan.geocodeSkipped ? `, ${plan.geocodeSkipped.toLocaleString()} skipped (limit ${analysis.limits.reverse_geocode_max_waypoints})` : ""}; at least {elapsedLabel(Math.ceil(plan.geocodeMinSeconds))}, stopped at {elapsedLabel(Math.floor(plan.geocodeBudgetS))}</dd></div>}
            </dl>
            {plan.overCap && <p className="notice-band" role="alert">Over the maximum of {plan.cap.toLocaleString()} waypoints.{plan.minimumStepKm !== null ? ` Use an interval of at least ${plan.minimumStepKm} km.` : ""}</p>}
          </section>}
          <div className="button-row"><button className="secondary-button" onClick={() => navigate(0)}>← Back</button><button className="primary-button" onClick={submitConfiguration} disabled={!importOk || (plan?.overCap ?? false)}>Continue <span aria-hidden="true">→</span></button></div>
        </div>}

        {stage === 2 && analysis && plan && <div className="stage-content">
          <h3 className="section-title">GENERATION PARAMETERS</h3>
          <dl className="key-value"><div><dt>Input</dt><dd>{file?.name}</dd></div><div><dt>Prefix</dt><dd>{prefix}</dd></div><div><dt>Waypoint spacing</dt><dd>{intervalNumber.toLocaleString()} km</dd></div><div><dt>Method</dt><dd>{method === "auto" ? `auto (${plan.method})` : method}</dd></div><div><dt>Reverse geocoding</dt><dd>{reverseGeocode ? "On · online" : "Off"}</dd></div><div><dt>Original track points</dt><dd>{analysis.total_points.toLocaleString()}</dd></div><div><dt>Expected waypoints</dt><dd>{plan.total.toLocaleString()}</dd></div></dl>
          <p className="notice-band">No download will start at generation. The resulting file is verified, then inspected during the Review stage.{reverseGeocode ? " Reverse geocoding adds at least 1 second per waypoint." : ""}</p>
          {checking && <p className="field-help" role="status">Checking the generated file against the source. A very large track can take several seconds.</p>}
          {busy && !checking && reverseGeocode && (
            <div className="geocode-progress">
              <progress aria-label="Place names looked up" max={progress && progress.total > 0 ? progress.total : undefined} value={progress && progress.total > 0 ? progress.done : undefined} />
              <p className="field-help geocode-progress-text"><span aria-live="polite">{progress && progress.total > 0 ? `Looking up place names: ${progress.done} of ${progress.total}` : "Preparing waypoints…"}</span><span>{`Elapsed ${elapsedLabel(elapsed)}`}</span></p>
            </div>
          )}
          <div className="button-row"><button className="secondary-button" onClick={() => navigate(1)} disabled={busy}>← Back</button><button className="primary-button" onClick={createOutput} disabled={busy}>{checking ? "Checking…" : busy ? (reverseGeocode ? "Generating and geocoding…" : "Generating…") : "Generate waypoints"}<span aria-hidden="true">→</span></button></div>
        </div>}

        {stage === 3 && output && <div className="stage-content">
          <div className="metric-grid"><div className="metric"><span>Generated waypoints</span><strong>{output.count.toLocaleString()}</strong><small>expected {output.review.expected.length.toLocaleString()}</small></div><div className="metric"><span>Original track points</span><strong>{analysis?.total_points.toLocaleString()}</strong><small>source file</small></div><div className="metric"><span>Output track points</span><strong>{output.trackPoints.toLocaleString()}</strong><small>compared point by point</small></div></div>
          {output.geocoding && <p className="field-help">Reverse geocoding: {describeGeocoding(output.geocoding)}.</p>}
          <CheckList title="REVIEW CHECKS / OUTPUT VS SOURCE" checks={output.review.checks} />
          {source && <RouteViews source={source.parsed} measure={output.review.measure} markers={drawn} selected={selectedMarker} onSelect={setSelectedMarker} />}
          <h3 className="section-title">GENERATED MARKERS</h3>
          <div className="check-table-wrap marker-table-scroll">
            <table className="check-table marker-table">
              <thead><tr><th scope="col">#</th><th scope="col">Name</th><th scope="col">Along track</th><th scope="col">Latitude, longitude</th><th scope="col">Elevation</th><th scope="col">Description</th></tr></thead>
              <tbody>{output.review.generated.map((w, index) => {
                const name = (w.name ?? "").trim();
                const expected = expectedByName.get(name);
                return <tr key={`${index}-${w.name}`} className={selectedMarker === name ? "is-selected" : undefined} onMouseEnter={() => setSelectedMarker(name)} onMouseLeave={() => setSelectedMarker(null)}><td className="marker-index" data-label="#">{String(index + 1).padStart(2, "0")}</td><td data-label="Name">{w.name}</td><td data-label="Along track">{expected ? displayKm(expected.atM) : "—"}</td><td data-label="Latitude, longitude">{coordinate(w.lat, w.lon)}</td><td data-label="Elevation">{w.ele === null ? "—" : displayMeters(w.ele)}</td><td data-label="Description">{w.desc}</td></tr>;
              })}</tbody>
            </table>
          </div>
          <label className="confirm-control"><input type="checkbox" checked={confirmed} disabled={!reviewOk} onChange={event => setConfirmed(event.target.checked)}/><span>{reviewOk ? "I have reviewed the verified output. The checks do not replace independent navigation verification in the field." : "Confirmation is blocked: one or more review checks failed."}</span></label>
          <div className="button-row"><button className="secondary-button" onClick={() => navigate(2)}>← Back</button><button className="primary-button" disabled={!confirmed || !reviewOk} onClick={openExport}>Proceed to export <span aria-hidden="true">→</span></button></div>
        </div>}

        {stage === 4 && output && <div className="stage-content">
          <div className="export-panel"><span className="export-glyph" aria-hidden="true">GPX</span><div><strong>{output.filename}</strong><p>{fileSize(output.blob.size)} · {output.count} waypoints · GPX XML</p></div></div>
          <dl className="key-value"><div><dt>SHA-256</dt>{digest ? <Digest value={digest} /> : <dd className="digest">Computing…</dd>}</div></dl>
          <p className="field-help">The fingerprint is of the exact file being downloaded. To confirm the saved copy, run <code>sha256sum</code> on it and compare.</p>
          <div className="button-row"><button className="secondary-button" onClick={() => navigate(3)}>← Review</button><button className="primary-button" onClick={exportFile}>Download GPX <span aria-hidden="true">↓</span></button></div>
        </div>}
      </section>
    </div>
  );
}
