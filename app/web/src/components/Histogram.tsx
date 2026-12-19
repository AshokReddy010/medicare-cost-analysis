import type { Distribution } from "../api";
import { value as fmt } from "../format";

/** Peer distribution with the prescriber's own value drawn as a highlighter flag. */
export default function Histogram({ d, median }: { d: Distribution; median?: number | null }) {
  const W = 520, H = 132, top = 14, bottom = 22, left = 4, right = 4;
  const max = Math.max(1, ...d.bins.map((b) => b.n));
  const x0 = d.bins[0]?.x0 ?? 0;
  const x1 = d.bins[d.bins.length - 1]?.x1 ?? 1;
  const sx = (v: number) => left + ((v - x0) / (x1 - x0 || 1)) * (W - left - right);
  const sy = (n: number) => top + (1 - n / max) * (H - top - bottom);
  const bw = (W - left - right) / d.bins.length;
  const me = d.value == null ? null : Math.min(Math.max(d.value, x0), x1);
  const ticks = [x0, (x0 + x1) / 2, x1];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img"
      aria-label={`${d.label}: ${d.peers} peers; this prescriber ${fmt(d.value, d.unit)}`}>
      {d.bins.map((b, i) => (
        <rect key={i} className="bin" x={left + i * bw + 0.5} width={Math.max(bw - 1, 1)} y={sy(b.n)} height={H - bottom - sy(b.n)} rx={1}>
          <title>{`${fmt(b.x0, d.unit)} to ${fmt(b.x1, d.unit)}: ${b.n} peers`}</title>
        </rect>
      ))}
      {median != null && <line className="median" x1={sx(median)} x2={sx(median)} y1={top - 4} y2={H - bottom} />}
      {me != null && (
        <g>
          <line className="me-line" x1={sx(me)} x2={sx(me)} y1={6} y2={H - bottom} />
          <rect className="me-flag" x={Math.min(sx(me) - 1, W - 14)} y={2} width={12} height={8} />
        </g>
      )}
      <line x1={left} x2={W - right} y1={H - bottom} y2={H - bottom} stroke="var(--rule-strong)" />
      <g className="tick">
        {ticks.map((t, i) => (
          <text key={i} x={sx(t)} y={H - 6} textAnchor={i === 0 ? "start" : i === 2 ? "end" : "middle"}>{fmt(t, d.unit)}</text>
        ))}
      </g>
    </svg>
  );
}
