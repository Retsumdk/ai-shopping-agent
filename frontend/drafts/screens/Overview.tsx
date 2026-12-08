import { useState } from "react";
import { money } from "../components/money";
import type { Flow } from "../flow";

const FIELDS: { field: string; label: string; type: string; placeholder: string }[] = [
  { field: "price", label: "Budget (total, in the shop's currency)", type: "number", placeholder: "250" },
  { field: "size", label: "Size", type: "text", placeholder: "M" },
  { field: "material", label: "Material", type: "text", placeholder: "wool" },
  { field: "delivery_date", label: "Delivered by", type: "date", placeholder: "" },
];

export function Overview({ flow }: { flow: Flow }) {
  const overview = flow.overview;
  const [changes, setChanges] = useState<Record<string, string>>({});
  if (!overview) return null;

  const primary = overview.prices?.[0];
  const missing = [...(overview.missing ?? [])].sort((a, b) => b.rate - a.rate)[0];

  return (
    <section className="panel" aria-labelledby="market-title">
      <h1 id="market-title">The market, before any recommendation</h1>
      <p className="lede">{overview.label}</p>

      <div className="grid">
        {[
          [String(overview.variants), "distinct options"],
          [String(overview.sources), "shops answered"],
          [String(overview.brands), "brands"],
          [String(overview.duplicates), "duplicate listings collapsed"],
        ].map(([figure, what]) => (
          <div className="stat" key={what}>
            <span className="figure">{figure}</span>
            <span className="what">{what}</span>
          </div>
        ))}
      </div>

      {primary ? (
        <>
          <h2>What the sample costs</h2>
          <p>
            {`${money(primary.median, primary.currency)} median, ${money(primary.lowest, primary.currency)} to ${money(
              primary.highest,
              primary.currency,
            )} across ${primary.variants} options.`}
          </p>
        </>
      ) : null}

      {missing && missing.rate > 0 ? (
        <p className="note">
          <strong>What the listings leave out: </strong>
          {missing.label}
        </p>
      ) : null}

      {(overview.tradeoffs ?? []).length ? (
        <>
          <h2>What each rule costs you</h2>
          <ul>
            {(overview.tradeoffs ?? []).map((row) => (
              <li key={row.label}>{row.label}</li>
            ))}
          </ul>
        </>
      ) : null}

      {overview.coverage?.note ? (
        <p className={overview.coverage.reduced ? "note warn" : "note"}>{overview.coverage.note}</p>
      ) : null}

      {!overview.sufficient && overview.refusal ? <p className="note warn">{overview.refusal}</p> : null}

      <div className="actions">
        <button className="primary" type="button" onClick={() => flow.go("results")}>
          See the options
        </button>
      </div>

      <form
        className="refine"
        onSubmit={(event) => {
          event.preventDefault();
          void flow.refine(
            Object.entries(changes)
              .map(([field, value]) => ({ field, value: value.trim() }))
              .filter((change) => change.value),
          );
        }}
      >
        <h2>Change a requirement</h2>
        <p className="small">
          The market you just read came from your rules. Change one here and the shops are read again from that rule
          forward — the old view is kept as an earlier requirement version, never overwritten.
        </p>
        {FIELDS.map((row) => (
          <div className="question" key={row.field}>
            <label htmlFor={`refine-${row.field}`}>{row.label}</label>
            <input
              id={`refine-${row.field}`}
              name={row.field}
              type={row.type}
              placeholder={row.placeholder}
              autoComplete="off"
              value={changes[row.field] ?? ""}
              onChange={(event) => setChanges((current) => ({ ...current, [row.field]: event.target.value }))}
            />
          </div>
        ))}
        <h2>Your rules so far</h2>
        <ul className="reasons">
          {(flow.mission?.criteria ?? []).map((rule) => (
            <li key={`${rule.rule}-${rule.priority}`}>{`${rule.rule} — ${rule.priority}`}</li>
          ))}
        </ul>
        <div className="actions">
          <button className="primary" type="submit" disabled={flow.busy === "refine"} aria-busy={flow.busy === "refine"}>
            Update the market
          </button>
          <button className="ghost" type="button" onClick={() => flow.go("composer")}>
            Change the request instead
          </button>
          <button className="ghost" type="button" onClick={() => flow.go("passport")}>
            Your passport
          </button>
        </div>
      </form>
    </section>
  );
}
