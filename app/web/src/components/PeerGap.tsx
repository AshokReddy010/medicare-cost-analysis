import { FEATURE_KEYS, type FeatureKey, type WorkItem } from "../api";

const SHORT: Record<FeatureKey, string> = {
  cost_per_beneficiary: "cost per patient",
  brand_share: "brand share",
  opioid_share: "opioid share",
  opioid_la_share: "long-acting opioids",
  day_supply_per_claim: "days per claim",
  payments_usd: "industry payments",
};

/** Six features on one shared axis of robust z-scores (−2 … 10). Ticks right of the red line are more than three
 *  robust standard deviations above the peer median. Reads in a glance: "how many things, how far out". */
export default function PeerGap({ item, width = 150 }: { item: WorkItem; width?: number }) {
  const lo = -2, hi = 10, h = 22, pad = 4;
  const x = (z: number) => pad + ((Math.max(lo, Math.min(hi, z)) - lo) / (hi - lo)) * (width - 2 * pad);
  const pts = FEATURE_KEYS.map((k) => ({ k, z: item[`z_${k}`] })).filter((p) => p.z != null) as { k: FeatureKey; z: number }[];
  const label = pts.filter((p) => p.z > 3).map((p) => `${SHORT[p.k]} ${p.z.toFixed(1)} SD above peers`).join("; ");
  return (
    <svg className="gap" width={width} height={h} viewBox={`0 0 ${width} ${h}`} role="img"
      aria-label={label ? `Far above peers on: ${label}` : "Within three robust SDs of peers on every measure"}>
      <line className="axis" x1={pad} x2={width - pad} y1={h / 2} y2={h / 2} />
      <line className="zero" x1={x(0)} x2={x(0)} y1={3} y2={h - 3} />
      <line className="three" x1={x(3)} x2={x(3)} y1={3} y2={h - 3} />
      {pts.map((p, i) => (
        <circle key={p.k} className={p.z > 3 ? "far" : undefined} cx={x(p.z)} cy={h / 2 + (i % 2 ? 3.5 : -3.5)} r={3}>
          <title>{`${SHORT[p.k]}: ${p.z.toFixed(1)} robust SD from the peer median`}</title>
        </circle>
      ))}
    </svg>
  );
}
