import { useState } from "react";
import type { Answer } from "../types";
import type { Flow } from "../flow";

type Draft = Record<string, { value: string; notSure: boolean; decide: boolean }>;

export function Questions({ flow }: { flow: Flow }) {
  const questions = flow.mission?.questions ?? [];
  const [draft, setDraft] = useState<Draft>({});

  const field = (id: string) => draft[id] ?? { value: "", notSure: false, decide: false };
  const update = (id: string, patch: Partial<ReturnType<typeof field>>) =>
    setDraft((current) => ({ ...current, [id]: { ...field(id), ...patch } }));

  const answers: Answer[] = [];
  for (const question of questions) {
    const state = field(question.id);
    if ((question.options ?? []).length) {
      if (!state.value) continue;
      if (state.value === "__not_sure") answers.push({ question_id: question.id, kind: "not_sure" });
      else if (state.value === "__decide") answers.push({ question_id: question.id, kind: "decide_for_me" });
      else answers.push({ question_id: question.id, kind: "answer", value: state.value });
    } else if (state.decide) {
      answers.push({ question_id: question.id, kind: "decide_for_me" });
    } else if (state.notSure) {
      answers.push({ question_id: question.id, kind: "not_sure" });
    } else if (state.value.trim()) {
      answers.push({ question_id: question.id, kind: "answer", value: state.value.trim() });
    }
  }

  return (
    <section className="panel" aria-labelledby="questions-title">
      <h1 id="questions-title">A few things the request did not say</h1>
      <p className="lede">
        Only the answers that can change the result are asked. Answer, say you are not sure, or let the agent decide and
        it will label the default.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void flow.answer(answers);
        }}
      >
        {questions.map((question, index) => {
          const id = `q-${index}`;
          const state = field(question.id);
          return (
            <div className="question" key={question.id}>
              <label htmlFor={id}>{question.prompt}</label>
              <p className="why">{question.why}</p>
              {(question.options ?? []).length ? (
                <select id={id} name={id} value={state.value} onChange={(event) => update(question.id, { value: event.target.value })}>
                  <option value="">Choose an answer</option>
                  {(question.options ?? []).map((option) => (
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
                    value={state.value}
                    onChange={(event) => update(question.id, { value: event.target.value })}
                  />
                  <div className="options">
                    <label className="small">
                      <input
                        type="checkbox"
                        name={`${id}-notsure`}
                        checked={state.notSure}
                        onChange={(event) => update(question.id, { notSure: event.target.checked, decide: false })}
                      />{" "}
                      I am not sure
                    </label>
                    <label className="small">
                      <input
                        type="checkbox"
                        name={`${id}-decide`}
                        checked={state.decide}
                        onChange={(event) => update(question.id, { decide: event.target.checked, notSure: false })}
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
          <button
            className="primary"
            type="submit"
            disabled={flow.busy === "answers"}
            aria-busy={flow.busy === "answers"}
          >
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
