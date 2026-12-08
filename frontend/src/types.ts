/** The API's shapes, as the server actually answers them (captured 2026-12-08). */

export type Money = string | number | null;

export interface QuestionOption {
  value: string;
  label: string;
}

export interface Question {
  id: string;
  field?: string;
  prompt: string;
  why: string;
  options?: QuestionOption[];
}

export interface Criterion {
  rule: string;
  priority: string;
}

export interface Mission {
  mission_id: string;
  text: string;
  stage: string;
  criteria: Criterion[];
  questions: Question[];
  requirement_version: number;
}

export type Answer =
  | { question_id: string; kind: "not_sure" }
  | { question_id: string; kind: "decide_for_me" }
  | { question_id: string; kind: "answer"; value: string };

export interface PriceBand {
  median: Money;
  lowest: Money;
  highest: Money;
  currency: string;
  variants: number;
}

export interface Overview {
  label: string;
  variants: number;
  offers: number;
  duplicates: number;
  sources: number;
  brands: number;
  prices?: PriceBand[];
  missing?: { label: string; rate: number }[];
  tradeoffs?: { label: string }[];
  coverage?: { note: string; reduced: boolean };
  sufficient: boolean;
  refusal?: string | null;
}

export interface Verdict {
  outcome: string;
  compliant: boolean;
  sentence: string;
  unknown_fields?: string[];
}

export interface OfferItem {
  record_id: string;
  title: string;
  brand?: string | null;
  source_id: string;
  size?: string | null;
  colour?: string | null;
  outcome: string;
  price?: { amount: Money; currency?: string | null };
  delivered?: { incomplete?: boolean; label?: string };
  verdict: Verdict;
}

export interface ComparisonRow {
  record_id?: string;
  title: string;
  price: Money;
  currency?: string;
  delivered_total: Money;
  delivered_label: string;
  size?: string | null;
  returns?: string | null;
  unknown_fields?: string[];
}

export interface Results {
  searched: number;
  shortlisted: number;
  compliant: number;
  items: OfferItem[];
  comparison?: ComparisonRow[];
  coverage?: { note: string; reduced: boolean };
  action?: { note?: string } | null;
}

export interface Choice {
  record_id: string;
  title: string;
  label: string;
  sentence: string;
  reasons: string[];
  trade_off: string;
  uncertainty: string;
  alternatives?: { record_id: string; title?: string; why_not: string }[];
}

export interface ChoicePayload {
  choice: Choice | null;
  no_result?: {
    sentence: string;
    relaxations?: { description: string; would_admit: string | number }[];
  } | null;
}

export interface Handoff {
  url: string;
  refresh: { label: string; sentence: string };
  warnings?: string[];
}

export interface Evidence {
  title: string;
  source_id: string;
  url?: string;
  claims?: { claim_id: string; attribute: string; value: string; unit?: string | null; evidence_class: string }[];
  freshness?: Record<string, { label: string; sentence: string }>;
  verdict?: { criteria?: { rule: string; compliance: string; reason: string }[] };
}

export interface PassportFact {
  id: string;
  type: string;
  value: string;
  unit?: string | null;
}

export interface Passport {
  scopes: string[];
  facts: PassportFact[];
  usable_for_shopping?: string[];
  derived_copies?: { kind: string; fact_ids: string[] }[];
}
