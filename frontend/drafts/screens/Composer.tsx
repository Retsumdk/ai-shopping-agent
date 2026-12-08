import { useState } from "react";
import type { Flow } from "../flow";

const EXAMPLE =
  `I need a black winter coat. I'm 5'3", usually size S/M, want something warm but not bulky, ` +
  `preferably wool, below the knee, under $200, and delivered to Washington, DC within one week.`;

export function Composer({ flow }: { flow: Flow }) {
  const [text, setText] = useState(flow.mission?.text ?? "");

  return (
    <section className="panel" aria-labelledby="composer-title">
      <h1 id="composer-title">What are you trying to buy?</h1>
      <p className="lede">
        Say it the way you would say it to a friend. The agent asks at most three questions, reads the shops, and shows
        its working.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void flow.start(text);
        }}
      >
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
          Include what it is for, your size or measurements, a budget and a deadline if they matter. Nothing is shared
          with a shop.
        </p>
        <div className="actions">
          <button className="primary" type="submit" disabled={flow.busy === "start"} aria-busy={flow.busy === "start"}>
            Research this
          </button>
          <button
            className="ghost"
            type="button"
            onClick={(event) => {
              setText(EXAMPLE);
              event.currentTarget.form?.querySelector<HTMLTextAreaElement>("#request")?.focus();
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
