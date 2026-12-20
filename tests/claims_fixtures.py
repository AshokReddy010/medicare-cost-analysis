"""Hand-built RIF files for the claims tests.

The headers are CMS's real RIF layouts (tests/fixtures/claims_headers); the rows are invented beneficiaries,
each built to exercise one rule of the CMS-HCC model or the adherence measures. Diagnosis codes are picked from
the committed V28 mapping seed by the condition category they must produce, so the cases stay valid if the
seed is regenerated.
"""

from __future__ import annotations

import csv
from pathlib import Path

HEADERS = Path(__file__).parent / "fixtures" / "claims_headers"
SEEDS = Path(__file__).parents[1] / "claims" / "seeds" / "cms_hcc_v28"


def _mapping() -> list[dict[str, str]]:
    with (SEEDS / "icd10_cc_mapping.csv").open() as f:
        return list(csv.DictReader(f))


def code_for(cc: int, *, plain: bool = True, sex: int | None = None, mce_zero: bool = False) -> str:
    """An ICD-10 code mapping to ``cc`` alone. plain: no age/sex edits; sex/mce_zero pick a code with that edit."""
    rows = _mapping()
    multi = {r["icd10"] for r in rows if sum(1 for x in rows if x["icd10"] == r["icd10"]) > 1}
    for r in rows:
        if int(r["cc"]) != cc or r["icd10"] in multi:
            continue
        edits = [r["mce_min_age"], r["mce_max_age"], r["edit_min_age"], r["edit_max_age"], r["sex_edit"]]
        if sex is not None and r["sex_edit"] == str(sex) and not any(edits[:4]):
            return r["icd10"]
        if mce_zero and r["mce_min_age"] == "0" and r["mce_max_age"] == "0":
            return r["icd10"]
        if plain and sex is None and not mce_zero and not any(edits):
            return r["icd10"]
    raise LookupError(f"no suitable code for CC {cc}")


def code_with_sex_edit(sex: int) -> tuple[str, int]:
    for r in _mapping():
        if r["sex_edit"] == str(sex) and not any(
            [r["mce_min_age"], r["mce_max_age"], r["edit_min_age"], r["edit_max_age"]]
        ):
            return r["icd10"], int(r["cc"])
    raise LookupError("no sex-edited code")


def code_with_mce_age_zero() -> tuple[str, int]:
    for r in _mapping():
        if r["mce_min_age"] == "0" and r["mce_max_age"] == "0":
            return r["icd10"], int(r["cc"])
    raise LookupError("no newborn-only code")


def _header(kind: str) -> list[str]:
    return (HEADERS / f"{kind}.txt").read_text().strip().split("|")


def _write(path: Path, kind: str, rows: list[dict[str, str]]) -> None:
    cols = _header(kind)
    with path.open("w") as f:
        f.write("|".join(cols) + "\n")
        for r in rows:
            unknown = set(r) - set(cols)
            assert not unknown, f"{kind}: not RIF columns {unknown}"
            f.write("|".join(r.get(c, "") for c in cols) + "\n")


def bene(
    bene_id: str,
    birth: str,
    sex: int,
    orec: int,
    *,
    year: int = 2022,
    part_b_months: int = 12,
    dual: str = "NA",
    part_d: bool = True,
    esrd: bool = False,
) -> dict[str, str]:
    row = {
        "BENE_ID": bene_id,
        "BENE_ENROLLMT_REF_YR": str(year),
        "BENE_BIRTH_DT": birth,
        "SEX_IDENT_CD": str(sex),
        "ENTLMT_RSN_ORIG": str(orec),
        "ENTLMT_RSN_CURR": str(orec),
        "ESRD_IND": "Y" if esrd else "0",
        "STATE_CODE": "TX",
        "COUNTY_CD": "001",
        "BENE_HI_CVRAGE_TOT_MONS": "12",
        "BENE_SMI_CVRAGE_TOT_MONS": str(part_b_months),
        "BENE_HMO_CVRAGE_TOT_MONS": "0",
        "PTD_PLAN_CVRG_MONS": "12" if part_d else "0",
        "DUAL_ELGBL_MONS": "0" if dual == "NA" else "12",
    }
    for m in range(1, 13):
        mm = f"{m:02d}"
        row[f"MDCR_ENTLMT_BUYIN_IND_{mm}"] = "3" if m > 12 - part_b_months else "1"
        row[f"PTD_CNTRCT_ID_{mm}"] = "Z0001" if part_d else "0"
        row[f"DUAL_STUS_CD_{mm}"] = dual
    return row


def write_rif(
    raw: Path,
    benes: list[dict[str, str]],
    dx: dict[str, list[str]],
    pde: list[dict[str, str]] | None = None,
    stays: list[dict[str, str]] | None = None,
    hospice: list[str] | None = None,
) -> None:
    """dx: bene_id -> ICD-10 codes, written as one 2022 carrier claim per code (principal position)."""
    raw.mkdir(parents=True, exist_ok=True)
    years = sorted({b["BENE_ENROLLMT_REF_YR"] for b in benes})
    for y in years:
        _write(raw / f"beneficiary_{y}.csv", "beneficiary", [b for b in benes if b["BENE_ENROLLMT_REF_YR"] == y])
    carrier = []
    n = 0
    for bene_id, codes in dx.items():
        for code in codes:
            n += 1
            carrier.append(
                {
                    "BENE_ID": bene_id,
                    "CLM_ID": f"-9{n:08d}",
                    "LINE_NUM": "1",
                    "CLM_FROM_DT": "15-Mar-2022",
                    "CLM_THRU_DT": "15-Mar-2022",
                    "PRNCPAL_DGNS_CD": code,
                    "CLM_PMT_AMT": "50.00",
                    "LINE_NCH_PMT_AMT": "50.00",
                    "HCPCS_CD": "99213",
                }
            )
    _write(raw / "carrier.csv", "carrier", carrier)
    inpatient = []
    for i, s in enumerate(stays or []):
        inpatient.append(
            {
                "BENE_ID": s["bene_id"],
                "CLM_ID": f"-8{i:08d}",
                "CLM_FROM_DT": s["start"],
                "CLM_THRU_DT": s["end"],
                "CLM_ADMSN_DT": s["start"],
                "NCH_BENE_DSCHRG_DT": s["end"],
                "CLM_PMT_AMT": "9000.00",
                "PRNCPAL_DGNS_CD": "I10",
            }
        )
    _write(raw / "inpatient.csv", "inpatient", inpatient)
    _write(
        raw / "hospice.csv",
        "hospice",
        [
            {
                "BENE_ID": b,
                "CLM_ID": f"-7{i:08d}",
                "CLM_FROM_DT": "01-Jun-2022",
                "CLM_THRU_DT": "30-Jun-2022",
                "CLM_PMT_AMT": "100.00",
            }
            for i, b in enumerate(hospice or [])
        ],
    )
    for kind in ("outpatient", "snf", "hha", "dme"):
        _write(raw / f"{kind}.csv", kind, [])
    _write(raw / "pde.csv", "pde", pde or [])


def fill(pde_id: str, bene_id: str, date: str, ndc: str, days: int) -> dict[str, str]:
    return {
        "PDE_ID": pde_id,
        "BENE_ID": bene_id,
        "SRVC_DT": date,
        "PROD_SRVC_ID": ndc,
        "DAYS_SUPLY_NUM": str(days),
        "QTY_DSPNSD_NUM": str(days),
        "TOT_RX_CST_AMT": "10.00",
        "FILL_NUM": "1",
    }
