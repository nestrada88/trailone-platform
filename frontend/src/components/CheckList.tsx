import type { Check } from "../verify/checks";
import { summarize } from "../verify/checks";

const LABEL = { pass: "PASS", fail: "FAIL", na: "N/A" } as const;
const DATE = /(\d{4}-\d{2}-\d{2})/;

/** Browsers may wrap a date after a hyphen ("2026-01-" / "01"); keep each date on one line. */
export function KeepDates({ text }: { text: string }) {
  return <>{text.split(DATE).map((part, i) => (i % 2 ? <span key={i} className="nowrap">{part}</span> : part))}</>;
}
const COLUMNS = ["Check", "Result", "Expected (independent)", "Actual"] as const;

/**
 * A one-line summary that expands to the full table; it opens by itself when a check
 * fails, and failed checks are listed first. Cells carry their column name so that narrow
 * screens can show each row as a labelled card.
 */
export default function CheckList({ title, checks }: { title: string; checks: Check[] }) {
  const { passed, failed, na } = summarize(checks);
  const ordered = [...checks.filter(c => c.status === "fail"), ...checks.filter(c => c.status !== "fail")];
  return (
    <details className="check-list" open={failed > 0} aria-label={title}>
      <summary className={`check-summary ${failed ? "has-failures" : ""}`}>
        <span className="check-title">{title}</span>
        <span className="check-counts">{passed} passed · {failed} failed · {na} not applicable</span>
      </summary>
      <div className="check-table-wrap">
        <table className="check-table">
          <thead><tr>{COLUMNS.map(c => <th key={c} scope="col">{c}</th>)}</tr></thead>
          <tbody>
            {ordered.map(c => (
              <tr key={c.id} className={`check-${c.status}`}>
                <td data-label={COLUMNS[0]}><span className="check-id">{c.id}</span> {c.label}</td>
                <td data-label={COLUMNS[1]}><span className={`check-status status-${c.status}`}>{LABEL[c.status]}</span></td>
                <td data-label={COLUMNS[2]}><KeepDates text={c.expected} /></td>
                <td data-label={COLUMNS[3]}><KeepDates text={c.actual} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
