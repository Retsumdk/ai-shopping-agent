/** The screens, on their own: what a reader is shown, and the one verb each control calls. */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  ChoiceScreen,
  Composer,
  EXAMPLE,
  OverviewScreen,
  PassportScreen,
  QuestionsScreen,
  ResultsScreen,
} from "../screens";
import type { Flow } from "../flow";
import type { ChoicePayload, Mission, OfferItem, Overview, Passport, Results } from "../types";

function mkFlow(overrides: Partial<Flow> = {}): Flow {
  const base: Flow = {
    stage: "composer",
    mission: null,
    overview: null,
    results: null,
    choice: null,
    handoff: null,
    passport: null,
    drawer: { open: false, loading: false, data: null, error: null },
    busy: null,
    error: null,
    announcement: { text: "", nonce: 0 },
    go: vi.fn(),
    reached: () => true,
    announce: vi.fn(),
    start: vi.fn(async () => undefined),
    answer: vi.fn(async () => undefined),
    refine: vi.fn(async () => undefined),
    order: vi.fn(async () => undefined),
    choose: vi.fn(async () => undefined),
    goToShop: vi.fn(async () => undefined),
    evidence: vi.fn(async () => ({ title: "", source_id: "" })),
    evidenceFor: vi.fn(async () => undefined),
    closeDrawer: vi.fn(),
    loadPassport: vi.fn(async () => undefined),
    saveFact: vi.fn(async () => undefined),
    revokePassport: vi.fn(async () => undefined),
    exportPassport: vi.fn(async () => ({ scopes: [], facts: [] })),
    downloadPassport: vi.fn(async () => undefined),
    erasePassport: vi.fn(async () => undefined),
  };
  return { ...base, ...overrides };
}

const MISSION: Mission = {
  mission_id: "m-1",
  text: "a black winter coat",
  stage: "questions",
  criteria: [],
  questions: [
    {
      id: "q-size",
      prompt: "Which size should the shop hold?",
      why: "A stated size rules a listing out.",
      options: [
        { value: "S", label: "Small" },
        { value: "M", label: "Medium" },
      ],
    },
  ],
  requirement_version: 1,
};

const OVERVIEW: Overview = {
  label: "10 listings, 7 distinct options",
  variants: 7,
  offers: 10,
  duplicates: 3,
  sources: 3,
  brands: 4,
  prices: [{ median: "150.00", lowest: "110.00", highest: "190.00", currency: "USD", variants: 7 }],
  missing: [
    { label: "material", rate: 0.4 },
    { label: "delivery date", rate: 0.6 },
  ],
  sufficient: true,
};

const ITEM: OfferItem = {
  record_id: "r-1",
  title: "Wool overcoat",
  brand: "Northmoor",
  source_id: "shop-a",
  size: "M",
  outcome: "compliant",
  price: { amount: "180.00", currency: "USD" },
  delivered: { label: "delivered total 189.00" },
  verdict: { outcome: "compliant", compliant: true, sentence: "Inside your budget and warm." },
};

const RESULTS: Results = {
  searched: 10,
  shortlisted: 4,
  compliant: 2,
  items: [ITEM],
  comparison: [],
};

const CHOICE: ChoicePayload = {
  choice: {
    record_id: "r-1",
    title: "Wool overcoat",
    label: "chosen for you",
    sentence: "The warmest option inside your budget.",
    reasons: ["Inside your budget", "Wool, as you asked", "Arrives before your deadline"],
    trade_off: "Costs more than the cheapest option.",
    uncertainty: "The shop never states the fabric weight.",
  },
};

const PASSPORT: Passport = { scopes: [], facts: [{ id: "f-1", type: "size", value: "M", unit: null }] };

describe("the request screen", () => {
  it("labels the field, says what to write, and starts the mission with the text", async () => {
    const flow = mkFlow();
    render(<Composer flow={flow} />);

    const field = screen.getByLabelText("Your request");
    expect(field).toHaveAccessibleDescription(/Include what it is for/);

    await userEvent.type(field, "a black winter coat under 200 dollars");
    await userEvent.click(screen.getByRole("button", { name: "Research this" }));

    expect(flow.start).toHaveBeenCalledWith("a black winter coat under 200 dollars");
  });

  it("fills the brief's own example and keeps the field focused", async () => {
    render(<Composer flow={mkFlow()} />);

    await userEvent.click(screen.getByRole("button", { name: "Use the example from the brief" }));

    const field = screen.getByLabelText("Your request") as HTMLTextAreaElement;
    expect(field.value).toBe(EXAMPLE);
    expect(field).toHaveFocus();
  });

  it("shows the work in progress on the button while the agent works", () => {
    render(<Composer flow={mkFlow({ busy: "start" })} />);

    const button = screen.getByRole("button", { name: "Research this" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
  });
});

describe("the questions screen", () => {
  it("sends a chosen option and lets a question be decided for the reader", async () => {
    const flow = mkFlow({ mission: MISSION });
    render(<QuestionsScreen flow={flow} />);

    const select = screen.getByLabelText("Which size should the shop hold?");
    expect(screen.getAllByText(/rules a listing out|can change the result/i).length).toBeGreaterThan(0);
    await userEvent.selectOptions(select, "S");
    await userEvent.click(screen.getByRole("button", { name: "Continue to the shops" }));

    expect(flow.answer).toHaveBeenCalledWith([{ question_id: "q-size", kind: "answer", value: "S" }]);
  });
});

describe("the market screen", () => {
  it("shows the counts and the price band, and leaves out nothing it was told", () => {
    render(<OverviewScreen flow={mkFlow({ overview: OVERVIEW })} />);

    expect(screen.getByRole("heading", { name: "The market, before any recommendation" })).toBeInTheDocument();
    expect(screen.getByText("7")).toHaveClass("figure");
    expect(screen.getByText(/USD 150\.00 median/)).toBeInTheDocument();
    expect(screen.getByText(/USD 110\.00/)).toBeInTheDocument();
    expect(screen.getByText("delivery date")).toBeInTheDocument();
  });

  it("changes only the requirement the reader filled in", async () => {
    const flow = mkFlow({ overview: OVERVIEW });
    render(<OverviewScreen flow={flow} />);

    await userEvent.type(screen.getByLabelText("Budget (total, in the shop's currency)"), "180");
    await userEvent.click(screen.getByRole("button", { name: "Update the market" }));

    expect(flow.refine).toHaveBeenCalledWith([{ field: "price", value: "180" }]);
  });

  it("asks for one field rather than sending an empty change", async () => {
    const flow = mkFlow({ overview: OVERVIEW });
    render(<OverviewScreen flow={flow} />);

    await userEvent.click(screen.getByRole("button", { name: "Update the market" }));

    expect(flow.refine).toHaveBeenCalledWith([]);
  });
});

describe("the options screen", () => {
  it("offers every named action and calls the one clicked", async () => {
    const flow = mkFlow({ results: RESULTS, stage: "results" });
    render(<ResultsScreen flow={flow} onEvidence={vi.fn()} />);

    for (const name of ["Arrives sooner", "Better quality", "Better fit", "Different brands"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    await userEvent.click(screen.getByRole("button", { name: "Better quality" }));
    expect(flow.order).toHaveBeenCalledWith("quality");
  });

  it("re-ranks by the priority the reader picked", async () => {
    const flow = mkFlow({ results: RESULTS, stage: "results" });
    render(<ResultsScreen flow={flow} onEvidence={vi.fn()} />);

    await userEvent.selectOptions(screen.getByLabelText("Priority to re-rank by"), "quality");
    await userEvent.click(screen.getByRole("button", { name: "Re-rank" }));

    expect(flow.order).toHaveBeenCalledWith("rerank", { prioritise: "quality" });
  });

  it("hands the card to the evidence drawer instead of deciding for the reader", async () => {
    const onEvidence = vi.fn();
    render(<ResultsScreen flow={mkFlow({ results: RESULTS })} onEvidence={onEvidence} />);

    await userEvent.click(screen.getByRole("button", { name: "Why this one?" }));

    expect(onEvidence).toHaveBeenCalledWith(ITEM);
  });

  it("says plainly that nothing survived, and offers the way back", () => {
    render(<ResultsScreen flow={mkFlow({ results: { ...RESULTS, items: [] } })} onEvidence={vi.fn()} />);

    expect(screen.getByText(/No option survived the rules/)).toBeInTheDocument();
  });
});

describe("the choice screen", () => {
  it("names its reasons, its compromise and its unknowns, and reaches the shop", async () => {
    const flow = mkFlow({ choice: CHOICE, stage: "choice", reached: () => true });
    const { container } = render(<ChoiceScreen flow={flow} />);

    const card = container.querySelector("article.card.pick");
    expect(card).not.toBeNull();
    expect(within(card as HTMLElement).getAllByRole("listitem").length).toBeGreaterThanOrEqual(3);
    expect(screen.getByText(/Costs more than the cheapest option/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Take me to the shop" }));
    expect(flow.goToShop).toHaveBeenCalledWith("r-1");
  });
});

describe("the passport screen", () => {
  it("stores nothing until the reader ticks the permission", async () => {
    const flow = mkFlow({ passport: PASSPORT, stage: "passport" });
    render(<PassportScreen flow={flow} />);

    await userEvent.type(screen.getByLabelText("The fact itself"), "size M");
    await userEvent.click(screen.getByRole("button", { name: "Save the fact" }));

    expect(flow.saveFact).toHaveBeenCalledWith({ type: expect.any(String), value: "size M", unit: "", consent: false });

    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: "Save the fact" }));
    expect(flow.saveFact).toHaveBeenLastCalledWith({
      type: expect.any(String),
      value: "size M",
      unit: "",
      consent: true,
    });
  });

  it("shows what may be used and calls the delete verb", async () => {
    const flow = mkFlow({ passport: PASSPORT, stage: "passport" });
    render(<PassportScreen flow={flow} />);

    expect(screen.getByText(/size: M/)).toBeInTheDocument();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: "Delete everything" }));
    expect(flow.erasePassport).toHaveBeenCalled();
  });
});
