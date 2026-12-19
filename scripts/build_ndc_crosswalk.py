"""Build the NDC -> RxNorm -> ATC crosswalk for the drugs in the synthetic Part D events.

The synthetic PDE file identifies drugs by 11-digit NDC. Many of these NDCs are no longer marketed, so the FDA's
current NDC Directory covers only about half of the fills. The National Library of Medicine's RxNav service keeps
the history: ``ndcstatus`` resolves current and obsolete NDCs to an RxNorm concept, and RxClass returns that
concept's ATC classes. ATC is used for the adherence measure classes because it groups drugs the way the measures
do (statins C10AA, RAS antagonists C09, non-insulin diabetes drugs A10B, insulins A10A).

The result is committed as a reference file (``reference/ndc_atc.csv``) so builds are reproducible and offline;
this script is how it is refreshed. RxNav asks clients to stay under 20 requests per second.

    python scripts/build_ndc_crosswalk.py --pde <pde.csv or pde.parquet> --out reference/ndc_atc.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb

RXNAV = "https://rxnav.nlm.nih.gov/REST"
MAX_RPS = 15


class RateLimiter:
    def __init__(self, rps: float) -> None:
        self.gap = 1.0 / rps
        self.lock = threading.Lock()
        self.next = time.monotonic()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay = self.next - now
            self.next = max(now, self.next) + self.gap
        if delay > 0:
            time.sleep(delay)


LIMIT = RateLimiter(MAX_RPS)


def get_json(path: str, params: dict[str, str]) -> dict:
    url = f"{RXNAV}/{path}?{urllib.parse.urlencode(params)}"
    for attempt in range(6):
        LIMIT.wait()
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return dict(json.load(r))
        except Exception:
            time.sleep(2**attempt)
    raise RuntimeError(f"RxNav failed after retries: {url}")


def ndc_status(ndc: str) -> dict[str, str]:
    s = get_json("ndcstatus.json", {"ndc": ndc}).get("ndcStatus", {})
    return {"ndc": ndc, "status": s.get("status", ""), "rxcui": s.get("rxcui", ""), "concept": s.get("conceptName", "")}


def atc_classes(rxcui: str) -> list[tuple[str, str]]:
    d = get_json("rxclass/class/byRxcui.json", {"rxcui": rxcui, "relaSource": "ATC"})
    out = set()
    for item in d.get("rxclassDrugInfoList", {}).get("rxclassDrugInfo", []):
        c = item.get("rxclassMinConceptItem", {})
        if c.get("classId"):
            out.add((c["classId"], c.get("className", "")))
    return sorted(out)


def ingredients(rxcui: str) -> str:
    """Active ingredients of a concept (single or multiple-ingredient), pipe-joined: the PDC shift is per ingredient."""
    d = get_json(f"rxcui/{rxcui}/related.json", {"tty": "IN MIN"})
    names: set[str] = set()
    for group in d.get("relatedGroup", {}).get("conceptGroup", []) or []:
        if group.get("tty") == "IN":
            names.update(p["name"].lower() for p in group.get("conceptProperties", []) or [])
    if not names:  # obsolete concepts: fall back to the history service
        h = get_json(f"rxcui/{rxcui}/historystatus.json", {})
        comps = h.get("rxcuiStatusHistory", {}).get("derivedConcepts", {}).get("ingredientConcept", []) or []
        names.update(c.get("ingredientName", "").lower() for c in comps if c.get("ingredientName"))
    return "|".join(sorted(names))


def add_ingredients(src: Path, out: Path) -> None:
    rows = list(csv.DictReader(src.open()))
    rxcuis = sorted({r["rxcui"] for r in rows if r["rxcui"]})
    with ThreadPoolExecutor(max_workers=8) as ex:
        found = dict(zip(rxcuis, ex.map(ingredients, rxcuis), strict=True))
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=[*rows[0].keys(), "ingredients"])
        w.writeheader()
        for r in rows:
            w.writerow({**r, "ingredients": found.get(r["rxcui"], "")})
    print(f"ingredients for {sum(1 for v in found.values() if v):,} of {len(rxcuis):,} concepts")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pde")
    ap.add_argument("--out", required=True)
    ap.add_argument("--add-ingredients", help="existing crosswalk CSV to extend with ingredient names")
    a = ap.parse_args()
    if a.add_ingredients:
        add_ingredients(Path(a.add_ingredients), Path(a.out))
        return

    src = a.pde
    reader = (
        f"read_parquet('{src}')"
        if src.endswith(".parquet")
        else f"read_csv('{src}', delim='|', header=true, all_varchar=true, quote='')"
    )
    ndcs = [
        r[0]
        for r in duckdb.sql(f"select distinct PROD_SRVC_ID from {reader} where PROD_SRVC_ID is not null").fetchall()
    ]
    print(f"{len(ndcs):,} distinct NDCs")

    with ThreadPoolExecutor(max_workers=8) as ex:
        statuses = list(ex.map(ndc_status, ndcs))
    rxcuis = sorted({s["rxcui"] for s in statuses if s["rxcui"]})
    print(f"{sum(1 for s in statuses if s['rxcui']):,} NDCs resolved to {len(rxcuis):,} RxNorm concepts")
    with ThreadPoolExecutor(max_workers=8) as ex:
        classes = dict(zip(rxcuis, ex.map(atc_classes, rxcuis), strict=True))

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ndc", "ndc_status", "rxcui", "rxnorm_name", "atc_class_id", "atc_class_name"])
        for s in sorted(statuses, key=lambda x: x["ndc"]):
            cls = classes.get(s["rxcui"], []) or [("", "")]
            for cid, cname in cls:
                w.writerow([s["ndc"], s["status"], s["rxcui"], s["concept"], cid, cname])
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
