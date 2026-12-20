"""Export the claims warehouse as FHIR R4 resources in Bulk Data (NDJSON) format.

The mapping follows the shape CMS's own Blue Button 2.0 API uses for the same RIF fields: a Patient per
beneficiary, a Coverage per Medicare part, and an ExplanationOfBenefit (EOB) per adjudicated claim, typed as
institutional (inpatient, outpatient), professional (carrier) or pharmacy (Part D events). Codes use the
standard systems: ICD-10-CM for diagnoses, HCPCS/CPT for services, NUBC revenue codes, NDC for drugs.

Output is one NDJSON file per resource type, the layout of the FHIR Bulk Data ``$export`` operation, for a
deterministic sample of beneficiaries (all of their claims in the window). The files are validated in CI with
the official HL7 FHIR validator against the R4 core specification.

    python -m rxsentinel.claims.fhir --db data/claims/claims.duckdb --landing data/claims/landing --out data/claims/fhir
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
NDC = "http://hl7.org/fhir/sid/ndc"
NPI = "http://hl7.org/fhir/sid/us-npi"
HCPCS = "https://bluebutton.cms.gov/resources/codesystem/hcpcs"
REVENUE = "https://www.nubc.org/CodeSystem/RevenueCodes"
BENE_ID = "https://bluebutton.cms.gov/resources/variables/bene_id"
CLAIM_TYPE = "http://terminology.hl7.org/CodeSystem/claim-type"
ADJUDICATION = "http://terminology.hl7.org/CodeSystem/adjudication"
DX_TYPE = "http://terminology.hl7.org/CodeSystem/ex-diagnosistype"
PAYOR = {"reference": "Organization/cms", "display": "Centers for Medicare and Medicaid Services"}

EOB_TYPE = {"inpatient": "institutional", "outpatient": "institutional", "carrier": "professional", "pde": "pharmacy"}


def icd10_display(code: str) -> str:
    """ICD-10-CM codes are stored without the dot in RIF files; FHIR expects the published form (E11.9)."""
    return code if len(code) <= 3 else f"{code[:3]}.{code[3:]}"


def money(v: Decimal | float | None) -> dict[str, Any] | None:
    return None if v is None else {"value": float(v), "currency": "USD"}


def iso(d: date | None) -> str | None:
    return None if d is None else d.isoformat()


def _clean(obj: Any) -> Any:
    """Drop empty values: FHIR forbids empty strings, arrays and objects."""
    if isinstance(obj, dict):
        out = {k: _clean(v) for k, v in obj.items()}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    if isinstance(obj, list):
        return [x for x in (_clean(v) for v in obj) if x not in (None, "", [], {})]
    return obj


def patient(row: dict[str, Any], updated: str) -> dict[str, Any]:
    return _clean(
        {
            "resourceType": "Patient",
            "id": row["bene_id"],
            "meta": {"lastUpdated": updated},
            "identifier": [{"system": BENE_ID, "value": row["bene_id"]}],
            "gender": {1: "male", 2: "female"}.get(row["sex"], "unknown"),
            "birthDate": iso(row["birth_date"]),
            "address": [{"state": row["state_code"]}] if row["state_code"] else [],
        }
    )


def coverage(bene_id: str, part: str, active: bool, updated: str) -> dict[str, Any]:
    return {
        "resourceType": "Coverage",
        "id": f"part-{part.lower()}-{bene_id}",
        "meta": {"lastUpdated": updated},
        "status": "active" if active else "cancelled",
        "subscriberId": bene_id,
        "beneficiary": {"reference": f"Patient/{bene_id}"},
        "relationship": {
            "coding": [{"system": "http://terminology.hl7.org/CodeSystem/subscriber-relationship", "code": "self"}]
        },
        "payor": [PAYOR],
        "class": [
            {
                "type": {
                    "coding": [{"system": "http://terminology.hl7.org/CodeSystem/coverage-class", "code": "plan"}]
                },
                "value": f"Part {part}",
                "name": f"Medicare Part {part}",
            }
        ],
    }


def eob(header: dict[str, Any], dx: list[str], items: list[dict[str, Any]], updated: str) -> dict[str, Any]:
    kind = header["claim_type"]
    diagnoses = [
        {
            "sequence": i,
            "diagnosisCodeableConcept": {"coding": [{"system": ICD10CM, "code": icd10_display(code)}]},
            "type": [
                {
                    "coding": [
                        {
                            "system": DX_TYPE,
                            "code": "principal" if i == 1 and code == header.get("principal_dx") else "clinical",
                        }
                    ]
                }
            ],
        }
        for i, code in enumerate(dx, start=1)
    ]
    provider = (
        {"identifier": {"system": NPI, "value": header["provider_npi"]}}
        if header.get("provider_npi")
        else {"display": "Unknown provider"}
    )
    resource = {
        "resourceType": "ExplanationOfBenefit",
        "id": f"{kind}-{header['claim_id']}",
        "meta": {"lastUpdated": updated},
        "identifier": [
            {
                "system": f"https://bluebutton.cms.gov/resources/variables/{'pde_id' if kind == 'pde' else 'clm_id'}",
                "value": header["claim_id"],
            }
        ],
        "status": "active",
        "type": {"coding": [{"system": CLAIM_TYPE, "code": EOB_TYPE[kind]}], "text": kind},
        "use": "claim",
        "patient": {"reference": f"Patient/{header['bene_id']}"},
        "billablePeriod": {"start": iso(header["from_date"]), "end": iso(header["thru_date"])},
        "created": f"{iso(header['thru_date'] or header['from_date'])}T00:00:00Z",
        "insurer": PAYOR,
        "provider": provider,
        "outcome": "complete",
        "insurance": [
            {
                "focal": True,
                "coverage": {
                    "reference": f"Coverage/part-{'d' if kind == 'pde' else ('a' if kind == 'inpatient' else 'b')}-{header['bene_id']}"
                },
            }
        ],
        "diagnosis": diagnoses,
        "item": items,
        "total": [
            {
                "category": {"coding": [{"system": ADJUDICATION, "code": "benefit"}]},
                "amount": money(header["medicare_paid"]),
            }
        ]
        if header.get("medicare_paid") is not None
        else [],
        "payment": {"amount": money(header["medicare_paid"])} if header.get("medicare_paid") is not None else {},
    }
    if header.get("days_supply"):
        resource["supportingInfo"] = [
            {
                "sequence": 1,
                "category": {
                    "coding": [
                        {"system": "http://terminology.hl7.org/CodeSystem/claiminformationcategory", "code": "info"}
                    ],
                    "text": "days supply",
                },
                "valueQuantity": {
                    "value": header["days_supply"],
                    "unit": "days",
                    "system": "http://unitsofmeasure.org",
                    "code": "d",
                },
            }
        ]
    return _clean(resource)


def _rows(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any]) -> Iterator[dict[str, Any]]:
    cur = con.execute(sql, params)
    cols = [c[0] for c in cur.description]
    while batch := cur.fetchmany(5000):
        for r in batch:
            yield dict(zip(cols, r, strict=True))


def export(db: Path, landing: Path, out: Path, members: int, year_from: int, year_to: int) -> dict[str, int]:
    con = duckdb.connect(str(db), read_only=True)
    con.execute("set enable_progress_bar = false")
    updated = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    ids = [
        r[0]
        for r in con.execute(
            "select distinct bene_id from stg_beneficiary order by hash(bene_id) limit ?", [members]
        ).fetchall()
    ]
    con.execute("create temp table ids as select unnest(?) as bene_id", [ids])
    out.mkdir(parents=True, exist_ok=True)
    counts: Counter[str] = Counter()

    def write(name: str, resources: Iterator[dict[str, Any]]) -> None:
        with (out / f"{name}.ndjson").open("w") as f:
            for r in resources:
                f.write(json.dumps(r, separators=(",", ":")) + "\n")
                counts[name] += 1

    write(
        "Organization",
        iter(
            [
                {
                    "resourceType": "Organization",
                    "id": "cms",
                    "meta": {"lastUpdated": updated},
                    "active": True,
                    "name": PAYOR["display"],
                }
            ]
        ),
    )
    write(
        "Patient",
        (
            patient(r, updated)
            for r in _rows(
                con,
                """select bene_id, arg_max(birth_date, enrollment_year) as birth_date, arg_max(sex, enrollment_year) as sex,
                          arg_max(state_code, enrollment_year) as state_code
                   from stg_beneficiary where bene_id in (select bene_id from ids) group by 1 order by 1""",
                [],
            )
        ),
    )

    def coverages() -> Iterator[dict[str, Any]]:
        sql = """select bene_id, bool_or(has_part_a), bool_or(has_part_b), bool_or(has_part_d)
                 from stg_member_month where bene_id in (select bene_id from ids) and enrollment_year = ?
                 group by 1 order by 1"""
        for bene_id, a, b, d in con.execute(sql, [year_to]).fetchall():
            for part, active in (("A", a), ("B", b), ("D", d)):
                yield coverage(bene_id, part, bool(active), updated)

    write("Coverage", coverages())

    lp = lambda name: f"read_parquet('{landing}/{name}.parquet')"  # noqa: E731
    dx = {
        (t, c): codes
        for t, c, codes in con.execute(
            """select claim_type, claim_id, list(icd10 order by icd10) from stg_claim_diagnosis
               where bene_id in (select bene_id from ids) and claim_type in ('inpatient','outpatient','carrier')
                 and year(from_date) between ? and ? group by 1, 2""",
            [year_from, year_to],
        ).fetchall()
    }
    items: dict[tuple[str, str], list[dict[str, Any]]] = {}
    line_sql = {
        "carrier": f"""select CLM_ID, cast(LINE_NUM as integer), HCPCS_CD, null, try_strptime(LINE_1ST_EXPNS_DT, '%d-%b-%Y')::date,
                              try_cast(LINE_NCH_PMT_AMT as decimal(14,2)) from {lp("carrier")}""",
        "outpatient": f"""select CLM_ID, cast(CLM_LINE_NUM as integer), HCPCS_CD, REV_CNTR, try_strptime(REV_CNTR_DT, '%d-%b-%Y')::date,
                                 try_cast(REV_CNTR_PMT_AMT_AMT as decimal(14,2)) from {lp("outpatient")}""",
        "inpatient": f"""select CLM_ID, cast(CLM_LINE_NUM as integer), HCPCS_CD, REV_CNTR, null::date, null::decimal(14,2) from {lp("inpatient")}""",
    }
    for kind, sql in line_sql.items():
        q = f"select * from ({sql}) l where CLM_ID in (select claim_id from stg_claim_header where claim_type = ? and bene_id in (select bene_id from ids) and year(from_date) between ? and ?)"
        for clm, seq, hcpcs, rev, served, paid in con.execute(q, [kind, year_from, year_to]).fetchall():
            codes = []
            if rev:
                codes.append({"system": REVENUE, "code": rev})
            if hcpcs:
                codes.append({"system": HCPCS, "code": hcpcs})
            item = {
                "sequence": int(seq) if seq else len(items.get((kind, clm), [])) + 1,
                "productOrService": {"coding": codes} if codes else {"text": "not coded"},
                "servicedDate": iso(served),
                "adjudication": [
                    {"category": {"coding": [{"system": ADJUDICATION, "code": "benefit"}]}, "amount": money(paid)}
                ]
                if paid is not None
                else [],
            }
            items.setdefault((kind, clm), []).append(item)

    def eobs() -> Iterator[dict[str, Any]]:
        sql = """select h.claim_type, h.claim_id, h.bene_id, h.from_date, h.thru_date, h.medicare_paid, h.principal_dx,
                        h.provider_npi, null as days_supply
                 from stg_claim_header h
                 where h.claim_type in ('inpatient', 'outpatient', 'carrier') and h.bene_id in (select bene_id from ids)
                   and year(h.from_date) between ? and ? order by 1, 2"""
        for h in _rows(con, sql, [year_from, year_to]):
            codes = dx.get((h["claim_type"], h["claim_id"]), [])
            if h["principal_dx"] in codes:  # principal diagnosis first
                codes = [h["principal_dx"]] + [c for c in codes if c != h["principal_dx"]]
            lines = sorted(items.get((h["claim_type"], h["claim_id"]), []), key=lambda x: x["sequence"])
            for i, line in enumerate(lines, start=1):
                line["sequence"] = i
            yield eob(h, codes, lines, updated)
        pde_sql = """select 'pde' as claim_type, pde_id as claim_id, bene_id, fill_date as from_date, fill_date as thru_date,
                            plan_paid as medicare_paid, null as principal_dx, null as provider_npi, days_supply, ndc, quantity
                     from stg_pde where bene_id in (select bene_id from ids) and year(fill_date) between ? and ? order by pde_id"""
        for h in _rows(con, pde_sql, [year_from, year_to]):
            item = {
                "sequence": 1,
                "productOrService": {"coding": [{"system": NDC, "code": h["ndc"]}]},
                "servicedDate": iso(h["from_date"]),
                "quantity": {"value": h["quantity"]} if h["quantity"] is not None else {},
            }
            yield eob(h, [], [item], updated)

    write("ExplanationOfBenefit", eobs())
    summary = dict(counts)
    (out / "_export.json").write_text(
        json.dumps({"members": len(ids), "years": [year_from, year_to], "resources": summary}, indent=2)
    )
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--landing", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--members", type=int, default=250)
    ap.add_argument("--from-year", type=int, default=2022)
    ap.add_argument("--to-year", type=int, default=2022)
    a = ap.parse_args()
    print(json.dumps(export(Path(a.db), Path(a.landing), Path(a.out), a.members, a.from_year, a.to_year)))


if __name__ == "__main__":
    main()
