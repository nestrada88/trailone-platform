// Declared tolerances (decision D2). Values copied from the files are compared exactly.

/** Generated marker position vs the browser's own interpolation, metres (horizontal). */
export const MARKER_POSITION_M = 0.5;
/** Generated marker elevation vs the browser's own interpolation, metres. */
export const MARKER_ELEVATION_M = 0.5;
/** A marker must lie on its pair: d(a,m) + d(m,b) - d(a,b) at most this, metres. */
export const ON_TRACK_EXCESS_M = 0.5;
/** Track and gap totals, server vs browser: relative tolerance (0.01 %) ... */
export const TOTAL_RELATIVE = 1e-4;
/** ... with this absolute floor, metres, for totals at or near zero. */
export const TOTAL_ABSOLUTE_FLOOR_M = 1e-6;
/**
 * A marker closer than this to the end of the track may or may not exist: the two sides'
 * totals differ by rounding, so either count is right. Relative (1e-9) ...
 */
export const MARKER_COUNT_RELATIVE = 1e-9;
/** ... with this absolute floor, metres. */
export const MARKER_COUNT_FLOOR_M = 1e-6;
/** Elevation statistics are rounded to 0.01 m by the API. */
export const ELEVATION_STAT_M = 0.005 + 1e-9;

export function withinTotal(a: number, b: number): boolean {
  return Math.abs(a - b) <= Math.max(TOTAL_RELATIVE * Math.abs(b), TOTAL_ABSOLUTE_FLOOR_M);
}
