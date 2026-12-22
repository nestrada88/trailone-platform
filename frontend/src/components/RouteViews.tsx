// Review: elevation profile (W4) and track plot (W5-A). Plain SVG with presentation
// attributes and CSS classes only: the content security policy forbids inline styles.
// Everything drawn comes from the verified review data; nothing is fetched.
import { useMemo } from "react";
import { Method } from "../verify/geo";
import { ParsedGpx, segmentsOf } from "../verify/gpx";
import { ExpectedMarker, measureTrack } from "../verify/measure";
import { LabelCandidate, XY, decimate, fitProjection, niceBelow, niceTicks, placeLabels, profileRuns, simplifyPixels, svgPath } from "../verify/route";

const PROFILE = { w: 800, h: 260, left: 56, right: 16, top: 16, bottom: 34 };
const PLOT = { w: 800, h: 440, pad: 24 };
/** Above this many waypoints, distance markers are drawn small and unlabelled (hover shows them). */
const DENSE = 100;

const km = (m: number) => (m >= 1000 ? `${(m / 1000).toLocaleString("en-US", { maximumFractionDigits: 2 })} km` : `${Math.round(m)} m`);
const short = (name: string) => name.slice(name.indexOf("_") + 1);
const kindClass = (m: ExpectedMarker) => `route-marker kind-${m.kind.toLowerCase()}`;

export interface RouteViewsProps {
  source: ParsedGpx;
  method: Method;
  markers: ExpectedMarker[];
  selected: string | null;
  onSelect: (name: string | null) => void;
}

export default function RouteViews({ source, method, markers, selected, onSelect }: RouteViewsProps) {
  const data = useMemo(() => {
    const segments = segmentsOf(source);
    const measure = measureTrack(segments, method);
    const total = measure.totalM;
    // profile
    const innerW = PROFILE.w - PROFILE.left - PROFILE.right, innerH = PROFILE.h - PROFILE.top - PROFILE.bottom;
    const xMax = total > 0 ? total : 1;
    const runs = profileRuns(segments, measure).map(run => decimate(run, 0, xMax, innerW));
    const elevations = runs.flat().map(p => p.y);
    const eMin = elevations.length ? Math.min(...elevations) : 0, eMax = elevations.length ? Math.max(...elevations) : 0;
    const margin = eMax > eMin ? (eMax - eMin) * 0.05 : 5;
    const yLo = eMin - margin, yHi = eMax + margin;
    const px = (x: number) => PROFILE.left + (x / xMax) * innerW;
    const py = (y: number) => PROFILE.top + (1 - (y - yLo) / (yHi - yLo)) * innerH;
    // plot
    const projection = fitProjection(segments.flat(), PLOT.w, PLOT.h, PLOT.pad);
    const lines = segments.map(segment => simplifyPixels(segment.map(p => projection.project(p))));
    const gaps = segments.slice(1).map((segment, i) => [projection.project(segments[i][segments[i].length - 1]), projection.project(segment[0])]);
    const scaleBarM = projection.scale > 0 ? niceBelow((PLOT.w * 0.2) / projection.scale) : 0;
    return {
      total, runs, px, py, xTicks: niceTicks(0, total, 6), yTicks: elevations.length ? niceTicks(yLo, yHi, 4) : [],
      projection, lines, gaps, scaleBarM, hasElevation: elevations.length > 0,
    };
  }, [source, method]);

  const dense = markers.length > DENSE;
  const radius = (name: string) => (selected === name ? 6 : dense ? 2.5 : 4);
  // Selected first, then trail head/end, halfway, highest, lowest, then distance markers.
  const candidates = (at: (m: ExpectedMarker) => XY | null): LabelCandidate[] =>
    markers.flatMap(m => {
      const q = at(m);
      if (!q || (dense && m.kind === "KM" && m.name !== selected)) return [];
      return [{ key: m.name, text: short(m.name), x: q.x, y: q.y, priority: m.name === selected ? -1 : m.kind === "KM" ? 1 : 0 }];
    });
  const profileLabels = data.hasElevation
    ? placeLabels(candidates(m => (m.ele === null ? null : { x: data.px(m.atM), y: data.py(m.ele) })), PROFILE.w, PROFILE.h - PROFILE.bottom)
    : [];
  const plotLabels = placeLabels(candidates(m => data.projection.project(m)), PLOT.w, PLOT.h);
  const select = (name: string) => ({
    onMouseEnter: () => onSelect(name), onFocus: () => onSelect(name), onMouseLeave: () => onSelect(null), onBlur: () => onSelect(null),
  });

  return (
    <section className="route-views" aria-label="Route views">
      <h3 className="section-title">ELEVATION PROFILE</h3>
      {data.hasElevation ? (
        <svg className="route-svg" viewBox={`0 0 ${PROFILE.w} ${PROFILE.h}`} role="img" aria-labelledby="profile-title">
          <title id="profile-title">{`Elevation profile over ${km(data.total)}, with ${markers.length} waypoints`}</title>
          {data.yTicks.map(t => (
            <g key={`y${t}`}>
              <line className="route-grid" x1={PROFILE.left} x2={PROFILE.w - PROFILE.right} y1={data.py(t)} y2={data.py(t)} />
              <text className="route-axis-label" x={PROFILE.left - 6} y={data.py(t) + 4} textAnchor="end">{`${t} m`}</text>
            </g>
          ))}
          {data.xTicks.map(t => (
            <text key={`x${t}`} className="route-axis-label" x={data.px(t)} y={PROFILE.h - 12} textAnchor="middle">{km(t)}</text>
          ))}
          {markers.filter(m => !dense || m.name === selected).map(m => (
            <line key={`l${m.name}`} className={`route-marker-line ${selected === m.name ? "is-selected" : ""}`} x1={data.px(m.atM)} x2={data.px(m.atM)} y1={PROFILE.top} y2={PROFILE.h - PROFILE.bottom} />
          ))}
          {data.runs.map((run, i) => run.length > 1 && <path key={`r${i}`} className="route-line" d={svgPath(run.map(p => ({ x: data.px(p.x), y: data.py(p.y) })))} />)}
          {data.runs.filter(run => run.length === 1).map((run, i) => <circle key={`s${i}`} className="route-point" cx={data.px(run[0].x)} cy={data.py(run[0].y)} r={2} />)}
          {markers.filter(m => m.ele !== null).map(m => (
            <circle key={`m${m.name}`} className={`${kindClass(m)} ${selected === m.name ? "is-selected" : ""}`} cx={data.px(m.atM)} cy={data.py(m.ele as number)} r={radius(m.name)} tabIndex={0} {...select(m.name)}>
              <title>{`${m.name} · ${km(m.atM)} · ${(m.ele as number).toFixed(1)} m`}</title>
            </circle>
          ))}
          {profileLabels.map(l => <text key={`t${l.key}`} className="route-marker-label" x={l.x} y={l.y} textAnchor={l.anchor}>{l.text}</text>)}
        </svg>
      ) : (
        <p className="field-help">No elevation in the file: there is no profile to draw.</p>
      )}

      <h3 className="section-title">TRACK PLOT</h3>
      <svg className="route-svg" viewBox={`0 0 ${PLOT.w} ${PLOT.h}`} role="img" aria-labelledby="plot-title">
        <title id="plot-title">{`Track plot, north up, ${data.lines.length} segment(s), ${markers.length} waypoints; no map background`}</title>
        {data.lines.map((line, i) => <path key={`p${i}`} className="route-line" d={svgPath(line)} />)}
        {data.gaps.map(([a, b], i) => <line key={`g${i}`} className="route-gap" x1={a.x} y1={a.y} x2={b.x} y2={b.y} />)}
        {markers.map(m => {
          const q: XY = data.projection.project(m);
          return (
            <g key={`pm${m.name}`}>
              <circle className={`${kindClass(m)} ${selected === m.name ? "is-selected" : ""}`} cx={q.x} cy={q.y} r={radius(m.name)} tabIndex={0} {...select(m.name)}>
                <title>{`${m.name} · ${km(m.atM)}${m.ele === null ? "" : ` · ${m.ele.toFixed(1)} m`}`}</title>
              </circle>
            </g>
          );
        })}
        {plotLabels.map(l => <text key={`pt${l.key}`} className="route-marker-label" x={l.x} y={l.y} textAnchor={l.anchor}>{l.text}</text>)}
        <text className="route-axis-label" x={PLOT.w - 16} y={22} textAnchor="end">N ↑</text>
        {data.scaleBarM > 0 && (
          <g>
            <line className="route-scale" x1={16} x2={16 + data.scaleBarM * data.projection.scale} y1={PLOT.h - 14} y2={PLOT.h - 14} />
            <text className="route-axis-label" x={16} y={PLOT.h - 20}>{km(data.scaleBarM)}</text>
          </g>
        )}
      </svg>
      <p className="field-help">Track and waypoints to scale (azimuthal equidistant, WGS-84). Dashed lines join segment gaps, which are not counted as distance.{" "}Labels that would overlap are left out{dense ? `, and above ${DENSE} waypoints only the fixed points are labelled` : ""}; hover a point or a table row to see it.</p>
    </section>
  );
}
