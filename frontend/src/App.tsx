import { useCallback, useEffect, useRef, useState } from "react";
import { STEPS, useFlow } from "./flow";
import type { Evidence, OfferItem } from "./types";
import {
  ChoiceScreen,
  Composer,
  OverviewScreen,
  PassportScreen,
  QuestionsScreen,
  ResultsScreen,
} from "./screens";
import "./styles.css";

function Rail({ flow }: { flow: ReturnType<typeof useFlow> }) {
  return (
    <nav className="rail" aria-label="Mission progress">
      <ul className="steps" aria-label="Mission steps">
        {STEPS.map(([key, label]) => {
          const reached = flow.reached(key);
          return (
            <li key={key}>
              <button
                type="button"
                aria-current={flow.stage === key ? "step" : undefined}
                disabled={!reached}
                onClick={() => flow.go(key)}
              >
                {label}
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/** The evidence drawer: a native dialog, so Escape and focus trapping are the browser's job. */
function Drawer({
  item,
  load,
  onClose,
}: {
  item: OfferItem | null;
  load: (recordId: string) => Promise<Evidence>;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [body, setBody] = useState<Evidence | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (!item) return;
    setBody(null);
    setProblem(null);
    const element = dialog.current;
    if (element && !element.open) {
      if (typeof element.showModal === "function") element.showModal();
      else element.setAttribute("open", "");
    }
    let live = true;
    load(item.record_id)
      .then((record) => {
        if (live) setBody(record);
      })
      .catch((error: unknown) => {
        if (live) setProblem(error instanceof Error ? error.message : "The record could not be read.");
      });
    return () => {
      live = false;
    };
  }, [item, load]);

  const close = useCallback(() => {
    dialog.current?.close();
    onClose();
  }, [onClose]);

  return (
    <dialog id="drawer" className="drawer" aria-labelledby="drawer-title" ref={dialog} onClose={onClose}>
      <div className="drawer-head">
        <h2 id="drawer-title">Evidence behind this option</h2>
        <button type="button" className="ghost" onClick={close}>
          Close
        </button>
      </div>
      <div id="drawer-body">
        {problem ? (
          <p className="error">{problem}</p>
        ) : !body ? (
          <p>Reading the record…</p>
        ) : (
          <>
            <p>
              <strong>{body.title}</strong> — {body.source_id}
            </p>
            <h3>Facts as the shop stated them</h3>
            {(body.claims ?? []).length ? (
              <ul>
                {(body.claims ?? []).map((claim) => (
                  <li key={claim.attribute}>
                    <strong>{claim.attribute}</strong>: {claim.value}
                    {claim.unit ? ` ${claim.unit}` : ""} <span className="badge">{claim.evidence_class}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p>The listing made no claims this agent could quote.</p>
            )}
            <h3>How current it is</h3>
            <ul>
              {Object.entries(body.freshness ?? {}).map(([field, row]) => (
                <li key={field}>
                  <strong>{field}</strong>: {row.label}. {row.sentence}
                </li>
              ))}
            </ul>
            <h3>Rules this option was judged against</h3>
            {(body.verdict?.criteria ?? []).length ? (
              <ul>
                {(body.verdict?.criteria ?? []).map((row) => (
                  <li key={`${row.rule}-${row.compliance}`}>
                    {row.rule} — {row.compliance}: {row.reason}
                  </li>
                ))}
              </ul>
            ) : (
              <p>No rule was attached to this option.</p>
            )}
          </>
        )}
      </div>
    </dialog>
  );
}

export default function App() {
  const flow = useFlow();
  const [evidence, setEvidence] = useState<OfferItem | null>(null);

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, [flow.stage]);

  const screen = () => {
    switch (flow.stage) {
      case "questions":
        return <QuestionsScreen flow={flow} />;
      case "overview":
        return <OverviewScreen flow={flow} />;
      case "results":
        return <ResultsScreen flow={flow} onEvidence={setEvidence} />;
      case "choice":
        return <ChoiceScreen flow={flow} />;
      case "passport":
        return <PassportScreen flow={flow} />;
      default:
        return <Composer flow={flow} />;
    }
  };

  return (
    <>
      <a className="skip" href="#main">
        Skip to the main content
      </a>
      <p id="live" className="sr-only" role="status" aria-live="polite">
        {flow.announcement.text}
      </p>
      {flow.error ? (
        <div className="error" role="alert">
          <strong>That did not work. </strong>
          {flow.error.message}
          {flow.error.hint ? <p className="small">{flow.error.hint}</p> : null}
        </div>
      ) : null}
      <Rail flow={flow} />
      <main id="main" tabIndex={-1}>
        {screen()}
      </main>
      <Drawer item={evidence} load={flow.evidence} onClose={() => setEvidence(null)} />
    </>
  );
}
