import type { Unit } from "./api";

const usd0 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const int = new Intl.NumberFormat("en-US");

export function money(v: number | null | undefined): string {
  if (v == null) return "—";
  const a = Math.abs(v);
  if (a >= 1e9) return `$${(v / 1e9).toFixed(a >= 1e10 ? 0 : 1)}B`;
  if (a >= 1e6) return `$${(v / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 1e4) return `$${(v / 1e3).toFixed(0)}K`;
  return usd0.format(v);
}

export const count = (v: number | null | undefined) => (v == null ? "—" : int.format(Math.round(v)));

export function pct(v: number | null | undefined, digits = 1): string {
  if (v == null) return "—";
  const p = v * 100;
  if (p > 0 && p < 0.1) return "<0.1%";
  return `${p.toFixed(digits)}%`;
}

export function value(v: number | null | undefined, unit: Unit): string {
  if (v == null) return "—";
  if (unit === "usd") return money(v);
  if (unit === "share") return pct(v);
  return `${v.toFixed(1)} days`;
}

export function times(v: number | null | undefined): string {
  if (v == null) return "—";
  if (v >= 10) return `${Math.round(v)}×`;
  return `${v.toFixed(1)}×`;
}

/** "higher than 97 in 100 peers" reads faster than "97th percentile" for non-statisticians. */
export function percentileWords(p: number | null | undefined): string {
  if (p == null) return "No peer comparison";
  const n = Math.round(p * 100);
  if (n >= 100) return "Higher than every peer";
  if (n <= 0) return "Lower than every peer";
  return `Higher than ${n} in 100 peers`;
}

export const ordinal = (n: number) => {
  const s = ["th", "st", "nd", "rd"];
  const v = n % 100;
  return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
};
