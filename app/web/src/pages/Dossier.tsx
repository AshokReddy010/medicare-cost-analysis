import { Link, useParams, useSearchParams } from "react-router-dom";
import { useDistribution, useDossier, useDrugs, type FeatureEvidence } from "../api";
import Histogram from "../components/Histogram";
import { Failed, Loading } from "../components/States";
import { count, money, ordinal, pct, percentileWords, times, value } from "../format";

function Evidence({ id, year, f }: { id: string; year: number; f: FeatureEvidence }) {
  const d = useDistribution(id, f.key, year);
  const far = (f.z ?? 0) > 3;
  return (
    <article className="sheet ev" aria-labelledby={`ev-${f.key}`}>
      <div className="ev-head">
        <h3 id={`ev-${f.key}`}>{f.label}</h3>
        <span className={`ev-val num${far ? " far" : ""}`}>{value(f.value, f.unit)}</span>
      </div>
      <div className="ev-note">
        Peer median {value(f.peer_p50, f.unit)}. {percentileWords(f.percentile)}
        {f.z != null && Math.abs(f.z) >= 0.05 && <>, {f.z >= 0 ? `${f.z.toFixed(1)} robust SD above` : `${Math.abs(f.z).toFixed(1)} robust SD below`} the median</>}.
      </div>
      {d.isLoading && <div className="skeleton" style={{ height: 110, marginTop: 8 }} />}
      {d.data && <Histogram d={d.data} median={f.peer_p50} />}
    </article>
  );
}

function Drugs({ id, year }: { id: string; year: number }) {
  const q = useDrugs(id, year);
  if (q.isLoading) return <Loading lines={4} />;
  if (q.error || !q.data) return <Failed error={q.error} what="drug detail" />;
  if (!q.data.items.length) return <p className="muted">{q.data.note}</p>;
  const maxRatio = Math.max(...q.data.items.map((r) => Math.min(r.share_ratio ?? 0, 20)), 1);
  return (
    <div className="table-wrap sheet">
      <table className="drugs">
        <caption className="sr-only">Drugs prescribed in {year}, compared with the specialty's mix</caption>
        <thead>
          <tr>
            <th scope="col">Drug</th>
            <th scope="col" style={{ textAlign: "right" }}>Claims</th>
            <th scope="col" style={{ textAlign: "right" }}>Share of their claims</th>
            <th scope="col" style={{ textAlign: "right" }}>Specialty share</th>
            <th scope="col">Compared with the specialty</th>
          </tr>
        </thead>
        <tbody>
          {q.data.items.map((r) => {
            const ratio = r.share_ratio;
            const high = ratio != null && ratio >= 5;
            return (
              <tr key={`${r.brand_name}|${r.generic_name}`}>
                <td>
                  <b>{r.brand_name}</b>
                  {r.is_opioid && <span className="pill op">{r.is_opioid_long_acting ? "long-acting opioid" : "opioid"}</span>}
                  {r.is_brand && <span className="pill br">brand</span>}
                  <div className="muted" style={{ fontSize: "var(--step--1)" }}>{r.generic_name}</div>
                </td>
                <td className="num" style={{ textAlign: "right" }}>{count(r.claims)}</td>
                <td className="num" style={{ textAlign: "right" }}>{pct(r.claim_share)}</td>
                <td className="num" style={{ textAlign: "right" }}>{pct(r.specialty_claim_share)}</td>
                <td>
                  {ratio == null ? (
                    <span className="muted">rare in this specialty</span>
                  ) : (
                    <span className={`ratio${high ? " high" : ""}`}>
                      <i style={{ width: `${(Math.min(ratio, 20) / maxRatio) * 140}px` }} aria-hidden="true" />
                      <span className="num">{times(ratio)}</span>
                    </span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function Dossier() {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const asked = Number(params.get("year")) || undefined;
  const q = useDossier(id, asked);

  if (q.isLoading) return <Loading lines={6} label="Loading the prescriber" />;
  if (q.error || !q.data) {
    return (
      <div className="empty">
        <h1 className="page-title">No prescriber {id}</h1>
        <p>IDs look like <span className="mono">RX-1A2B3C4D5E</span>. <Link to="/">Back to the desk</Link></p>
      </div>
    );
  }
  const d = q.data;
  const c = d.current;
  const peers = c.peer_level === "state" ? `${count(c.peer_count)} ${c.specialty} prescribers in ${c.state}` :
    `${count(c.peer_count)} ${c.specialty} prescribers nationally (too few in ${c.state} for a state comparison)`;

  return (
    <article aria-labelledby="dossier-id">
      <nav className="crumb" aria-label="Breadcrumb"><Link to={`/?year=${d.year}`}>Desk</Link> / Prescriber</nav>
      <header className="dossier-head">
        <div>
          <h1 id="dossier-id" className="dossier-id">{d.prescriber_id}</h1>
          <div className="dossier-sub">{c.specialty} in {c.state}. Compared with {peers}.</div>
          <nav className="year-tabs" aria-label="Year">
            {d.history.map((h) => (
              <Link key={h.data_year} to={`/prescriber/${d.prescriber_id}?year=${h.data_year}`}
                aria-current={h.data_year === d.year ? "page" : undefined}
                className={h.is_flagged ? "flagged" : undefined}
                title={h.is_flagged ? "Flagged that year" : undefined}>
                {h.data_year}
              </Link>
            ))}
          </nav>
        </div>
        <div className="standing">
          <div className="big num">{ordinal(c.risk_rank)}</div>
          <div className="small">of {count(c.scored_in_year)} scored in {d.year}. Risk score <b className="num">{c.risk_score.toFixed(1)}</b> / 100</div>
        </div>
      </header>

      <section className="section" style={{ marginTop: 28 }} aria-labelledby="why">
        <h2 id="why">{c.is_flagged ? "Why this prescriber is on the list" : "How this prescriber compares"}</h2>
        {d.reasons.length ? (
          <ol className="reasons">
            {d.reasons.map((r) => <li key={r}><span className="hl">{r}</span></li>)}
          </ol>
        ) : (
          <p className="lede" style={{ marginTop: 12 }}>
            No single measure stands out; the score comes from an unusual combination of measures picked up by the isolation forest.
          </p>
        )}
        <p className="caveat">
          An outlier is a reason to look, not a finding. Specialised practices (a pain clinic, a cancer centre, a hospice) can be
          legitimately unusual. {c.excluded_after && <b>This prescriber was excluded from Medicare by the HHS Inspector General after {d.year}. </b>}
          This view is pseudonymous; names are available only to the investigator role in the governed warehouse.
        </p>
      </section>

      <section className="section" aria-labelledby="ev-title">
        <div className="section-head">
          <h2 id="ev-title">The evidence, measure by measure</h2>
          <span className="muted" style={{ fontSize: "var(--step--1)" }}>Bars: the peer group. Yellow flag: this prescriber. Dashed: peer median.</span>
        </div>
        <div className="evidence">
          {d.features.map((f) => <Evidence key={f.key} id={d.prescriber_id} year={d.year} f={f} />)}
        </div>
      </section>

      <section className="section" aria-labelledby="drug-title">
        <div className="section-head">
          <h2 id="drug-title">What they prescribe, against the specialty</h2>
          <span className="muted" style={{ fontSize: "var(--step--1)" }}>Red bar: five times the specialty's share or more</span>
        </div>
        <Drugs id={d.prescriber_id} year={d.year} />
      </section>

      <section className="section" aria-labelledby="hist-title">
        <h2 id="hist-title">Year by year</h2>
        <div className="history" style={{ marginTop: 12 }}>
          {d.history.map((h) => (
            <Link key={h.data_year} to={`/prescriber/${d.prescriber_id}?year=${h.data_year}`}
              className={`sheet yr${h.data_year === d.year ? " cur" : ""}`} style={{ textDecoration: "none" }}>
              <div className="muted" style={{ fontSize: "var(--step--1)" }}>{h.data_year}</div>
              <b className="num">{h.risk_score.toFixed(1)}</b>
              <div style={{ fontSize: "var(--step--1)" }}>{money(h.total_drug_cost)} in drugs</div>
              <div style={{ fontSize: "var(--step--1)" }} className="muted">{pct(h.opioid_share)} opioids</div>
            </Link>
          ))}
        </div>
      </section>
    </article>
  );
}
