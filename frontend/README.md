# the shopping agent — client

React 18 + TypeScript, built with Vite. The state machine is `src/flow.ts`; every network call goes
through it, and nothing else in the app talks to the server.

## Run it

    npm install
    npm run dev        # http://localhost:5173, /api proxied to the FastAPI app on :8000
    npm test           # vitest: the state machine against a fake /api/v1, and one file per screen

`npm run build` writes a static bundle to `dist/`. `npm run build:static` writes the same bundle into
`backend/shopping_agent/static`, which is the directory the server mounts at `/` — that switch replaces
the client the app serves, so it is a deliberate step, not a build side effect.

## Shape

- `src/flow.ts` — one hook, `useFlow()`: composer → questions → market → options → choice, plus the
  passport and the evidence drawer. Every verb returns the screen to the right stage and announces it.
- `src/api.ts` — one typed door: `api`, `post`, `put`, `patch`, `remove`; a failure carries the server's
  `{error:{code,message,hint}}` as an `ApiError`, so a screen never invents its own wording.
- `src/screens.tsx` — one component per stage. `src/App.tsx` — rail, live region, error banner, drawer.
- `src/types.ts` — the API's shapes, read off the running server.
- `drafts/screens/` — an earlier partial split, kept for reference, not imported and not compiled.
