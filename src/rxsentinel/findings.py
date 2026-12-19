"""Write the README's findings block from the serving database, so every number in the README is computed.

python -m rxsentinel.findings data/serving.duckdb README.md
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import duckdb

START, END = "<!-- RX-FINDINGS:START -->", "<!-- RX-FINDINGS:END -->"


def _money(v: float) -> str:
    if v >= 1e9:
        return f"${v / 1e9:.1f} billion"
    if v >= 1e6:
        return f"${v / 1e6:.0f} million"
    return f"${v:,.0f}"


def findings(db: str) -> str:
    con = duckdb.connect(db, read_only=True)
    q = lambda sql, *p: con.execute(sql, list(p)).fetchall()  # noqa: E731
    years = [r[0] for r in q("select data_year from mart_year_summary order by 1")]
    y = years[-1]
    s = dict(
        zip(
            [d[0] for d in con.execute("select * from mart_year_summary where data_year = ?", [y]).description],
            q("select * from mart_year_summary where data_year = ?", y)[0],
            strict=True,
        )
    )
    reasons = q(
        "select trim(r), count(*) from mart_prescriber_year, unnest(string_split(reasons, ';')) t(r) "
        "where data_year = ? and is_flagged group by 1 order by 2 desc limit 2",
        y,
    )
    spec = q(
        "select specialty, flagged_rate from mart_specialty_year where data_year = ? and prescribers >= 1000 "
        "order by flagged_rate desc limit 1",
        y,
    )
    val = q(
        "select score, k, hits, precision_at_k, lift, base_rate, positives, prescribers from mart_validation "
        "where data_year = ? and score = 'combined' order by k",
        years[0],
    )
    lines = [f"## What the data shows ({years[0]}–{y})", ""]
    lines.append(
        f"- **{s['prescribers_flagged']:,} of {s['prescribers_scored']:,} prescribers stand far outside their peers in {y}.** "
        f"Together they account for {_money(s['flagged_drug_cost'])} of Part D drug cost, "
        f"{s['flagged_cost_share'] * 100:.1f}% of the spending scored, "
        f"from {s['prescribers_flagged'] / s['prescribers_scored'] * 100:.1f}% of prescribers."
    )
    if reasons:
        lines.append(
            "- **The most common reasons:** " + "; ".join(f"{r[0]} ({r[1]:,} prescribers)" for r in reasons) + "."
        )
    if spec:
        lines.append(
            f"- **Most concentrated in {spec[0][0]}**, where {spec[0][1] * 100:.1f}% of prescribers are flagged "
            "(specialties with at least 1,000 scored prescribers)."
        )
    if len(val) == 2:
        k100, k1000 = val
        lines.append(
            f"- **Validated against what happened next.** Of the {k1000[7]:,} prescribers scored on {years[0]} data, "
            f"{k1000[6]:,} ({k1000[5] * 100:.2f}%) were later excluded from Medicare by the HHS Inspector General. "
            f"Among the 1,000 highest scores, {k1000[2]:,} were: {k1000[4]:.1f}× the base rate. "
            "Most exclusions have nothing to do with prescribing, so this is triage, not detection."
        )
    try:
        study = q(
            "select brand, avg(att) filter (where event_time >= 0), bool_and(lo > 0) filter (where event_time >= 0), "
            "bool_or(lo > 0 or hi < 0) filter (where event_time < -1) from mart_causal group by 1"
        )
    except duckdb.Error:
        study = []
    if study:
        up = [r for r in study if r[2] and not r[3]]
        drift = [r for r in study if r[3]]
        if len(drift) > len(study) / 2:
            lines.append(
                f'- **Industry payments and prescribing: the honest answer is "not causally".** For {len(drift)} of the '
                f"{len(study)} most-promoted brands, doctors a maker went on to pay were already increasing their "
                "prescribing of the brand in the years *before* the first payment, relative to matched unpaid doctors. That "
                "violates the parallel-trends assumption, so the study reports the rise after payment as association only, "
                "and it suggests companies pay doctors whose prescribing is already growing."
            )
        else:
            lines.append(
                f"- **Industry payments and prescribing.** For {len(up)} of the {len(study)} most-promoted brands, a doctor's "
                "prescribing of the brand rose after the maker's first payment, compared with matched doctors who were never "
                "paid (difference-in-differences with flat pre-trends). Association that behaves like an effect; not proof."
            )
    lines += ["", "_Generated from the serving database by `rxsentinel.findings`._"]
    return "\n".join(lines)


def main() -> None:
    db, readme = sys.argv[1], Path(sys.argv[2])
    block = f"{START}\n{findings(db)}\n{END}"
    text = readme.read_text()
    text = re.sub(re.escape(START) + ".*?" + re.escape(END), block, text, flags=re.S) if START in text else text
    readme.write_text(text)
    print(block)


if __name__ == "__main__":
    main()
