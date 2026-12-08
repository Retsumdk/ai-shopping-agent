import type { Money } from "../types";

export function money(amount: Money, currency?: string | null): string {
  if (amount === null || amount === undefined || amount === "") return "—";
  return `${currency || ""} ${amount}`.trim();
}
