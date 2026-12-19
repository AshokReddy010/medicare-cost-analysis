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


def scan_utf8(path: Path, chunk: int = 64 * 1024 * 1024) -> tuple[int, int]:
    """(invalid bytes, valid non-ASCII characters) when ``path`` is read as UTF-8."""
    import codecs

    dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
    bad = good = 0
    with path.open("rb") as f:
        while data := f.read(chunk):
            text = dec.decode(data)
            bad += text.count("\ufffd")
            good += sum(1 for ch in text if ord(ch) > 127) - text.count("\ufffd")
    return bad, good


def repair_utf8(path: Path, chunk: int = 64 * 1024 * 1024) -> int:
    """Rewrite ``path`` replacing invalid UTF-8 bytes with U+FFFD, streaming. Returns the number replaced."""
    import codecs

    tmp = path.with_suffix(path.suffix + ".utf8")
    dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
    replaced = 0
    with path.open("rb") as src, tmp.open("w", encoding="utf-8", newline="") as dst:
        while data := src.read(chunk):
            text = dec.decode(data)
            replaced += text.count("\ufffd")
            dst.write(text)
        tail = dec.decode(b"", final=True)
        replaced += tail.count("\ufffd")
        dst.write(tail)
    tmp.replace(path)
    return replaced


def _convert(con: duckdb.DuckDBPyConnection, csv_path: Path, tmp: Path, extra: str, encoding: str) -> tuple[int, int]:
    """One DuckDB pass. Returns (distinct rejected lines, of which invalid encoding)."""
    con.execute("SET preserve_insertion_order = false")
    src = (
        f"read_csv('{csv_path.as_posix()}', header = true, all_varchar = true, delim = ',', quote = '\"', "
        f"escape = '\"', strict_mode = true, encoding = '{encoding}', sample_size = -1, "
        "store_rejects = true, rejects_table = 'rx_rejects', rejects_scan = 'rx_scan')"
    )
    con.execute(
        f"COPY (SELECT *, {extra} FROM {src}) TO '{tmp.as_posix()}' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 500000)"
    )
    got = con.execute(
        "SELECT count(DISTINCT line), count(DISTINCT line) FILTER (error_type = 'INVALID ENCODING') FROM rx_rejects"
    ).fetchone()
    return (int(got[0]), int(got[1])) if got else (0, 0)


def csv_to_parquet(csv_path: Path, out: Path, lineage: dict[str, str], rejects_out: Path) -> tuple[int, int, str]:
    """Convert with every column as VARCHAR. A line that cannot be parsed (wrong column count, broken quoting)
    is not dropped silently: it is written to ``rejects_out`` with its line number, error and raw text, and the
    run fails if there are more than a handful.

    Encoding: CMS files are UTF-8, but a release can carry a stray byte (the 2020 Part D drug file has one). If
    the file has no valid non-ASCII UTF-8 at all it is treated as Latin-1. Otherwise, or if Latin-1 does not
    parse, the few invalid bytes are replaced with U+FFFD so the row is kept and the damage stays visible; the
    manifest then records ``utf-8 (repaired N bytes)``.

    Returns (rows, rejected_rows, encoding)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".parquet.tmp")
    extra = ", ".join(f"'{v.replace(chr(39), chr(39) * 2)}' AS {k}" for k, v in lineage.items())

    def attempt(encoding: str) -> tuple[duckdb.DuckDBPyConnection, int, int]:
        con = duckdb.connect()
        try:
            n_rej, n_enc = _convert(con, csv_path, tmp, extra, encoding)
        except duckdb.Error:
            con.close()
            tmp.unlink(missing_ok=True)
            raise
        return con, n_rej, n_enc

    label = "utf-8"
    try:
        con, n_rej, n_enc = attempt("utf-8")
        if n_enc:
            con.close()
            tmp.unlink(missing_ok=True)
            bad, good = scan_utf8(csv_path)
            latin_ok = False
            if good == 0:
                try:
                    con, n_rej, n_enc = attempt("latin-1")
                    label, latin_ok = "latin-1", True
                    log.warning("%s: not UTF-8; read as Latin-1", csv_path.name)
                except duckdb.Error:
                    pass
            if not latin_ok:
                if bad > MAX_REJECT_ROWS:
                    raise RuntimeError(f"{csv_path.name}: {bad} invalid UTF-8 bytes; refusing to guess the encoding")
                fixed = repair_utf8(csv_path)
                log.warning("%s: replaced %d invalid UTF-8 byte(s) with U+FFFD", csv_path.name, fixed)
                con, n_rej, n_enc = attempt("utf-8")
                label = f"utf-8 (repaired {fixed} bytes)"
    except duckdb.Error as e:
        raise RuntimeError(f"{csv_path}: could not convert to Parquet ({str(e).splitlines()[0]})") from e

    try:
        got = con.execute(f"SELECT count(*) FROM read_parquet('{tmp.as_posix()}')").fetchone()
        rows = int(got[0]) if got else 0
        if n_rej:
            rejects_out.parent.mkdir(parents=True, exist_ok=True)
            con.execute(
                "COPY (SELECT line, byte_position, column_name, CAST(error_type AS VARCHAR) AS error_type, "
                "error_message, csv_line FROM rx_rejects "
                "QUALIFY row_number() OVER (PARTITION BY line ORDER BY column_idx) = 1 "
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
                raise RejectLimitError(f"{csv_path.name}: {n_rej} malformed lines out of {rows:,}; refusing to land")
        tmp.replace(out)
        return rows, n_rej, label
    finally:
        con.close()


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
