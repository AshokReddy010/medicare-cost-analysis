"""Find the download URL of each source file for each year from the publishers' own catalogs.

CMS publishes a DCAT catalog (data.cms.gov/data.json) whose dataset titles end in the data year, and Open
Payments has its own metastore API. Reading the catalogs instead of hard-coding URLs means a new year or a
re-issued file is picked up without a code change; an unexpected catalog shape fails loudly.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from rxsentinel.contracts import SourceContract
from rxsentinel.ingest.http import get_bytes

CMS_DATA_JSON = "https://data.cms.gov/data.json"
OPEN_PAYMENTS_METASTORE = (
    "https://openpaymentsdata.cms.gov/api/1/metastore/schemas/dataset/items?show-reference-ids=false"
)

Fetcher = Callable[[str], bytes]


class DiscoveryError(RuntimeError):
    pass


def _csv_url(distributions: list[dict[str, Any]]) -> str | None:
    for d in distributions:
        d = d.get("data", d)
        url = d.get("downloadURL") or ""
        if (
            d.get("mediaType") == "text/csv" or (d.get("format") or "").lower() == "csv" or url.lower().endswith(".csv")
        ) and url:
            return str(url)
    return None


def from_cms_data_json(catalog: dict[str, Any], title_prefix: str) -> dict[int | str, str]:
    """Map data year -> CSV URL for datasets titled '<prefix> : <YYYY-MM-DD>'."""
    out: dict[int | str, str] = {}
    for ds in catalog.get("dataset", []):
        title = ds.get("title", "")
        if not title.startswith(title_prefix):
            continue
        m = re.search(r":\s*(\d{4})-\d{2}-\d{2}\s*$", title)
        url = _csv_url(ds.get("distribution", []))
        if m and url:
            out[int(m.group(1))] = url
    return out


def from_open_payments(items: list[dict[str, Any]], title_suffix: str) -> dict[int | str, str]:
    """Map program year -> CSV URL for datasets titled '<YYYY> <suffix>'."""
    out: dict[int | str, str] = {}
    for ds in items:
        m = re.fullmatch(rf"(\d{{4}}) {re.escape(title_suffix)}", ds.get("title", "").strip())
        url = _csv_url(ds.get("distribution", []))
        if m and url:
            out[int(m.group(1))] = url
    return out


def discover(contract: SourceContract, fetch: Fetcher = get_bytes) -> dict[int | str, str]:
    """Return {year: url} for every year the contract asks for; fail if any year is not published."""
    kind = contract.discovery["kind"]
    found: dict[int | str, str]
    if kind == "static":
        found = {y: contract.discovery["url"] for y in contract.years}
    elif kind == "cms_data_json":
        found = from_cms_data_json(json.loads(fetch(CMS_DATA_JSON)), contract.discovery["title_prefix"])
    elif kind == "open_payments_metastore":
        found = from_open_payments(json.loads(fetch(OPEN_PAYMENTS_METASTORE)), contract.discovery["title_suffix"])
    else:
        raise DiscoveryError(f"{contract.name}: unknown discovery kind {kind!r}")
    missing = [y for y in contract.years if y not in found]
    if missing:
        raise DiscoveryError(f"{contract.name}: no published file for year(s) {missing}")
    return {y: found[y] for y in contract.years}
