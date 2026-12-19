import { useMemo } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useMeta, useSummary, useWorklist, type WorkFilters } from "../api";
import PeerGap from "../components/PeerGap";
import { Failed, Loading } from "../components/States";
import { count, money, pct } from "../format";
import { useYear } from "../useYear";

const SORT_LABEL: Record<WorkFilters["sort"], string> = {
  risk: "risk score",
  far_above: "number of measures far above peers",
  cost: "total drug cost",
  opioid: "opioid share",
  payments: "industry payments",
};

function Hero({ year }: { year?: number }) {
  const s = useSummary(year);
  if (s.isLoading) return <Loading lines={3} label="Loading the headline" />;
  if (s.error || !s.data) return <Failed error={s.error} what="the summary" />;
  const d = s.data.summary;
  const maxShare = Math.max(...s.data.trend.map((t) => t.flagged_cost_share ?? 0), 0.0001);
  return (
    <section className="desk-hero" aria-labelledby="headline">
      <div>
        <p className="muted" style={{ margin: "0 0 10px" }}>Medicare Part D, {d.data_year}. {count(d.prescribers_scored)} prescribers compared with their peers.</p>
        <h1 id="headline" className="headline">
          <span className="hl">{count(d.prescribers_flagged)} prescribers</span>{" "}
          <span className="soft">stand far outside their peers.</span> They wrote{" "}
          <span className="hl">{money(d.flagged_drug_cost)}</span>{" "}
          <span className="soft">in drugs, {pct(d.flagged_cost_share)} of all Part D spending we scored.</span>
        </h1>
      </div>
      <div>
        <p className="muted" style={{ margin: "0 0 10px", fontSize: "var(--step--1)" }}>Share of spending held by flagged prescribers</p>
        <div className="trend">
          {s.data.trend.map((t) => (
            <div key={t.data_year} className={`trend-row${t.data_year === d.data_year ? " current" : ""}`}>
              <span className="num">{t.data_year}</span>
              <span className="trend-bar" aria-hidden="true"><i style={{ width: `${((t.flagged_cost_share ?? 0) / maxShare) * 100}%` }} /></span>
              <span className="num" style={{ textAlign: "right" }}>{pct(t.flagged_cost_share)}</span>
            </div>
          ))}
        </div>
        {d.later_excluded_flagged > 0 && (
          <p style={{ fontSize: "var(--step--1)", marginTop: 12 }}>
            <b>{count(d.later_excluded_flagged)}</b> of this year's flagged prescribers were later excluded from Medicare
            by the HHS Inspector General. <Link to={`/method?year=${d.data_year}`}>How the score is validated</Link>
          </p>
        )}
      </div>
    </section>
  );
}

export default function Desk() {
  const [year] = useYear();
  const meta = useMeta();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const filters: WorkFilters = useMemo(
    () => ({
      year,
      specialty: params.get("specialty") || undefined,
      state: params.get("state") || undefined,
      reason: params.get("reason") || undefined,
      flagged_only: params.get("all") !== "1",
      sort: (params.get("sort") as WorkFilters["sort"]) || "risk",
      page: Math.max(1, Number(params.get("page")) || 1),
    }),
    [params, year],
  );
  const work = useWorklist(filters);
  const summary = useSummary(year);

  const set = (k: string, v: string | null) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    if (k !== "page") next.delete("page");
    setParams(next, { replace: k !== "page" });
  };
  const anySet = filters.specialty || filters.state || filters.reason || !filters.flagged_only || filters.sort !== "risk";
  const pages = work.data ? Math.max(1, Math.ceil(work.data.total / work.data.page_size)) : 1;
  const open = (id: string) => nav(`/prescriber/${id}?year=${year ?? ""}`);

  return (
    <>
      <Hero year={year} />

      <form className="sentence" aria-label="Filter the worklist" onSubmit={(e) => e.preventDefault()}>
        Show{" "}
        <label className="sr-only" htmlFor="f-flag">Which prescribers</label>
        <select id="f-flag" className={!filters.flagged_only ? "set" : ""} value={filters.flagged_only ? "flagged" : "all"}
          onChange={(e) => set("all", e.target.value === "all" ? "1" : null)}>
          <option value="flagged">flagged</option>
          <option value="all">all scored</option>
        </select>{" "}
        prescribers in{" "}
        <label className="sr-only" htmlFor="f-spec">Specialty</label>
        <select id="f-spec" className={filters.specialty ? "set" : ""} value={filters.specialty ?? ""} onChange={(e) => set("specialty", e.target.value || null)}>
          <option value="">any specialty</option>
          {meta.data?.specialties.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>{" "}
        practising in{" "}
        <label className="sr-only" htmlFor="f-state">State</label>
        <select id="f-state" className={filters.state ? "set" : ""} value={filters.state ?? ""} onChange={(e) => set("state", e.target.value || null)}>
          <option value="">any state</option>
          {meta.data?.states.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        , where{" "}
        <label className="sr-only" htmlFor="f-reason">Reason</label>
        <select id="f-reason" className={filters.reason ? "set" : ""} value={filters.reason ?? ""} onChange={(e) => set("reason", e.target.value || null)}>
          <option value="">any measure</option>
          {meta.data?.reasons.map((r) => <option key={r} value={r}>{r}</option>)}
        </select>
        , ranked by{" "}
        <label className="sr-only" htmlFor="f-sort">Sort</label>
        <select id="f-sort" className={filters.sort !== "risk" ? "set" : ""} value={filters.sort} onChange={(e) => set("sort", e.target.value === "risk" ? null : e.target.value)}>
          {Object.entries(SORT_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        .
        {anySet && (
          <button type="button" className="reset" onClick={() => setParams(year ? { year: String(year) } : {})}>Clear</button>
        )}
      </form>

      <div className="desk-grid">
        <section aria-labelledby="wl-title">
          <div className="section-head" style={{ marginBottom: 8 }}>
            <h2 id="wl-title" style={{ fontSize: "var(--step-1)" }}>
              {work.data ? `${count(work.data.total)} ${filters.flagged_only ? "flagged" : "scored"} prescribers` : "Worklist"}
            </h2>
            <span className="muted" style={{ fontSize: "var(--step--1)" }}>
              Ticks: six measures against peers. <span style={{ color: "var(--far)" }}>Red</span> = more than 3 robust SDs above the median.
            </span>
          </div>
          <div className="sheet">
            {work.isLoading && <div style={{ padding: 16 }}><Loading lines={6} label="Loading the worklist" /></div>}
            {work.error && <Failed error={work.error} what="the worklist" />}
            {work.data && work.data.items.length === 0 && (
              <div className="empty">No prescribers match all of these. Widen one of the choices above.</div>
            )}
            {work.data && work.data.items.length > 0 && (
              <>
                <div className="table-wrap">
                  <table className="work">
                    <caption className="sr-only">Prescribers ranked by {SORT_LABEL[filters.sort]}</caption>
                    <thead>
                      <tr>
                        <th scope="col">Rank</th>
                        <th scope="col">Prescriber</th>
                        <th scope="col">Risk score</th>
                        <th scope="col">Against peers</th>
                        <th scope="col" style={{ textAlign: "right" }}>Drug cost</th>
                        <th scope="col">Main reason</th>
                      </tr>
                    </thead>
                    <tbody>
                      {work.data.items.map((it) => (
                        <tr key={it.prescriber_id} onClick={() => open(it.prescriber_id)}>
                          <td className="rank num">{it.risk_rank}</td>
                          <td className="who">
                            <Link to={`/prescriber/${it.prescriber_id}?year=${year ?? ""}`} className="mono" onClick={(e) => e.stopPropagation()}>
                              {it.prescriber_id}
                            </Link>
                            <div>{it.specialty}, {it.state}</div>
                            {it.excluded_after && <span className="tag-excl" title="Excluded by the HHS Inspector General after this year">Later excluded</span>}
                          </td>
                          <td className="score">
                            <span className="num" style={{ fontWeight: 700 }}>{it.risk_score.toFixed(1)}</span>
                            <div className="muted" style={{ fontSize: "var(--step--1)" }}>
                              {it.far_above ? `far above on ${it.far_above} of 6` : "unusual combination"}
                            </div>
                          </td>
                          <td><PeerGap item={it} /></td>
                          <td className="num" style={{ textAlign: "right" }}>{money(it.total_drug_cost)}</td>
                          <td className="why">{it.reasons?.split(";")[0] ?? <span className="muted">combination of measures</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="pager">
                  <span>Page {filters.page} of {count(pages)}</span>
                  <span style={{ display: "flex", gap: 8 }}>
                    <button disabled={filters.page <= 1} onClick={() => set("page", String(filters.page - 1))}>Previous</button>
                    <button disabled={filters.page >= pages} onClick={() => set("page", String(filters.page + 1))}>Next</button>
                  </span>
                </div>
              </>
            )}
          </div>
        </section>

        <aside aria-label="Patterns this year">
          {summary.data && (
            <>
              <div className="aside-block">
                <h3>What puts prescribers on the list</h3>
                <ul className="bars">
                  {summary.data.by_reason.map((r) => {
                    const max = summary.data.by_reason[0]?.prescribers || 1;
                    return (
                      <li key={r.reason}>
                        <button onClick={() => set("reason", r.reason)} aria-label={`Filter by: ${r.reason}`}>
                          <span className="line"><span>{r.reason}</span><span className="num">{count(r.prescribers)}</span></span>
                          <span className="track"><i style={{ width: `${(r.prescribers / max) * 100}%` }} /></span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
              <div className="aside-block">
                <h3>Specialties with the most outliers</h3>
                <p className="muted" style={{ fontSize: "var(--step--1)", margin: 0 }}>Share of each specialty's prescribers flagged (100+ prescribers)</p>
                <ul className="bars">
                  {summary.data.specialties.slice(0, 8).map((s) => {
                    const max = summary.data.specialties[0]?.flagged_rate || 1;
                    return (
                      <li key={s.specialty}>
                        <button onClick={() => set("specialty", s.specialty)} aria-label={`Filter by specialty ${s.specialty}`}>
                          <span className="line"><span>{s.specialty}</span><span className="num">{pct(s.flagged_rate)}</span></span>
                          <span className="track"><i style={{ width: `${(s.flagged_rate / max) * 100}%` }} /></span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            </>
          )}
        </aside>
      </div>
    </>
  );
}
