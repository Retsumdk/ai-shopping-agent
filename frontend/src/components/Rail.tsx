import { STEPS, type Flow, type Stage } from "../flow";

export function Rail({ flow }: { flow: Flow }) {
  return (
    <nav className="rail" aria-label="Mission progress">
      <ul className="steps" aria-label="Mission steps">
        {STEPS.map(([key, label]: readonly [Stage, string]) => (
          <li key={key}>
            <button
              type="button"
              aria-current={flow.stage === key ? "step" : undefined}
              disabled={!flow.reached(key)}
              onClick={() => flow.go(key)}
            >
              {label}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
