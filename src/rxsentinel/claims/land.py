"""Download the CMS synthetic claims files, verify them, and land them as Parquet.

The files are CMS Research Identifiable File (RIF) layouts: pipe-delimited text with a header row, one file per
claim type plus one beneficiary file per year. Landing keeps every column as text, exactly as published, and
adds the source file name; typing happens in the dbt staging models, where a failed cast is counted and tested
instead of silently becoming NULL here.

Every download is checked against the SHA-256 pinned in ``sources.yml``. CMS notes the synthetic data "may change
without notice"; a changed file stops the build so results never shift without a reviewed change.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import Any

import duckdb
import yaml

log = logging.getLogger("rxsentinel")

CLAIM_FILES = ("inpatient", "outpatient", "carrier", "snf", "hospice", "hha", "dme")
BENEFICIARY_RE = re.compile(r"beneficiary_(\d{4})\.csv$")


class ChecksumError(RuntimeError):
    pass


class ContractError(RuntimeError):
    pass


def load_sources() -> dict[str, Any]:
    text = resources.files("rxsentinel.claims").joinpath("sources.yml").read_text()
    return dict(yaml.safe_load(text))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def verify(path: Path, expected: str) -> None:
    got = sha256(path)
    if got != expected:
        raise ChecksumError(f"{path.name}: sha256 {got} does not match the pinned {expected}; review the new file")


def fetch(raw_dir: Path) -> None:
    """Download and unpack the pinned synthetic claims files into ``raw_dir`` (skips files already verified)."""
    from rxsentinel.ingest.http import download

    spec = load_sources()["synthetic_claims"]
    raw_dir.mkdir(parents=True, exist_ok=True)
    for name, f in spec["files"].items():
        target = raw_dir / (f"{name}.zip" if f["path"].endswith(".zip") else Path(f["path"]).name)
        if not (target.exists() and sha256(target) == f["sha256"]):
            download(f"{spec['base_url']}/{f['path']}", target)
        verify(target, f["sha256"])
        if target.suffix == ".zip":
            with zipfile.ZipFile(target) as z:
                z.extractall(raw_dir)
        log.info("verified %s", target.name)


def read_header(path: Path) -> list[str]:
    with path.open("rb") as f:
        return f.readline().decode("utf-8-sig").rstrip("\r\n").split("|")


def check_header(kind: str, header: list[str], required: dict[str, list[str]]) -> None:
    missing = [c for c in required[kind] if c not in header]
    if missing:
        raise ContractError(f"{kind}: required columns missing from the source file: {missing}")
    if len(set(header)) != len(header):
        raise ContractError(f"{kind}: duplicate column names in the header")


@dataclass(frozen=True)
class Landed:
    kind: str
    files: list[str]
    rows: int
    columns: int
    parquet: str


def _copy(con: duckdb.DuckDBPyConnection, sources: list[Path], out: Path) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    files = [str(p) for p in sources]
    # strict_mode: a line with the wrong number of fields is an error, not a shifted row
    con.execute(
        f"""copy (select *, parse_filename(filename) as _source_file
                  from read_csv(?, delim='|', header=true, all_varchar=true, quote='', strict_mode=true,
                                filename=true, union_by_name=true)) to '{out}' (format parquet, compression zstd)""",
        [files],
    )
    return int(con.execute(f"select count(*) from read_parquet('{out}')").fetchone()[0])  # type: ignore[index]


def land(raw_dir: Path, out_dir: Path) -> list[Landed]:
    """Land beneficiary years and every claim file from ``raw_dir`` into ``out_dir`` as Parquet."""
    required = load_sources()["required_columns"]
    con = duckdb.connect()
    landed: list[Landed] = []

    bene = sorted(p for p in raw_dir.iterdir() if BENEFICIARY_RE.search(p.name))
    if not bene:
        raise ContractError(f"no beneficiary_<year>.csv files in {raw_dir}")
    for p in bene:
        check_header("beneficiary", read_header(p), required)
    jobs: list[tuple[str, list[Path]]] = [("beneficiary", bene)]
    for kind in (*CLAIM_FILES, "pde"):
        p = raw_dir / f"{kind}.csv"
        if not p.exists():
            raise ContractError(f"{kind}.csv is missing from {raw_dir}")
        check_header(kind, read_header(p), required)
        jobs.append((kind, [p]))

    for kind, files in jobs:
        out = out_dir / f"{kind}.parquet"
        rows = _copy(con, files, out)
        cols = len(con.execute(f"describe select * from read_parquet('{out}')").fetchall())
        landed.append(Landed(kind, [p.name for p in files], rows, cols, str(out)))
        log.info("landed %s: %s rows", kind, f"{rows:,}")

    manifest = {
        "landed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": [asdict(x) for x in landed],
    }
    (out_dir / "_manifest.json").write_text(json.dumps(manifest, indent=2))
    return landed
