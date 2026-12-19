"""Turn CMS's official CMS-HCC V28 model files into dbt seeds.

CMS ships the model as a Python package whose tables are wide CSVs built for pandas (one column per segment, one
column per excluded HCC, age rules as text such as ``9 <= age <= 64``). The SQL implementation needs them long and
typed, so this module reshapes them without changing a value:

- hierarchy: one row per (HCC, HCC it excludes)
- relative factors: one row per (variable, segment, coefficient), blanks dropped (a blank means "not in this
  segment", which the CMS software also skips)
- age rules: parsed into inclusive integer bounds, checked against CMS's own rule evaluator in the tests

The seeds are committed, so a model update shows up as a reviewable diff. ``check`` re-derives them from the
pinned CMS zip and fails if the committed files have drifted.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

SEGMENTS_CE = [
    "COMMUNITY_NA",
    "COMMUNITY_PBA",
    "COMMUNITY_FBA",
    "COMMUNITY_ND",
    "COMMUNITY_PBD",
    "COMMUNITY_FBD",
    "INSTITUTIONAL",
]
SEGMENTS_NE = ["NE", "NE_SNP"]
INTERNAL = "software/CMS_HCC_v28/data/input/internal/"

_RULE_PATTERNS: list[tuple[re.Pattern[str], Callable[..., tuple[int | None, int | None]]]] = [
    (re.compile(r"^(\d+)\s*<=\s*age\s*<=\s*(\d+)$"), lambda a, b: (int(a), int(b))),
    (re.compile(r"^age\s*>=\s*(\d+)$"), lambda a: (int(a), None)),
    (re.compile(r"^age\s*>\s*(\d+)$"), lambda a: (int(a) + 1, None)),
    (re.compile(r"^age\s*<=\s*(\d+)$"), lambda a: (None, int(a))),
    (re.compile(r"^age\s*<\s*(\d+)$"), lambda a: (None, int(a) - 1)),
    (re.compile(r"^age\s*=\s*(\d+)$"), lambda a: (int(a), int(a))),
    (re.compile(r"^age\s*(\d+)\s*\+$"), lambda a: (int(a), None)),
]


def parse_age_rule(rule: str | None) -> tuple[int | None, int | None]:
    """Inclusive (min, max) integer age bounds for a CMS age condition; (None, None) when there is no rule."""
    if rule is None or not str(rule).strip():
        return (None, None)
    text = str(rule).strip().lower()
    for pattern, build in _RULE_PATTERNS:
        m = pattern.match(text)
        if m:
            return build(*m.groups())
    raise ValueError(f"unrecognised CMS age rule: {rule!r}")


def _read(z: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    text = z.read(INTERNAL + name).decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def _num(x: str) -> str:
    return "" if x is None or str(x).strip() == "" else str(int(float(x)))


def _write(path: Path, header: list[str], rows: Sequence[Sequence[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(["" if v is None else v for v in r] for r in rows)


def _hcc(x: str) -> int:
    return int(float(str(x).strip().upper().removeprefix("HCC")))


def build_seeds(package_zip: Path, out_dir: Path) -> list[Path]:
    """Write the V28 seeds from the inner CMS package zip (``CMS_HCC_v28_2026_T_package_v3.zip``)."""
    written: list[Path] = []
    with zipfile.ZipFile(package_zip) as z:
        mapping = _read(z, "ICD10_CC_mappings_CMS_HCC_2026_v28.csv")
        rows: list[list[Any]] = []
        for r in mapping:
            mce = parse_age_rule(r["MCE_AGE_CONDITION"])
            edit = parse_age_rule(r["AGE_EDIT_CONDITION"])
            rows.append([r["ICD10"].strip(), _num(r["CC"]), *mce, *edit, _num(r["SEX_EDIT_CONDITION"])])
        rows.sort(key=lambda x: (str(x[0]), int(str(x[1]))))
        p = out_dir / "icd10_cc_mapping.csv"
        _write(p, ["icd10", "cc", "mce_min_age", "mce_max_age", "edit_min_age", "edit_max_age", "sex_edit"], rows)
        written.append(p)

        hier: list[list[Any]] = []
        for r in _read(z, "V28_HCC_Hierarchies.csv"):
            hcc = _hcc(r["HCC"])
            secondaries = [v for k, v in r.items() if k != "HCC" and v and v.strip()]
            if not secondaries:
                hier.append([hcc, ""])
            hier.extend([hcc, _hcc(s)] for s in secondaries)
        p = out_dir / "hierarchy.csv"
        _write(p, ["hcc", "excluded_hcc"], hier)
        written.append(p)

        for fname, segments, out in (
            ("V28_CE_Relative_Factors.csv", SEGMENTS_CE, "ce_relative_factors.csv"),
            ("V28_NE_Relative_Factors.csv", SEGMENTS_NE, "ne_relative_factors.csv"),
        ):
            long: list[list[Any]] = []
            for r in _read(z, fname):
                var = (r.get("Variable") or "").strip()
                if not var:
                    continue
                for seg in segments:
                    v = (r.get(seg) or "").strip()
                    if v:
                        long.append([var, seg, float(v)])
            p = out_dir / out
            _write(p, ["variable", "segment", "coefficient"], long)
            written.append(p)

        cats: list[list[Any]] = []
        for r in _read(z, "V28_Diagnosis_Categories.csv"):
            cat = r["diag_category"].strip()
            cats.extend([cat, _hcc(v)] for k, v in r.items() if k != "diag_category" and v and v.strip())
        p = out_dir / "diagnosis_categories.csv"
        _write(p, ["category", "hcc"], cats)
        written.append(p)

        inter = [
            [r["interaction"].strip(), r["var_1"].strip(), r["var_2"].strip()]
            for r in _read(z, "V28_Interactions.csv")
            if r["interaction"]
        ]
        p = out_dir / "interactions.csv"
        _write(p, ["interaction", "var_1", "var_2"], inter)
        written.append(p)
    return written


def inner_package(outer_zip: Path, name: str, dest: Path) -> Path:
    """Extract the model package (a zip inside CMS's download zip)."""
    with zipfile.ZipFile(outer_zip) as z:
        dest.write_bytes(z.read(name))
    return dest
