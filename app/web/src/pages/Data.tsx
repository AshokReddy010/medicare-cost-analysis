import { useQuality } from "../api";
import { Loading } from "../components/States";

const STEPS = [
  ["Land", "CMS, Open Payments and OIG files are discovered from the publishers' catalogs, checked against a data contract and landed as Parquet in a Unity Catalog volume. A corrupt line is set aside, never dropped silently."],
  ["Bronze", "Each file is appended to Delta exactly once, keyed by its checksum, with lineage columns on every row."],
  ["Silver", "Typed and validated. Rows that break a rule go to a quarantine table with the reason. Dates of birth become a birth year; street addresses are dropped."],
  ["Gold", "Peer benchmarks, risk scores and their validation, checked by Great Expectations before anything reads them."],
  ["Serve", "A de-identified export (salted pseudonyms, groups under 11 suppressed) is modelled with dbt into DuckDB for this app."],
];

export default function DataPage() {
  const q = useQuality();
  return (
    <>
      <h1 className="page-title">Where the numbers come from</h1>
      <p className="lede">
        Five years of public data: about 25 million prescriber-drug rows a year, 14 million industry payments a year and
        80,000 OIG exclusions, processed on Databricks with Spark and Delta Lake.
      </p>

      <section className="section" aria-labelledby="d1">
        <h2 id="d1">The pipeline</h2>
        <ol className="flow" style={{ padding: 0, marginTop: 16 }}>
          {STEPS.map(([t, d]) => (
            <li key={t} className="sheet"><b>{t}</b><small>{d}</small></li>
          ))}
        </ol>
      </section>

      <section className="section prose" aria-labelledby="d2">
        <h2 id="d2">Who sees what</h2>
        <p>
          Unity Catalog enforces three roles. <b>Analysts</b> see gold tables only, person names masked, and risk rows only for
          the states assigned to their group (a row filter). <b>Integrity investigators</b> see names and silver detail.
          <b> Engineers</b> see every layer, including quarantine. The masks and filters live on the tables, so every tool that
          reads them obeys the same rules. This public site is the analyst view, with pseudonyms instead of names.
        </p>
        <p>
          Provider reference data also arrives from a legacy Oracle system through a read-only, incremental extract. After every
          extract the migrated tables must reproduce Oracle's own row count and checksum exactly, or the run stops.
        </p>
      </section>

      <section className="section" aria-labelledby="d3">
        <h2 id="d3">Latest quality checks</h2>
        <div className="sheet table-wrap" style={{ marginTop: 12, padding: "4px 8px" }}>
          {q.isLoading ? <Loading /> : (
            <table className="plain">
              <thead><tr><th scope="col">Suite</th><th scope="col">Expectation</th><th scope="col">Result</th></tr></thead>
              <tbody>
                {q.data?.expectations.map((e, i) => (
                  <tr key={i}>
                    <td>{e.suite}</td>
                    <td style={{ textAlign: "left" }}><code className="mono" style={{ fontSize: "0.85em" }}>{e.expectation}</code></td>
                    <td className={e.success ? "ok" : "bad"}>{e.success ? "Passed" : "Failed"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </>
  );
}
