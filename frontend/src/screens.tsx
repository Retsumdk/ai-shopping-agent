import { FormEvent, useEffect, useState } from "react";
import type { Flow } from "./flow";
import type { Answer, Money, OfferItem, PassportFact } from "./types";

export const EXAMPLE =
  `I need a black winter coat. I'm 5'3", usually size S/M, want something warm but not bulky, preferably wool, below the knee, under $200, and delivered to Washington, DC within one week.`;

const money = (amount: Money | undefined, currency?: string | null) =>
  amount === null || amount === undefined || amount === "" ? "—" : `${currency || ""} ${amount}`.trim();

/* --- 1. the request ------------------------------------------------------------------ */

export function Composer({ flow }: { flow: Flow }) {
  const [text, setText] = useState(flow.mission?.text ?? "");

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void flow.start(text);
  };

  return (
    <section className="panel" aria-labelledby="composer-title">
      <h1 id="composer-title">What are you trying to buy?</h1>
      <p className="lede">
        Say it the way you would say it to a friend. The agent asks at most three questions, reads the shops, and
        shows its working.
      </p>
      <form onSubmit={submit}>
        <label htmlFor="request">Your request</label>
        <textarea
          id="request"
          name="request"
          rows={4}
          maxLength={600}
          aria-describedby="request-hint"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <p id="request-hint" className="small">
          Include what it is for, your size or measurements, a budget and a deadline if they matter. Nothing is
          shared with a shop.
        </p>
        <div className="actions">
          <button className="primary" type="submit" disabled={flow.busy === "start"} aria-busy={flow.busy === "start"}>
            Research this
          </button>
          <button
            className="ghost"
            type="button"
            onClick={() => {
              setText(EXAMPLE);
              document.getElementById("request")?.focus();
            }}
          >
            Use the example from the brief
          </button>
        </div>
        <p className="small">
          Your shopping passport (sizes, brands you avoid) is used only with your consent.{" "}
          <button className="linkish" type="button" onClick={() => flow.go("passport")}>
            Open your passport
          </button>{" "}
          to see, export or delete it.
        </p>
      </form>
    </section>
  );
}

/* --- 2. the questions ---------------------------------------------------------------- */

type Draft = { choice: string; text: string; notSure: boolean; decide: boolean };

export function QuestionsScreen({ flow }: { flow: Flow }) {
  const questions = flow.mission?.questions ?? [];
  const [drafts, setDrafts] = useState<Draft[]>(() =>
    questions.map(() => ({ choice: "", text: "", notSure: false, decide: false })),
  );

  const update = (index: number, patch: Partial<Draft>) =>
    setDrafts((current) => current.map((draft, at) => (at === index ? { ...draft, ...patch } : draft)));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const answers: Answer[] = [];
    questions.forEach((question, index) => {
      const draft = drafts[index];
      if (!draft) return;
      if (question.options?.length) {
        if (!draft.choice) return;
        if (draft.choice === "__not_sure") answers.push({ question_id: question.id, kind: "not_sure" });
        else if (draft.choice === "__decide") answers.push({ question_id: question.id, kind: "decide_for_me" });
        else answers.push({ question_id: question.id, kind: "answer", value: draft.choice });
      } else if (draft.decide) {
        answers.push({ question_id: question.id, kind: "decide_for_me" });
      } else if (draft.notSure) {
        answers.push({ question_id: question.id, kind: "not_sure" });
      } else if (draft.text.trim()) {
        answers.push({ question_id: question.id, kind: "answer", value: draft.text.trim() });
      }
    });
    void flow.answer(answers);
  };

  return (
    <section className="panel" aria-labelledby="questions-title">
      <h1 id="questions-title">A few things the request did not say</h1>
      <p className="lede">
        Only the answers that can change the result are asked. Answer, say you are not sure, or let the agent decide
        and it will label the default.
      </p>
      <form onSubmit={submit}>
        {questions.map((question, index) => {
          const id = `q-${index}`;
          const draft = drafts[index] ?? { choice: "", text: "", notSure: false, decide: false };
          return (
            <div className="question" key={question.id}>
              <label htmlFor={id}>{question.prompt}</label>
              <p className="why">{question.why}</p>
              {question.options?.length ? (
                <select
                  id={id}
                  name={id}
                  value={draft.choice}
                  onChange={(event) => update(index, { choice: event.target.value })}
                >
                  <option value="">Choose an answer</option>
                  {question.options.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                  <option value="__not_sure">I am not sure</option>
                  <option value="__decide">Decide for me</option>
                </select>
              ) : (
                <>
                  <input
                    type="text"
                    id={id}
                    name={id}
                    autoComplete="off"
                    value={draft.text}
                    onChange={(event) => update(index, { text: event.target.value })}
                  />
                  <div className="options">
                    <label className="small">
                      <input
                        type="checkbox"
                        name={`${id}-notsure`}
                        checked={draft.notSure}
                        onChange={(event) => update(index, { notSure: event.target.checked })}
                      />{" "}
                      I am not sure
                    </label>
                    <label className="small">
                      <input
                        type="checkbox"
                        name={`${id}-decide`}
                        checked={draft.decide}
                        onChange={(event) => update(index, { decide: event.target.checked })}
                      />{" "}
                      Decide for me
                    </label>
                  </div>
                </>
              )}
            </div>
          );
        })}
        <div className="actions">
          <button className="primary" type="submit" disabled={flow.busy === "answers"} aria-busy={flow.busy === "answers"}>
            Continue to the shops
          </button>
          <button className="ghost" type="button" onClick={() => flow.go("composer")}>
            Edit the request
          </button>
        </div>
      </form>
    </section>
  );
}

/* --- 3. the market ------------------------------------------------------------------- */

const REFINE_FIELDS: [string, string, string, string][] = [
  ["price", "Budget (total, in the shop's currency)", "number", "250"],
  ["size", "Size", "text", "M"],
  ["material", "Material", "text", "wool"],
  ["delivery_date", "Delivered by", "date", ""],
];

export function OverviewScreen({ flow }: { flow: Flow }) {
  const overview = flow.overview;
  const [changes, setChanges] = useState<Record<string, string>>({});
  if (!overview) return null;

  const primary = overview.prices?.[0];
  const worst = overview.missing?.length
    ? [...overview.missing].sort((a, b) => b.rate - a.rate)[0]
    : undefined;

  const submitRefine = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const filled = REFINE_FIELDS.filter(([field]) => (changes[field] ?? "").trim()).map(([field]) => ({
      field,
      value: (changes[field] ?? "").trim(),
    }));
    void flow.refine(filled);
  };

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
            {money(primary.median, primary.currency)} median, {money(primary.lowest, primary.currency)} to{" "}
            {money(primary.highest, primary.currency)} across {primary.variants} options.
          </p>
        </>
      ) : null}

      {worst && worst.rate > 0 ? (
        <p className="note">
          <strong>What the listings leave out: </strong>
          {worst.label}
        </p>
      ) : null}

      {overview.tradeoffs?.length ? (
        <>
          <h2>What each rule costs you</h2>
          <ul>
            {overview.tradeoffs.map((row) => (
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

      <form className="refine" onSubmit={submitRefine}>
        <h2>Change a requirement</h2>
        <p className="small">
          The market you just read came from your rules. Change one here and the shops are read again from that rule
          forward — the old view is kept as an earlier requirement version, never overwritten.
        </p>
        {REFINE_FIELDS.map(([field, label, type, placeholder]) => (
          <div className="question" key={field}>
            <label htmlFor={`refine-${field}`}>{label}</label>
            <input
              id={`refine-${field}`}
              name={field}
              type={type}
              placeholder={placeholder}
              autoComplete="off"
              value={changes[field] ?? ""}
              onChange={(event) => setChanges((current) => ({ ...current, [field]: event.target.value }))}
            />
          </div>
        ))}
        <h2>Your rules so far</h2>
        <ul className="reasons">
          {(flow.mission?.criteria ?? []).map((rule) => (
            <li key={`${rule.rule}-${rule.priority}`}>
              {rule.rule} — {rule.priority}
            </li>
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

/* --- 4. the options ------------------------------------------------------------------ */

function Badge({ item }: { item: OfferItem }) {
  if (item.outcome !== "compliant") return <span className="badge bad">Breaks a rule</span>;
  if ((item.verdict.unknown_fields ?? []).length)
    return <span className="badge warn">Unverified — a fact is unstated</span>;
  return <span className="badge ok">Verified against the listing</span>;
}

const RERANK_OPTIONS = ["cost", "delivery", "quality", "fit", "material", "returns"];

export function ResultsScreen({ flow, onEvidence }: { flow: Flow; onEvidence: (item: OfferItem) => void }) {
  const results = flow.results;
  const [priority, setPriority] = useState("cost");
  if (!results) return null;
  const items = results.items ?? [];

  return (
    <section className="panel" aria-labelledby="options-title">
      <h1 id="options-title">Options that survived your rules</h1>
      <p className="lede">
        {results.searched} listings read, {results.shortlisted} kept for a closer look, {results.compliant} meet every
        rule you set.
      </p>
      {results.coverage?.reduced ? <p className="note warn">{results.coverage.note}</p> : null}

      {items.length ? (
        <div className="order-tools">
          <div className="actions" role="group" aria-label="Other ways to order the options">
            {results.action ? (
              <button className="chip" type="button" onClick={() => void flow.order("top10")}>
                Original order
              </button>
            ) : null}
            <button className="chip" type="button" onClick={() => void flow.order("sooner")}>
              Arrives sooner
            </button>
            <button className="chip" type="button" onClick={() => void flow.order("quality")}>
              Better quality
            </button>
            <button className="chip" type="button" onClick={() => void flow.order("fit")}>
              Better fit
            </button>
            <button className="chip" type="button" onClick={() => void flow.order("brands")}>
              Different brands
            </button>
            <span className="inline-control">
              <select
                id="rerank-by"
                aria-label="Priority to re-rank by"
                value={priority}
                onChange={(event) => setPriority(event.target.value)}
              >
                {RERANK_OPTIONS.map((value) => (
                  <option key={value} value={value}>
                    {value === "cost" ? "price" : value}
                  </option>
                ))}
              </select>
              <button
                className="chip"
                type="button"
                onClick={() => void flow.order("rerank", { prioritise: priority })}
              >
                Re-rank
              </button>
            </span>
          </div>
          {results.action?.note ? <p className="note">{results.action.note}</p> : null}
        </div>
      ) : null}

      <div className="cards">
        {items.length ? (
          items.map((item) => (
            <article className="card" aria-labelledby={`card-${item.record_id}`} key={item.record_id}>
              <div>
                <Badge item={item} /> <span className="badge">{item.source_id}</span>
              </div>
              <h3 id={`card-${item.record_id}`}>{item.title}</h3>
              <p className="price">
                {money(item.price?.amount, item.price?.currency)}
                <small>
                  {item.delivered?.incomplete ? " · + unknown tax/shipping" : ` · ${item.delivered?.label || ""}`}
                </small>
              </p>
              <p className="meta">
                {[item.brand, item.size ? `size ${item.size}` : null, item.colour].filter(Boolean).join(" · ")}
              </p>
              <p className="why">{item.verdict.sentence}</p>
              <div className="actions">
                <button className="secondary" type="button" onClick={() => onEvidence(item)}>
                  Why this one?
                </button>
              </div>
            </article>
          ))
        ) : (
          <p>No option survived the rules. Widen one rule at a time — the next screen says which.</p>
        )}
      </div>

      {results.comparison?.length ? (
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
              {results.comparison.map((row) => (
                <tr key={row.title}>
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
      ) : null}

      <div className="actions">
        <button className="primary" type="button" disabled={flow.busy === "choose"} onClick={() => void flow.choose()}>
          Choose for me
        </button>
        <button className="ghost" type="button" onClick={() => flow.go("composer")}>
          Start again
        </button>
      </div>
    </section>
  );
}

/* --- 5. the choice ------------------------------------------------------------------- */

export function ChoiceScreen({ flow }: { flow: Flow }) {
  const payload = flow.choice;
  const choice = payload?.choice;

  if (!choice) {
    return (
      <section className="panel" aria-labelledby="choice-title">
        <h1 id="choice-title">Nothing met every rule — here is the honest way back</h1>
        <p className="lede">{payload?.no_result?.sentence || "No option was compliant."}</p>
        <ul>
          {(payload?.no_result?.relaxations ?? []).map((row) => (
            <li key={row.description}>
              {row.description} — would re-admit {row.would_admit}
            </li>
          ))}
        </ul>
        <div className="actions">
          <button className="primary" type="button" onClick={() => flow.go("composer")}>
            Change the request
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="panel" aria-labelledby="choice-title">
      <h1 id="choice-title">One choice, and what it costs you</h1>
      <p className="lede">{choice.sentence}</p>
      <article className="card pick" aria-labelledby="pick-title">
        <h2 id="pick-title">{choice.title}</h2>
        <p className="meta">{choice.label} · chosen for you</p>
        <h3>Why it won</h3>
        <ul className="reasons">
          {(choice.reasons ?? []).map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
        <h3>What you give up</h3>
        <p>{choice.trade_off}</p>
        <p className="note">{choice.uncertainty}</p>
        {choice.alternatives?.length ? (
          <>
            <h3>Closest alternatives, and why they lost</h3>
            <ul className="reasons">
              {choice.alternatives.map((alt) => (
                <li key={alt.record_id}>
                  {alt.title || alt.record_id} — {alt.why_not}
                </li>
              ))}
            </ul>
          </>
        ) : null}
        <div className="actions">
          <button
            className="primary"
            type="button"
            disabled={flow.busy === "handoff"}
            onClick={() => void flow.goToShop(choice.record_id)}
          >
            Take me to the shop
          </button>
          <button className="ghost" type="button" onClick={() => flow.go("results")}>
            Back to the options
          </button>
        </div>
      </article>

      {flow.handoff ? (
        <section className="panel" aria-labelledby="handoff-title">
          <h2 id="handoff-title" tabIndex={-1}>
            Before you go to the shop
          </h2>
          <p>
            <strong>{flow.handoff.refresh.label}</strong> — {flow.handoff.refresh.sentence}
          </p>
          {(flow.handoff.warnings ?? []).map((warning) => (
            <p className="note warn" key={warning}>
              {warning}
            </p>
          ))}
          <p className="small">
            The retailer's page and terms are the record, not this summary. Prices, tax and delivery are confirmed at
            checkout.
          </p>
          <div className="actions">
            <a className="primary" href={flow.handoff.url} target="_blank" rel="noopener noreferrer">
              Open the listing at the shop
            </a>
          </div>
        </section>
      ) : null}
    </section>
  );
}

/* --- 6. the shopping passport -------------------------------------------------------- */

const FACT_TYPES: [string, string][] = [
  ["measurement", "A measurement"],
  ["size", "Your size"],
  ["brand_avoid", "A brand to avoid"],
  ["budget", "A usual budget"],
];

export function PassportScreen({ flow }: { flow: Flow }) {
  const [type, setType] = useState("measurement");
  const [value, setValue] = useState("");
  const [unit, setUnit] = useState("");
  const [consent, setConsent] = useState(false);

  useEffect(() => {
    if (!flow.passport) void flow.loadPassport();
  }, [flow]);

  const passport = flow.passport;

  const save = (event: FormEvent) => {
    event.preventDefault();
    void flow.saveFact({ type, value, unit, consent });
  };

  const erase = () => {
    if (window.confirm("Delete every saved fact and every copy of it? This cannot be undone.")) {
      void flow.erasePassport();
    }
  };

  return (
    <section className="panel" aria-labelledby="passport-title">
      <h1 id="passport-title">Your shopping passport</h1>
      <p className="lede">
        Sizes, measurements and brands you avoid. Nothing here is used for a search without your permission, and you
        can take all of it back.
      </p>

      {!passport ? (
        <p className="note">Reading your passport…</p>
      ) : (
        <>
          <p className={passport.scopes.length ? "small" : "note"}>
            {passport.scopes.length
              ? `You have given permission for: ${passport.scopes.join(", ")}.`
              : "No permission given yet — nothing can be stored or used until you allow it."}
          </p>

          {passport.facts.length ? (
            <>
              <h2>What is stored</h2>
              <ul className="reasons">
                {passport.facts.map((fact: PassportFact) => {
                  const usable = (passport.usable_for_shopping ?? []).includes(fact.id);
                  return (
                    <li key={fact.id}>
                      {fact.type.replace(/_/g, " ")}: {fact.value}
                      {fact.unit ? ` ${fact.unit}` : ""} —{" "}
                      {usable ? "may be used for a search" : "stored, not used (no live permission)"}
                    </li>
                  );
                })}
              </ul>
            </>
          ) : (
            <p className="small">Nothing is stored yet.</p>
          )}

          {passport.derived_copies?.length ? (
            <>
              <h2>Where it has been used</h2>
              <ul className="reasons">
                {passport.derived_copies.map((copy) => (
                  <li key={copy.kind}>
                    Used in {copy.kind.replace(/_/g, " ")} ({copy.fact_ids.length} fact
                    {copy.fact_ids.length === 1 ? "" : "s"}) — deleting removes this too
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </>
      )}

      <form className="passport" onSubmit={save}>
        <h2>Add a fact</h2>
        <div className="question">
          <label htmlFor="passport-type">What kind of fact</label>
          <select id="passport-type" name="type" value={type} onChange={(event) => setType(event.target.value)}>
            {FACT_TYPES.map(([key, label]) => (
              <option value={key} key={key}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="question">
          <label htmlFor="passport-value">The fact itself</label>
          <input
            id="passport-value"
            name="value"
            type="text"
            autoComplete="off"
            placeholder="chest 92 / M / Acme"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
        </div>
        <div className="question">
          <label htmlFor="passport-unit">Unit (optional)</label>
          <input
            id="passport-unit"
            name="unit"
            type="text"
            autoComplete="off"
            placeholder="cm"
            value={unit}
            onChange={(event) => setUnit(event.target.value)}
          />
        </div>
        <label className="small">
          <input type="checkbox" name="consent" checked={consent} onChange={(event) => setConsent(event.target.checked)} />{" "}
          I allow this app to store this fact and use it for searches.
        </label>
        <div className="actions">
          <button className="primary" type="submit" disabled={flow.busy === "passport"}>
            Save the fact
          </button>
        </div>
      </form>

      <div className="actions">
        <button className="ghost" type="button" onClick={() => void flow.downloadPassport()}>
          Export everything
        </button>
        <button className="ghost" type="button" onClick={() => void flow.revokePassport()}>
          Stop using it for searches
        </button>
        <button className="ghost" type="button" onClick={erase}>
          Delete everything
        </button>
        <button className="ghost" type="button" onClick={() => flow.go(flow.mission ? "overview" : "composer")}>
          Back
        </button>
      </div>
    </section>
  );
}
