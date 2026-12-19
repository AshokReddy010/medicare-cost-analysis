import { useStudy, type StudyBrand } from "../api";
import { Failed, Loading } from "../components/States";
import { count } from "../format";

const pp = (v: number | null | undefined, d = 2) => (v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(d)} pts`);

function verdict(b: StudyBrand): { text: string; tone: "up" | "none" | "doubt" } {
  if (b.pre_trend_flag)
    return { text: "Not interpretable as an effect: paid doctors were already diverging from unpaid ones before the first payment.", tone: "doubt" };
  if (b.all_post_above_zero) return { text: `Prescribing rose after the first payment, ${pp(b.avg_post_att)} on average.`, tone: "up" };
  return { text: "No change we can distinguish from zero.", tone: "none" };
}

/** Event-study chart: estimate and 95% interval for each year relative to the first payment. */
function EventChart({ b, scale }: { b: StudyBrand; scale: number }) {
  const W = 360, H = 170, L = 44, R = 10, T = 12, B = 26;
  const es = b.points.map((p) => p.event_time);
  const e0 = Math.min(...es, -1), e1 = Math.max(...es, 0);
  const x = (e: number) => L + ((e - e0) / (e1 - e0 || 1)) * (W - L - R);
  const y = (v: number) => T + (1 - (v + scale) / (2 * scale)) * (H - T - B);
  const ticks = [-scale, 0, scale];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${b.brand}: effect by years since first payment`}>
      <rect x={x(-0.5)} y={T} width={x(e1 + 0.5) - x(-0.5)} height={H - T - B} fill="var(--hl-soft)" opacity="0.6" />
      {ticks.map((t) => (
        <g key={t}>
          <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke={t === 0 ? "var(--ink)" : "var(--rule)"} strokeDasharray={t === 0 ? undefined : "2 3"} />
          <text x={L - 6} y={y(t) + 3} textAnchor="end" fontSize="10" fill="var(--muted)">{pp(t, 1).replace(" pts", "")}</text>
        </g>
      ))}
      {b.points.map((p) => (
        <g key={p.event_time}>
          {p.lo != null && p.hi != null && (
            <line x1={x(p.event_time)} x2={x(p.event_time)} y1={y(Math.max(-scale, Math.min(scale, p.lo)))} y2={y(Math.max(-scale, Math.min(scale, p.hi)))}
              stroke={p.event_time >= 0 ? "var(--ink)" : "var(--muted)"} strokeWidth="2" />
          )}
          <circle cx={x(p.event_time)} cy={y(Math.max(-scale, Math.min(scale, p.att)))} r="4.5"
            fill={p.event_time >= 0 ? "var(--ink)" : "var(--sheet)"} stroke="var(--ink)" strokeWidth="1.5">
            <title>{`${p.event_time >= 0 ? `Year ${p.event_time} after` : `${-p.event_time} years before`} first payment: ${pp(p.att)} (95% ${pp(p.lo)} to ${pp(p.hi)})`}</title>
          </circle>
          <text x={x(p.event_time)} y={H - 8} textAnchor="middle" fontSize="10" fill="var(--muted)">{p.event_time}</text>
        </g>
      ))}
    </svg>
  );
}

export default function Study() {
  const q = useStudy();
  if (q.isLoading) return <Loading lines={6} />;
  if (q.error || !q.data) return <Failed error={q.error} what="the study" />;
  const brands = q.data.brands;
  const clear = brands.filter((b) => verdict(b).tone === "up");
  const doubt = brands.filter((b) => verdict(b).tone === "doubt");
  const scale = Math.max(0.002, ...brands.flatMap((b) => b.points.map((p) => Math.max(Math.abs(p.lo ?? 0), Math.abs(p.hi ?? 0), Math.abs(p.att))))) * 1.1;

  return (
    <>
      <p className="muted" style={{ margin: "0 0 10px" }}>A difference-in-differences study, 2020 to 2024</p>
      <h1 className="page-title" style={{ maxWidth: "24ch" }}>Do doctors prescribe more of a drug after its maker starts paying them?</h1>
      {brands.length === 0 ? (
        <p className="lede">The study has not been run on the current data yet.</p>
      ) : (
        <p className="lede">
          {doubt.length > brands.length / 2 ? (
            <>
              For <span className="hl">{doubt.length} of {brands.length} brands</span>, the doctors a maker went on to pay
              were already prescribing more of its brand, year after year, <i>before</i> the first payment. That breaks
              the assumption this design needs, so the study does not claim the payments caused the later rise. It points
              the other way too: companies appear to pay doctors whose prescribing is already growing.
              {clear.length > 0 && <> For {clear.length} brand{clear.length > 1 ? "s" : ""}, prescribing rose after the first payment with no earlier drift.</>}
            </>
          ) : (
            <>
              For <span className="hl">{clear.length} of {brands.length} brands</span>, the paid brand's share of a doctor's
              claims rose after the first payment compared with similar doctors who were never paid for it.
            </>
          )}{" "}
          Each chart shows the gap between paid and unpaid doctors, year by year; the shaded years come after the first payment.
        </p>
      )}

      <div className="study-grid section" style={{ marginTop: 32 }}>
        {brands.map((b) => {
          const v = verdict(b);
          return (
            <article key={b.brand} className="sheet study-card" aria-labelledby={`s-${b.brand}`}>
              <h2 id={`s-${b.brand}`} className="study-brand">{b.brand.charAt(0) + b.brand.slice(1).toLowerCase()}</h2>
              <p className={`study-verdict ${v.tone}`}>{v.text}</p>
              <EventChart b={b} scale={scale} />
              <p className="muted" style={{ fontSize: "var(--step--1)", margin: 0 }}>{count(b.n_treated)} doctors first paid for this brand in 2022–2024.</p>
            </article>
          );
        })}
      </div>

      <section className="section prose" aria-labelledby="design">
        <h2 id="design">How the comparison is built</h2>
        <p>
          <b>Treated doctors</b> received their first Open Payments record naming the brand in 2022, 2023 or 2024, with none in
          the two years before. <b>Comparison doctors</b> were never paid for that brand, and are reweighted to match the treated
          group on specialty, state and how much of the brand they prescribed at the start (coarsened exact matching).
        </p>
        <p>
          The estimator is Callaway and Sant'Anna's group-time difference-in-differences, which stays valid when doctors are first
          paid in different years (the classic two-way fixed-effects regression does not). Intervals come from a bootstrap that
          resamples whole doctors.
        </p>
        <h3 style={{ marginTop: 20 }}>What would make this wrong</h3>
        <p>
          The open dots before year 0 are the placebo test: if paid and unpaid doctors were already diverging, those dots would
          sit away from zero, and the brand is marked as not interpretable. Even with flat pre-trends, companies may target
          doctors who were about to prescribe more anyway; no observational design rules that out. CMS also suppresses a drug
          below 11 claims, so small changes near zero are measured coarsely. Read a rise as an association that behaves like an
          effect, not as proof of one.
        </p>
      </section>
    </>
  );
}
