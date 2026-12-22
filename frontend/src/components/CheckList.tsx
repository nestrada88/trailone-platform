import type { Check } from "../verify/checks";
import { summarize } from "../verify/checks";

const LABEL = { pass: "PASS", fail: "FAIL", na: "N/A" } as const;

export default function CheckList({ title, checks }: { title: string; checks: Check[] }) {
  const { passed, failed, na } = summarize(checks);
  return (
    <section className="check-list" aria-label={title}>
      <h3 className="section-title">{title}</h3>
      <p className={`check-summary ${failed ? "has-failures" : ""}`}>
        {passed} passed · {failed} failed · {na} not applicable
      </p>
      <div className="table-scroll">
        <table className="check-table">
          <thead><tr><th scope="col">Check</th><th scope="col">Result</th><th scope="col">Expected (independent)</th><th scope="col">Actual</th></tr></thead>
          <tbody>
            {[...checks.filter(c => c.status === "fail"), ...checks.filter(c => c.status !== "fail")].map(c => (
              <tr key={c.id} className={`check-${c.status}`}>
                <td><span className="check-id">{c.id}</span> {c.label}</td>
                <td><span className={`check-status status-${c.status}`}>{LABEL[c.status]}</span></td>
                <td>{c.expected}</td>
                <td>{c.actual}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
