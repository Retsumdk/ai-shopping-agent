import { useState } from "react";
import { money } from "../components/money";
import type { Flow } from "../flow";
import type { OfferItem, Results as ResultsPayload } from "../types";

const REORDERS: [string, string][] = [
  ["sooner", "Arrives sooner"],
  ["quality", "Better quality"],
  ["fit", "Better fit"],
  ["brands", "Different brands"],
];

const PRIORITIES: [string, string][] = [
  ["cost", "price"],
  ["delivery", "delivery"],
  ["quality", "quality"],
  ["fit", "fit"],
  ["material", "material"],
  ["returns", "returns"],
];

function Badge({ item }: { item: OfferItem }) {
  if (item.outcome !== "compliant") return <span className="badge bad">Breaks a rule</span>;
  if ((item.verdict.unknown_fields ?? []).length)
    return <span className="badge warn">Unverified — a fact is unstated</span>;
  return <span className="badge ok">Verified against the listing</span>;
}

function OptionCard({ item, flow }: { item: OfferItem; flow: Flow }) {
  return (
    <article className="card" aria-labelledby={`card-${item.record_id}`}>
      <div>
        <Badge item={item} /> <span className="badge">{item.source_id}</span>
      </div>
      <h3 id={`card-${item.record_id}`}>{item.title}</h3>
      <p className="price">
        {money(item.price?.amount, item.price?.currency)}
        <small>{item.delivered?.incomplete ? " · + unknown tax/shipping" : ` · ${item.delivered?.label || ""}`}</small>
      </p>
      <p className="meta">
        {[item.brand, item.size ? `size ${item.size}` : null, item.colour].filter(Boolean).join(" · ")}
      </p>
      <p className="why">{item.verdict.sentence}</p>
      <div className="actions">
        <button className="secondary" type="button" onClick={() => void flow.evidenceFor(item.record_id)}>
          Why this one?
        </button>
      </div>
    </article>
  );
}

function Comparison({ rows }: { rows: NonNullable<ResultsPayload["comparison"]> }) {
  return (
    <div className="table-wrap">
      <table>
        <caption>Side by side, on your priorities</caption>
        <thead>
          <tr>
            <th scope="col">Option</th>
            <th scope="col">Price</th>
            <th scope="col">Delivered</th>
            <th scope="col">Size</th>
            <th scope="col">Returns</th>
            <th scope="col">Unstated</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.record_id ?? row.title}>
              <th scope="row">{row.title}</th>
              <td>{money(row.price, row.currency)}</td>
              <td>{row.delivered_total ? money(row.delivered_total, row.currency) : row.delivered_label}</td>
              <td>{row.size || "—"}</td>
              <td>{row.returns || "not stated"}</td>
              <td>{(row.unknown_fields ?? []).join(", ") || "none"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Results({ flow }: { flow: Flow }) {
  const results = flow.results;
  const [priority, setPriority] = useState("cost");
  if (!results) return null;

  return (
    <section className="panel" aria-labelledby="options-title">
      <h1 id="options-title">Options that survived your rules</h1>
      <p className="lede">
        {`${results.searched} listings read, ${results.shortlisted} kept for a closer look, ${results.compliant} meet every rule you set.`}
      </p>

      {results.coverage?.reduced ? <p className="note warn">{results.coverage.note}</p> : null}

      {(results.items ?? []).length ? (
        <div className="order-tools">
          <div className="actions" role="group" aria-label="Other ways to order the options">
            {results.action ? (
              <button className="chip" type="button" onClick={() => void flow.order("top10")}>
                Original order
              </button>
            ) : null}
            {REORDERS.map(([type, label]) => (
              <button className="chip" type="button" key={type} onClick={() => void flow.order(type)}>
                {label}
              </button>
            ))}
            <span className="inline-control">
              <select
                id="rerank-by"
                aria-label="Priority to re-rank by"
                value={priority}
                onChange={(event) => setPriority(event.target.value)}
              >
                {PRIORITIES.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
              <button className="chip" type="button" onClick={() => void flow.order("rerank", { prioritise: priority })}>
                Re-rank
              </button>
            </span>
          </div>
          {results.action?.note ? <p className="note">{results.action.note}</p> : null}
        </div>
      ) : null}

      <div className="cards">
        {(results.items ?? []).length ? (
          (results.items ?? []).map((item) => <OptionCard key={item.record_id} item={item} flow={flow} />)
        ) : (
          <p>No option survived the rules. Widen one rule at a time — the next screen says which.</p>
        )}
      </div>

      {(results.comparison ?? []).length ? <Comparison rows={results.comparison ?? []} /> : null}

      <div className="actions">
        <button className="primary" type="button" onClick={() => void flow.choose()} disabled={flow.busy === "choose"}>
          Choose for me
        </button>
        <button className="ghost" type="button" onClick={() => flow.go("composer")}>
          Start again
        </button>
      </div>
    </section>
  );
}
