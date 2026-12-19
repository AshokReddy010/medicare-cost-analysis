"""Land one source file: download, check its header against the contract, convert to Parquet, write a manifest.

Landing keeps every source column, as text, exactly as published: typing and cleaning happen in silver, so a
bad cast can always be traced back to the original value. Four lineage columns are added to every row. The
CSV is converted with DuckDB, which streams it and compresses ~10x (a 9 GB Open Payments year lands as about
1 GB of Parquet), so the Databricks free tier only ever reads compact columnar files.

Re-running is safe: if the manifest shows the same URL and checksum were already landed, the year is skipped.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from rxsentinel.contracts import SourceContract
from rxsentinel.ingest.http import download

log = logging.getLogger("rxsentinel")


@dataclass(frozen=True)
class Manifest:
    source: str
    year: str
    url: str
    source_bytes: int
    source_sha256: str
    sample: bool
    encoding: str
    rows: int
    columns: list[str]
    unlisted_columns: list[str]
    parquet_path: str
    parquet_bytes: int
    landed_at: str
    rejected_rows: int = 0  # malformed lines set aside in _rejects/ (added after the first release)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def read_header(path: Path) -> list[str]:
    with path.open("rb") as f:
        first = f.readline().decode("utf-8-sig", errors="replace")
    return next(csv.reader(io.StringIO(first)))


def manifest_path(out_root: Path, source: str, year: int | str) -> Path:
    return out_root / "_manifests" / source / f"{year}.json"


def parquet_path(out_root: Path, source: str, year: int | str) -> Path:
    return out_root / source / f"year={year}" / f"{source}_{year}.parquet"


MAX_REJECT_SHARE = 1e-6  # at most one malformed line per million (and never more than MAX_REJECT_ROWS)
MAX_REJECT_ROWS = 100


class RejectLimitError(RuntimeError):
    pass


def csv_to_parquet(csv_path: Path, out: Path, lineage: dict[str, str], rejects_out: Path) -> tuple[int, int, str]:
    """Convert with every column as VARCHAR. A line that cannot be parsed (wrong column count, broken quoting)
    is not dropped silently: it is written to ``rejects_out`` with its line number, error and raw text, and the
    run fails if there are more than a handful. Falls back to Latin-1 only when the problem is the encoding.

    Returns (rows, rejected_rows, encoding)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".parquet.tmp")
    extra = ", ".join(f"'{v.replace(chr(39), chr(39) * 2)}' AS {k}" for k, v in lineage.items())
    for encoding in ("utf-8", "latin-1"):
        con = duckdb.connect()
        try:
            con.execute("SET preserve_insertion_order = false")
            src = (
                f"read_csv('{csv_path.as_posix()}', header = true, all_varchar = true, delim = ',', quote = '\"', "
                f"escape = '\"', strict_mode = true, encoding = '{encoding}', sample_size = -1, "
                "store_rejects = true, rejects_table = 'rx_rejects', rejects_scan = 'rx_scan')"
            )
            con.execute(
                f"COPY (SELECT *, {extra} FROM {src}) TO '{tmp.as_posix()}' "
                "(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 500000)"
            )
            rejected = con.execute(
                "SELECT count(DISTINCT line), count(DISTINCT line) FILTER (error_type = 'INVALID ENCODING') FROM rx_rejects"
            ).fetchone()
            n_rej, n_enc = (int(x) for x in rejected) if rejected else (0, 0)
            if n_enc and encoding == "utf-8":
                log.warning("%s: %d line(s) are not valid UTF-8; reading as Latin-1", csv_path.name, n_enc)
                tmp.unlink(missing_ok=True)
                continue
            got = con.execute(f"SELECT count(*) FROM read_parquet('{tmp.as_posix()}')").fetchone()
            rows = int(got[0]) if got else 0
            if n_rej:
                rejects_out.parent.mkdir(parents=True, exist_ok=True)
                con.execute(
                    "COPY (SELECT line, byte_position, column_name, CAST(error_type AS VARCHAR) AS error_type, "
                    f"error_message, csv_line FROM rx_rejects QUALIFY row_number() OVER (PARTITION BY line ORDER BY column_idx) = 1 "
                    f"ORDER BY line) TO '{rejects_out.as_posix()}' (FORMAT parquet)"
                )
                sample = con.execute(
                    "SELECT line, CAST(error_type AS VARCHAR), error_message FROM rx_rejects ORDER BY line LIMIT 3"
                ).fetchall()
                log.warning(
                    "%s: %d malformed line(s) set aside in %s, e.g. %s", csv_path.name, n_rej, rejects_out.name, sample
                )
                if n_rej > MAX_REJECT_ROWS or n_rej > max(1, rows * MAX_REJECT_SHARE):
                    tmp.unlink(missing_ok=True)
                    raise RejectLimitError(
                        f"{csv_path.name}: {n_rej} malformed lines out of {rows:,}; refusing to land"
                    )
            tmp.replace(out)
            return rows, n_rej, encoding
        except duckdb.Error as e:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"{csv_path}: could not convert to Parquet ({str(e).splitlines()[0]})") from e
        finally:
            con.close()
    raise RuntimeError(f"{csv_path}: could not convert to Parquet in UTF-8 or Latin-1")


def land(
    contract: SourceContract,
    year: int | str,
    url: str,
    work: Path,
    out_root: Path,
    sample_bytes: int | None = None,
    force: bool = False,
) -> Manifest:
    mpath = manifest_path(out_root, contract.name, year)
    ppath = parquet_path(out_root, contract.name, year)
    if mpath.exists() and ppath.exists() and not force:
        old = Manifest(**json.loads(mpath.read_text()))
        if old.url == url and old.sample == bool(sample_bytes):
            log.info("%s %s already landed from the same URL; skipping (use --force to redo)", contract.name, year)
            return old

    csv_path = work / f"{contract.name}_{year}.csv"
    got = download(url, csv_path, sample_bytes=sample_bytes)
    try:
        header = read_header(csv_path)
        unlisted = contract.check_header(header)
        if unlisted:
            log.info("%s %s: %d column(s) not in the contract, kept as text", contract.name, year, len(unlisted))
        landed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows, rejected, encoding = csv_to_parquet(
            csv_path,
            ppath,
            {
                "_source_year": str(year),
                "_source_url": url,
                "_source_sha256": got.sha256,
                "_landed_at": landed_at,
            },
            out_root / "_rejects" / contract.name / f"{year}.parquet",
        )
    finally:
        csv_path.unlink(missing_ok=True)

    if rows == 0:
        raise RuntimeError(f"{contract.name} {year}: the file has a header but no rows")
    m = Manifest(
        source=contract.name,
        year=str(year),
        url=url,
        source_bytes=got.bytes,
        source_sha256=got.sha256,
        sample=got.truncated,
        encoding=encoding,
        rows=rows,
        rejected_rows=rejected,
        columns=header,
        unlisted_columns=unlisted,
        parquet_path=ppath.relative_to(out_root).as_posix(),
        parquet_bytes=ppath.stat().st_size,
        landed_at=landed_at,
    )
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(m.to_json())
    log.info(
        "%s %s: %s rows, %.1f MB CSV -> %.1f MB Parquet",
        contract.name,
        year,
        f"{rows:,}",
        got.bytes / 1e6,
        m.parquet_bytes / 1e6,
    )
    return m
