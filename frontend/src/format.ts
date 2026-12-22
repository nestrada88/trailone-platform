// One display format per quantity, used everywhere in the interface.
// Elevation and short distances: 0.1 m. Distances from 1 km: 0.001 km (1 m). Coordinates:
// 6 decimals (about 0.1 m). Offsets compared with a tolerance: 0.001 m.
const one = new Intl.NumberFormat("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const three = new Intl.NumberFormat("en-US", { minimumFractionDigits: 3, maximumFractionDigits: 3 });

/** Rounds first, so a value that rounds to zero never prints as "-0.0". */
function fixed(format: Intl.NumberFormat, value: number, decimals: number): string {
  const scale = 10 ** decimals;
  const rounded = Math.round(value * scale) / scale;
  return format.format(rounded === 0 ? 0 : rounded);
}

export const fmtElevation = (metres: number) => `${fixed(one, metres, 1)} m`;

export const fmtDistance = (metres: number) =>
  Math.abs(metres) >= 1000 ? `${fixed(three, metres / 1000, 3)} km` : `${fixed(one, metres, 1)} m`;

export const fmtCoord = (lat: number, lon: number) => `${lat.toFixed(6)}, ${lon.toFixed(6)}`;

export const fmtOffset = (metres: number) => `${fixed(three, metres, 3)} m`;

/** UTC date and time; milliseconds only when the value has them. */
export function fmtTime(ms: number): string {
  const iso = new Date(ms).toISOString(); // YYYY-MM-DDTHH:MM:SS.mmmZ
  const fraction = iso.slice(19, 23);
  return `${iso.slice(0, 10)} ${iso.slice(11, 19)}${fraction === ".000" ? "" : fraction} UTC`;
}
