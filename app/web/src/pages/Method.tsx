import { useValidation, type ValidationRow } from "../api";
import { Failed, Loading } from "../components/States";
import { count, pct } from "../format";

const SCORE_LABEL: Record<ValidationRow["score"], string> = {
  combined: "Combined score",
  peer_z: "Peer z-scores alone",
  isolation_forest: "Isolation forest alone",
};

function Validation() {
  const v = useValidation();
  if (v.isLoading) return <Loading lines={5} />;
  if (v.error || !v.data) return <Failed error={v.error} what="validation results" />;
  const years = [...new Set(v.data.rows.map((r) => r.data_year))];
  return (
    <div className="table-wrap sheet" style={{ padding: "4px 8px" }}>
      <table className="plain">
        <caption className="sr-only">Precision and lift of each score against later OIG exclusions</caption>
        <thead>
          <tr>
            <th scope="col">Feature year</th>
            <th scope="col">Score</th>
            <th scope="col">Later excluded (base rate)</th>
            <th scope="col">Hits in top 100</th>
            <th scope="col">Hits in top 1,000</th>
            <th scope="col">Lift at 1,000</th>
          </tr>
        </thead>
        <tbody>
          {years.flatMap((y) =>
            (["combined", "peer_z", "isolation_forest"] as const).map((s) => {
              const k100 = v.data.rows.find((r) => r.data_year === y && r.score === s && r.k === 100);
              const k1000 = v.data.rows.find((r) => r.data_year === y && r.score === s && r.k === 1000);
              if (!k100 || !k1000) return null;
              return (
                <tr key={`${y}-${s}`}>
                  <td>{s === "combined" ? <b>{y}</b> : ""}</td>
                  <td>{SCORE_LABEL[s]}</td>
                  <td className="num">{count(k100.positives)} of {count(k100.prescribers)} ({pct(k100.base_rate, 2)})</td>
                  <td className="num">{count(k100.hits)}</td>
                  <td className="num">{count(k1000.hits)}</td>
                  <td className={`num${s === "combined" ? " lift" : ""}`}>{k1000.lift == null ? "—" : `${k1000.lift.toFixed(1)}×`}</td>
                </tr>
              );
            }),
          )}
        </tbody>
      </table>
    </div>
  );
}

export default function Method() {
  return (
    <>
      <h1 className="page-title">How a prescriber ends up on the list</h1>
      <p className="lede">
        Every prescriber is compared only with prescribers like them: same specialty, same state, same year. A cardiologist
        is never measured against a dentist.
      </p>

      <section className="section prose" aria-labelledby="m1">
        <h2 id="m1">1. Six measures, against peers</h2>
        <p>
          For each prescriber and year we compute drug cost per patient, brand-name share where a generic exists, opioid
          share, long-acting opioid share, days supplied per claim, and industry payments received (from CMS Open Payments).
        </p>
        <p>
          Each measure becomes a <b>robust z-score</b>: distance from the peer median, in units of the median absolute
          deviation. Unlike a mean and standard deviation, a handful of extreme prescribers cannot hide each other by
          inflating the spread.
        </p>
        <div className="formula">z = (x − median<sub>peers</sub>) / (1.4826 × MAD<sub>peers</sub>)</div>
        <p style={{ marginTop: 14 }}>
          Dollar amounts (cost per patient, industry payments) are compared on a log scale: a $5,000 speaker fee against a
          $15 lunch is unusual, but not "300 times" more unusual than everything else. Where most peers share one value
          (most receive no payments at all) the median absolute deviation is zero, so the spread falls back to the mean
          absolute deviation. This change, made after the first run on real data, more than doubled the validation lift
          below.
        </p>
        <p>
          Peer groups with fewer than 30 prescribers fall back to the national specialty group. Prescribers with fewer than
          50 claims are not scored, because a handful of prescriptions says little.
        </p>
      </section>

      <section className="section prose" aria-labelledby="m2">
        <h2 id="m2">2. Two views of "unusual"</h2>
        <p>
          The <b>peer score</b> is a weighted sum of the positive z-scores, capped at 10 so one absurd value cannot dominate.
          Opioid measures weigh 1.5, days per claim 0.5, the rest 1. Only the risky direction counts: a prescriber with
          unusually <i>low</i> costs is not a concern.
        </p>
        <p>
          An <b>isolation forest</b>, fitted per year on the same z-scores, catches unusual <i>combinations</i> that no single
          measure reveals. The final risk score is the average of the two percentile ranks, from 0 to 100. A risk score of 99 or more, roughly the top 1% of each year, is flagged.
        </p>
      </section>

      <section className="section" aria-labelledby="m3">
        <div className="prose">
          <h2 id="m3">3. Does it find anything real?</h2>
          <p>
            The only public ground truth is the HHS Inspector General's exclusion list. The test respects time: measures from
            year <i>t</i> are checked against exclusions dated <i>after</i> year <i>t</i>, and anyone already excluded is left
            out. Lift is precision divided by the base rate: how many times better than picking prescribers at random.
          </p>
          <p>
            Read these numbers modestly. Exclusions are rare, many have nothing to do with prescribing (licence loss, patient
            abuse), and OIG removes reinstated people from its list. A score that finds even a few of them far more often
            than chance is doing useful triage, not detecting fraud.
          </p>
        </div>
        <div style={{ marginTop: 16 }}><Validation /></div>
      </section>
    </>
  );
}
