/** The mission state machine, driven against a fake /api/v1 that answers like the server does.
 * Every call the hook makes is recorded, so a screen cannot quietly skip the network.
 */

import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useFlow } from "../flow";
import type { Mission, OfferItem, Overview, Results } from "../types";

const MISSION: Mission = {
  mission_id: "m-1",
  text: "a black winter coat under 200 dollars, needed within a week",
  stage: "clarify",
  criteria: [],
  questions: [{ id: "q-size", prompt: "What size do you usually wear?", why: "Size decides which offers survive." }],
  requirement_version: 1,
};

const SOLVED: Mission = { ...MISSION, questions: [], requirement_version: 2 };

const OVERVIEW: Overview = {
  label: "Ten listings from three shops.",
  variants: 7,
  offers: 10,
  duplicates: 3,
  sources: 3,
  brands: 4,
  prices: [{ median: "180.00", lowest: "120.00", highest: "199.00", currency: "USD", variants: 7 }],
  missing: [],
  sufficient: true,
  refusal: null,
};

const ITEM: OfferItem = {
  record_id: "r-1",
  title: "Wool coat",
  source_id: "shop-a",
  outcome: "compliant",
  price: { amount: "180.00", currency: "USD" },
  verdict: { outcome: "compliant", compliant: true, sentence: "Meets every rule you set." },
};

const RESULTS: Results = {
  searched: 10,
  shortlisted: 3,
  compliant: 2,
  items: [ITEM],
  comparison: [],
  action: { note: "Sorted by review score; four listings state no review set." },
};

const CHOICE = {
  choice: {
    record_id: "r-1",
    title: "Wool coat",
    label: "chosen for you",
    sentence: "It costs 180 dollars delivered and arrives in three days.",
    reasons: ["Delivered cost is inside your budget", "Arrives before your date", "States its fabric"],
    trade_off: "The other coat states a warmer lining.",
    uncertainty: "The shop does not state the collar height.",
    alternatives: [],
  },
  no_result: null,
};

type Call = { url: string; method: string; body: unknown };
let calls: Call[] = [];
let failNext: string | null = null;

function reply(body: unknown, status = 200): Response {
  return { ok: status < 400, status, json: async () => body } as unknown as Response;
}

function answer(url: string, method: string): Response {
  if (failNext && url.includes(failNext)) {
    return reply({ error: { code: "shop_unavailable", message: "One shop did not answer." } }, 503);
  }
  if (url.endsWith("/api/v1/missions") && method === "POST") return reply(MISSION);
  if (/\/answers$/.test(url)) return reply(SOLVED);
  if (/\/research$/.test(url)) return reply(OVERVIEW);
  if (/\/overview$/.test(url)) return reply(OVERVIEW);
  if (url.includes("/results")) return reply(RESULTS);
  return reply({ error: { code: "not_found", message: `nothing answers ${method} ${url}` } }, 404);
}

function fakeFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = String(input);
  const method = init?.method ?? "GET";
  const body = init?.body ? JSON.parse(String(init.body)) : undefined;
  calls.push({ url, method, body });
  if (url.endsWith("/actions") && body && (body as { type?: string }).type === "choose") {
    return Promise.resolve(reply(CHOICE));
  }
  if (url.endsWith("/actions")) return Promise.resolve(reply(RESULTS));
  if (/\/requirements$/.test(url)) {
    return Promise.resolve(reply({ mission: SOLVED, requirement_version: 2, rerun: { research_rerun: true } }));
  }
  if (url.includes("/evidence")) {
    return Promise.resolve(reply({ title: "Wool coat", source_id: "shop-a", claims: [] }));
  }
  if (url.includes("/handoff")) return Promise.resolve(reply({ handoff: { url: "https://shop.example/c", refresh: { label: "current", sentence: "Checked just now." } } }));
  if (url.includes("/passport")) return Promise.resolve(reply({ scopes: ["shopping"], facts: [] }));
  return Promise.resolve(answer(url, method));
}

beforeEach(() => {
  calls = [];
  failNext = null;
  vi.stubGlobal("fetch", vi.fn(fakeFetch));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the mission state machine", () => {
  it("asks a question before it reads the shops", async () => {
    const { result } = renderHook(() => useFlow());
    await act(async () => {
      await result.current.start("a black winter coat under 200 dollars, needed within a week");
    });
    expect(result.current.stage).toBe("questions");
    expect(result.current.mission?.questions).toHaveLength(1);
    expect(result.current.announcement.text).toContain("1 question");
    expect(calls.map((call) => call.url)).toEqual(["/api/v1/missions"]);
  });

  it("re-reads the market after the answers and lands on the overview", async () => {
    const { result } = renderHook(() => useFlow());
    await act(async () => {
      await result.current.start("a black winter coat under 200 dollars, needed within a week");
    });
    await act(async () => {
      await result.current.answer([{ question_id: "q-size", kind: "answer", value: "S" }]);
    });
    expect(result.current.stage).toBe("overview");
    expect(result.current.overview?.variants).toBe(7);
    expect(result.current.results?.items[0]?.title).toBe("Wool coat");
    expect(result.current.announcement.text).toContain("7 distinct options found across 3 shops");
  });

  it("refuses a request too short to read, before any network call", async () => {
    const { result } = renderHook(() => useFlow());
    await act(async () => {
      await result.current.start("a coat");
    });
    expect(calls).toHaveLength(0);
    expect(result.current.stage).toBe("composer");
    expect(result.current.error?.message).toContain("Tell the agent a little more");
  });

  it("shows a failed shop as a notice rather than a crash", async () => {
    failNext = "/research";
    const { result } = renderHook(() => useFlow());
    await act(async () => {
      await result.current.start("a black winter coat under 200 dollars, needed within a week");
    });
    await act(async () => {
      await result.current.answer([{ question_id: "q-size", kind: "not_sure" }]);
    });
    expect(result.current.error?.message).toBe("One shop did not answer.");
    expect(result.current.stage).toBe("questions");
  });

  it("records a new requirement version and says whether the shops were read again", async () => {
    const { result } = renderHook(() => useFlow());
    await act(async () => {
      await result.current.start("a black winter coat under 200 dollars, needed within a week");
    });
    await act(async () => {
      await result.current.answer([{ question_id: "q-size", kind: "answer", value: "S" }]);
    });
    await act(async () => {
      await result.current.refine([{ field: "budget", value: "150" }]);
    });
    const refineCall = calls.find((call) => /\/requirements$/.test(call.url));
    expect(refineCall?.method).toBe("PATCH");
    expect(refineCall?.body).toEqual({ changes: [{ field: "budget", value: "150" }] });
    expect(result.current.mission?.requirement_version).toBe(2);
    expect(result.current.announcement.text).toContain("version 2");
  });

  it("keeps the order note the API wrote, so an unstated fact is said out loud", async () => {
    const { result } = renderHook(() => useFlow());
    await act(async () => {
      await result.current.start("a black winter coat under 200 dollars, needed within a week");
    });
    await act(async () => {
      await result.current.answer([{ question_id: "q-size", kind: "answer", value: "S" }]);
    });
    await act(async () => {
      await result.current.order("quality");
    });
    const orderCall = calls.find((call) => call.url.endsWith("/actions"));
    expect(orderCall?.body).toEqual({ type: "quality", params: {} });
    expect(result.current.announcement.text).toContain("four listings state no review set");
  });

  it("moves to the choice stage and keeps what the choice cost", async () => {
    const { result } = renderHook(() => useFlow());
    await act(async () => {
      await result.current.start("a black winter coat under 200 dollars, needed within a week");
    });
    await act(async () => {
      await result.current.answer([{ question_id: "q-size", kind: "answer", value: "S" }]);
    });
    await act(async () => {
      await result.current.choose();
    });
    expect(result.current.stage).toBe("choice");
    expect(result.current.choice?.choice?.trade_off).toContain("warmer lining");
  });

  it("stores nothing in the passport without an explicit permission tick", async () => {
    const { result } = renderHook(() => useFlow());
    const before = calls.length;
    await act(async () => {
      await result.current.saveFact({ type: "size", value: "M", unit: "", consent: false });
    });
    expect(calls.length).toBe(before);
    expect(result.current.error?.message).toContain("without your permission");
  });
});
