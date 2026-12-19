"""Ingest tests. No network: a local HTTP server stands in for the publishers, including one that drops the
connection mid-file and one that ignores Range requests."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from rxsentinel.contracts import ContractError, load_contracts
from rxsentinel.ingest import discover as disc
from rxsentinel.ingest.http import download
from rxsentinel.ingest.land import land

LEIE = (
    "LASTNAME,FIRSTNAME,MIDNAME,BUSNAME,GENERAL,SPECIALTY,UPIN,NPI,DOB,ADDRESS,CITY,STATE,ZIP,EXCLTYPE,EXCLDATE,"
    "REINDATE,WAIVERDATE,WVRSTATE\n"
    '"DOE","JANE","","","IND- LIC HC SERV PRO","NURSE/NURSES AIDE","","1234567893","19700101","1 MAIN ST",'
    '"AUSTIN","TX","78701","1128b4","20210415","00000000","00000000",""\n'
    '"","","","ACME HOME CARE, INC","OTHER BUSINESS","HOME HEALTH AGENCY","","0000000000","","2 ELM ST",'
    '"MIAMI","FL","33101","1128a1","20190301","00000000","00000000",""\n'
)


class _Handler(http.server.BaseHTTPRequestHandler):
    files: dict[str, bytes] = {}
    flaky: dict[str, int] = {}  # path -> bytes to send before dropping, first time only
    no_range: set[str] = set()

    def log_message(self, *a):  # quiet
        pass

    def do_GET(self):  # noqa: N802
        body = self.files.get(self.path)
        if body is None:
            self.send_error(404)
            return
        rng = self.headers.get("Range")
        start, end = 0, len(body) - 1
        if rng and self.path not in self.no_range:
            a, b = rng.removeprefix("bytes=").split("-")
            start, end = int(a), int(b) if b else len(body) - 1
            end = min(end, len(body) - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
        else:
            self.send_response(200)
        chunk = body[start : end + 1]
        self.send_header("Content-Length", str(len(chunk)))
        self.end_headers()
        cut = self.flaky.pop(self.path, None)
        if cut is not None and len(chunk) > cut:
            self.wfile.write(chunk[:cut])
            self.wfile.flush()
            self.connection.shutdown(2)
            return
        self.wfile.write(chunk)


@pytest.fixture()
def server() -> Iterator[str]:
    _Handler.files, _Handler.flaky, _Handler.no_range = {}, {}, set()
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def test_contracts_load_and_cover_every_source():
    c = load_contracts()
    assert set(c) == {
        "partd_prescriber_drug",
        "partd_prescriber",
        "partd_geo_drug",
        "open_payments_general",
        "leie_exclusions",
    }
    for contract in c.values():
        assert contract.keys and contract.required_columns
        assert set(contract.keys) <= set(contract.required_columns)


def test_header_check_is_case_insensitive_and_reports_extras():
    c = load_contracts()["leie_exclusions"]
    header = [h.lower() for h in c.required_columns] + ["NEWFIELD"]
    assert c.check_header(header) == ["NEWFIELD"]
    with pytest.raises(ContractError, match="EXCLDATE"):
        c.check_header([h for h in c.required_columns if h != "EXCLDATE"])


def test_discovery_parses_cms_catalog_and_fails_on_missing_year():
    catalog = {
        "dataset": [
            {
                "title": "Medicare Part D Prescribers - by Provider : 2024-12-03",
                "distribution": [
                    {"format": "API", "downloadURL": "x"},
                    {"mediaType": "text/csv", "downloadURL": "u24"},
                ],
            },
            {"title": "Medicare Part D Prescribers - by Provider and Drug : 2024-12-01", "distribution": []},
        ]
    }
    assert disc.from_cms_data_json(catalog, "Medicare Part D Prescribers - by Provider :") == {2024: "u24"}
    contract = load_contracts()["partd_prescriber"]
    with pytest.raises(disc.DiscoveryError, match="2020"):
        disc.discover(contract, fetch=lambda _url: json.dumps(catalog).encode())


def test_discovery_parses_open_payments_metastore():
    items = [
        {"title": "2024 General Payment Data", "distribution": [{"data": {"downloadURL": "https://x/a.csv"}}]},
        {"title": "2024 Research Payment Data", "distribution": [{"data": {"downloadURL": "https://x/r.csv"}}]},
    ]
    assert disc.from_open_payments(items, "General Payment Data") == {2024: "https://x/a.csv"}


def test_download_resumes_after_a_dropped_connection(server, tmp_path):
    body = b"x" * 50_000 + b"\n"
    _Handler.files["/big.csv"] = body
    _Handler.flaky["/big.csv"] = 10_000
    got = download(f"{server}/big.csv", tmp_path / "big.csv", retries=3)
    assert got.bytes == len(body) and (tmp_path / "big.csv").read_bytes() == body


def test_sample_download_stops_at_a_line_end_even_without_range_support(server, tmp_path):
    _Handler.files["/s.csv"] = LEIE.encode()
    _Handler.no_range.add("/s.csv")
    got = download(f"{server}/s.csv", tmp_path / "s.csv", sample_bytes=300)
    data = (tmp_path / "s.csv").read_bytes()
    assert got.truncated and data.endswith(b"\n") and len(data) <= 300


def test_land_writes_text_parquet_with_lineage_and_is_idempotent(server, tmp_path, caplog):
    _Handler.files["/UPDATED.csv"] = LEIE.encode()
    c = load_contracts()["leie_exclusions"]
    url = f"{server}/UPDATED.csv"
    m = land(c, "snapshot", url, tmp_path / "work", tmp_path / "out")
    assert m.rows == 2 and m.unlisted_columns == ["MIDNAME", "UPIN", "WAIVERDATE", "WVRSTATE"]
    df = duckdb.sql(f"select * from read_parquet('{tmp_path / 'out' / m.parquet_path}')").df()
    assert df.loc[0, "NPI"] == "1234567893" and df.loc[1, "NPI"] == "0000000000"  # text: leading zeros kept
    assert set(df["_source_sha256"]) == {m.source_sha256} and set(df["_source_url"]) == {url}
    assert not list((tmp_path / "work").glob("*.csv")), "the raw CSV is removed after conversion"

    caplog.set_level("INFO")
    again = land(c, "snapshot", url, tmp_path / "work", tmp_path / "out")
    assert again == m and "skipping" in caplog.text


def test_land_rejects_a_file_missing_a_required_column(server, tmp_path):
    _Handler.files["/bad.csv"] = LEIE.replace("EXCLDATE", "EXCL_DT").encode()
    with pytest.raises(ContractError):
        land(load_contracts()["leie_exclusions"], "snapshot", f"{server}/bad.csv", tmp_path / "w", tmp_path / "o")
    assert not (tmp_path / "o" / "_manifests").exists()


def test_land_sets_aside_a_malformed_line_and_records_it(server, tmp_path):
    _Handler.files["/one_bad.csv"] = (LEIE + '"A","B","C"\n').encode()
    m = land(load_contracts()["leie_exclusions"], "snapshot", f"{server}/one_bad.csv", tmp_path / "w", tmp_path / "o")
    assert (m.rows, m.rejected_rows) == (2, 1)
    rej = (
        duckdb.connect()
        .execute(f"select line, error_type from read_parquet('{tmp_path}/o/_rejects/leie_exclusions/snapshot.parquet')")
        .fetchall()
    )
    assert rej == [(4, "MISSING COLUMNS")]


def test_land_refuses_a_file_with_too_many_malformed_lines(server, tmp_path):
    from rxsentinel.ingest.land import RejectLimitError

    _Handler.files["/bad.csv"] = (LEIE + '"A","B"\n' * 3).encode()
    with pytest.raises(RejectLimitError):
        land(load_contracts()["leie_exclusions"], "snapshot", f"{server}/bad.csv", tmp_path / "w", tmp_path / "o")
    assert not list((tmp_path / "o").rglob("*.parquet.tmp"))


def test_land_reads_latin1_files(server, tmp_path):
    _Handler.files["/l1.csv"] = LEIE.replace("JANE", "JOSÉ").encode("latin-1")
    m = land(load_contracts()["leie_exclusions"], "snapshot", f"{server}/l1.csv", tmp_path / "w", tmp_path / "o")
    assert m.encoding == "latin-1"
    first = (
        duckdb.connect().execute(f"select FIRSTNAME from read_parquet('{tmp_path / 'o' / m.parquet_path}')").fetchone()
    )
    assert first == ("JOSÉ",)


def test_sample_fixture_tree_matches_contracts():
    """The committed sample tree (tests/fixtures/landing) must satisfy today's contracts."""
    root = Path(__file__).parent / "fixtures" / "landing" / "_manifests"
    contracts = load_contracts()
    manifests = list(root.rglob("*.json"))
    assert {p.parent.name for p in manifests} == set(contracts)
    for p in manifests:
        m = json.loads(p.read_text())
        contracts[m["source"]].check_header(m["columns"])


def test_cli_lists_and_lands_with_year_filter(server, tmp_path, monkeypatch, capsys):
    from rxsentinel.ingest import __main__ as cli

    _Handler.files["/UPDATED.csv"] = LEIE.encode()
    monkeypatch.setattr(cli, "discover", lambda c: {"snapshot": f"{server}/UPDATED.csv"})
    assert cli.main(["--source", "leie_exclusions", "--list"]) == 0
    assert "leie_exclusions\tsnapshot\t" in capsys.readouterr().out
    assert cli.main(["--source", "leie_exclusions", "--years", "snapshot", "--out", str(tmp_path / "o")]) == 0
    assert (tmp_path / "o" / "_manifests" / "leie_exclusions" / "snapshot.json").exists()
    with pytest.raises(SystemExit):
        cli.main(["--source", "nope"])


def test_unity_catalog_layout_names():
    from rxsentinel.uc import Layout

    lay = Layout(catalog="workspace")
    assert lay.volume_root == "/Volumes/workspace/rx_landing/files"
    assert lay.table(lay.gold, "risk_prescriber_year") == "workspace.rx_gold.risk_prescriber_year"
    assert lay.schemas == ["rx_landing", "rx_bronze", "rx_silver", "rx_gold", "rx_ops"]


def test_land_repairs_a_few_invalid_utf8_bytes_and_keeps_the_row(server, tmp_path):
    body = LEIE.encode().replace(b"JANE", b"JA\xffNE")  # one stray byte in an otherwise UTF-8 file
    _Handler.files["/stray.csv"] = body + '"X","Ü","","","","","","","","","","","","","20200101","","",""\n'.encode()
    m = land(load_contracts()["leie_exclusions"], "snapshot", f"{server}/stray.csv", tmp_path / "w", tmp_path / "o")
    assert m.rows == 3 and m.rejected_rows == 0 and m.encoding == "utf-8 (repaired 1 bytes)"
    names = (
        duckdb.connect().execute(f"select FIRSTNAME from read_parquet('{tmp_path / 'o' / m.parquet_path}')").fetchall()
    )
    assert ("JA\ufffdNE",) in names and ("Ü",) in names
