"""RxSentinel API: the analyst view of the de-identified gold marts.

Read-only, served from a DuckDB file built by dbt (``serving/``). Every query is parameterised; the few column
names that vary (sort keys, features) come from fixed allow-lists, never from the request text.

    uvicorn rxsentinel.api.app:app --reload
"""

from __future__ import annotations

import math
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

import duckdb
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from rxsentinel import __version__

DB_PATH = Path(os.environ.get("RX_SERVING_DB", "data/serving.duckdb"))
WEB_DIST = Path(os.environ.get("RX_WEB_DIST", "app/web/dist"))

FEATURES: dict[str, dict[str, str]] = {
    "cost_per_beneficiary": {"label": "Drug cost per patient", "unit": "usd"},
    "brand_share": {"label": "Brand-name share of claims", "unit": "share"},
    "opioid_share": {"label": "Opioid share of claims", "unit": "share"},
    "opioid_la_share": {"label": "Long-acting opioid share", "unit": "share"},
    "day_supply_per_claim": {"label": "Days supplied per claim", "unit": "days"},
    "payments_usd": {"label": "Industry payments received", "unit": "usd"},
}
# must match the reasons written by rxsentinel.spark.gold.FEATURES
REASON_TEXT = [
    "drug cost per patient far above peers",
    "brand-name share far above peers",
    "opioid share of claims far above peers",
    "long-acting opioid share far above peers",
    "days supplied per claim far above peers",
    "industry payments received far above peers",
]
SORTS = {
    "risk": "risk_rank asc",
    "cost": "total_drug_cost desc",
    "opioid": "opioid_share desc",
    "payments": "payments_usd desc",
    "far_above": "far_above desc, risk_rank asc",
}

app = FastAPI(
    title="RxSentinel API",
    version=__version__,
    description="Medicare Part D prescriber outliers against their peers. Pseudonymous, analyst-level view. "
    "An outlier is a reason to look, never a finding of wrongdoing.",
)
app.add_middleware(GZipMiddleware, minimum_size=1024)

_local = threading.local()


@contextmanager
def db():
    con = getattr(_local, "con", None)
    if con is None:
        if not DB_PATH.exists():
            raise HTTPException(503, f"serving database not found at {DB_PATH}")
        con = duckdb.connect(str(DB_PATH), read_only=True, config={"threads": 2, "memory_limit": "256MB"})
        _local.con = con
    yield con


def rows(sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    with db() as con:
        cur = con.execute(sql, params or [])
        cols = [d[0] for d in cur.description]
        return [{c: _clean(v) for c, v in zip(cols, r, strict=True)} for r in cur.fetchall()]


def _has_lookup() -> bool:
    """Whether the serving build has mart_prescriber_lookup (builds before 2.1 do not)."""
    with db() as con:
        if not hasattr(_local, "has_lookup"):
            n = con.execute(
                "select count(*) from duckdb_tables() where table_name = 'mart_prescriber_lookup'"
            ).fetchall()[0][0]
            _local.has_lookup = n > 0
    return bool(_local.has_lookup)


def _history(prescriber_id: str) -> list[dict[str, Any]]:
    """A prescriber's rows in every year, read by peer group so the sorted table is not scanned end to end."""
    if not _has_lookup():
        return rows("select * from mart_prescriber_year where prescriber_id = ? order by data_year", [prescriber_id])
    groups = rows(
        "select data_year, specialty, state from mart_prescriber_lookup where prescriber_id = ? order by data_year",
        [prescriber_id],
    )
    out: list[dict[str, Any]] = []
    for g in groups:
        out += rows(
            "select * from mart_prescriber_year where data_year = ? and specialty is not distinct from ? "
            "and state is not distinct from ? and prescriber_id = ?",
            [g["data_year"], g["specialty"], g["state"], prescriber_id],
        )
    return out


def _clean(v: Any) -> Any:
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


def _year(year: int | None) -> int:
    latest = rows("select max(data_year) as y from mart_year_summary")[0]["y"]
    if year is None:
        return int(latest)
    if not rows("select 1 as ok from mart_year_summary where data_year = ?", [year]):
        raise HTTPException(404, f"no data for year {year}")
    return year


@app.get("/api/health")
def health() -> dict[str, Any]:
    ok = DB_PATH.exists()
    years = [r["data_year"] for r in rows("select data_year from mart_year_summary order by 1")] if ok else []
    return {"status": "ok" if ok else "no-data", "version": __version__, "years": years}


@app.get("/api/meta")
def meta() -> dict[str, Any]:
    def kind(k: str, order: str) -> list[str]:
        try:
            return [r["value"] for r in rows(f"select value from mart_meta where kind = ? order by {order}", [k])]
        except duckdb.CatalogException:  # older serving build without mart_meta: cheap fallbacks
            if k == "reason":
                return sorted(REASON_TEXT)
            col = "specialty" if k == "specialty" else "state"
            src = "mart_specialty_year" if k == "specialty" else "mart_year_summary"
            if k == "state":
                return [
                    r["state"]
                    for r in rows(
                        "select distinct state from mart_prescriber_year "
                        "where data_year = (select max(data_year) from mart_year_summary) "
                        "and state is not null order by 1"
                    )
                ]
            return [r[col] for r in rows(f"select {col} from {src} group by 1 order by sum(prescribers) desc")]

    return {
        "years": [r["data_year"] for r in rows("select data_year from mart_year_summary order by 1")],
        "specialties": kind("specialty", "n desc, value"),
        "states": kind("state", "value"),
        "features": FEATURES,
        "reasons": kind("reason", "value"),
    }


@app.get("/api/summary")
def summary(year: int | None = None) -> dict[str, Any]:
    y = _year(year)
    s = rows("select * from mart_year_summary where data_year = ?", [y])[0]
    trend = rows(
        "select data_year, prescribers_scored, prescribers_flagged, flagged_cost_share, drug_cost "
        "from mart_year_summary order by data_year"
    )
    by_reason = rows(
        "select trim(r) as reason, count(*) as prescribers from mart_prescriber_year, "
        "unnest(string_split(reasons, ';')) as t(r) where data_year = ? and is_flagged group by 1 order by 2 desc",
        [y],
    )
    specialties = rows(
        "select specialty, prescribers, flagged, flagged_rate from mart_specialty_year where data_year = ? "
        "and prescribers >= 100 order by flagged_rate desc limit 12",
        [y],
    )
    return {"year": y, "summary": s, "trend": trend, "by_reason": by_reason, "specialties": specialties}


@app.get("/api/worklist")
def worklist(
    year: int | None = None,
    specialty: str | None = None,
    state: str | None = Query(None, min_length=2, max_length=2),
    reason: str | None = None,
    flagged_only: bool = True,
    sort: Literal["risk", "cost", "opioid", "payments", "far_above"] = "risk",
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(25, ge=5, le=100),
) -> dict[str, Any]:
    y = _year(year)
    where: list[str] = ["data_year = ?"]
    params: list[Any] = [y]
    if specialty:
        where.append("specialty = ?")
        params.append(specialty)
    if state:
        where.append("state = ?")
        params.append(state.upper())
    if reason:
        where.append("reasons like ?")
        params.append(f"%{reason}%")
    if flagged_only:
        where.append("is_flagged")
    w = " and ".join(where)
    total = rows(f"select count(*) as n from mart_prescriber_year where {w}", params)[0]["n"]
    items = rows(
        f"select prescriber_id, specialty, state, peer_level, peer_count, total_claims, total_drug_cost, "
        f"cost_per_beneficiary, opioid_share, brand_share, payments_usd, risk_score, risk_rank, far_above, reasons, "
        f"z_cost_per_beneficiary, z_brand_share, z_opioid_share, z_opioid_la_share, z_day_supply_per_claim, "
        f"z_payments_usd, excluded_after "
        f"from mart_prescriber_year where {w} order by {SORTS[sort]} limit ? offset ?",
        [*params, page_size, (page - 1) * page_size],
    )
    return {"year": y, "total": total, "page": page, "page_size": page_size, "items": items}


@app.get("/api/search")
def search(q: str = Query(..., min_length=3, max_length=13)) -> list[dict[str, Any]]:
    term = q.strip().upper()
    if not term.startswith("RX-"):
        term = "RX-" + term
    table = "mart_prescriber_lookup" if _has_lookup() else "mart_prescriber_year"
    return rows(
        "select prescriber_id, max(data_year) as latest_year, any_value(specialty) as specialty, "
        f"any_value(state) as state, max(risk_score) as max_risk_score from {table} "
        "where prescriber_id like ? group by 1 order by max_risk_score desc limit 10",
        [term + "%"],
    )


@app.get("/api/prescribers/{prescriber_id}")
def prescriber(prescriber_id: str, year: int | None = None) -> dict[str, Any]:
    hist = _history(prescriber_id)
    if not hist:
        raise HTTPException(404, "prescriber not found")
    years = [h["data_year"] for h in hist]
    y = year if year in years else max(years)
    current = next(h for h in hist if h["data_year"] == y)
    features = []
    for f, m in FEATURES.items():
        peers = rows(
            f"select median({f}) as p50, quantile_cont({f}, 0.9) as p90, quantile_cont({f}, 0.99) as p99, "
            f"avg(case when {f} is null then null when {f} < ? then 1.0 when {f} = ? then 0.5 else 0.0 end) as pct "
            f"from mart_prescriber_year "
            f"where data_year = ? and specialty = ? and state = ?",
            [current[f], current[f], y, current["specialty"], current["state"]],
        )
        p = peers[0] if peers else {}
        features.append(
            {
                "key": f,
                **m,
                "value": current[f],
                "z": current[f"z_{f}"],
                "peer_p50": p.get("p50"),
                "peer_p90": p.get("p90"),
                "peer_p99": p.get("p99"),
                "percentile": p.get("pct"),
            }
        )
    return {
        "prescriber_id": prescriber_id,
        "year": y,
        "current": current,
        "history": hist,
        "features": features,
        "reasons": [r.strip() for r in (current["reasons"] or "").split(";") if r.strip()],
    }


@app.get("/api/prescribers/{prescriber_id}/distribution")
def distribution(prescriber_id: str, feature: str, year: int | None = None, bins: int = Query(40, ge=10, le=80)):
    if feature not in FEATURES:
        raise HTTPException(422, f"unknown feature; choose from {list(FEATURES)}")
    me = [h for h in _history(prescriber_id) if year is None or h["data_year"] == year]
    if not me:
        raise HTTPException(404, "prescriber not found")
    m = {**me[-1], "v": me[-1][feature]}
    stats = rows(
        f"select quantile_cont({feature}, 0.005) as lo, quantile_cont({feature}, 0.995) as hi, count(*) as n "
        f"from mart_prescriber_year where data_year = ? and specialty = ? and state = ?",
        [m["data_year"], m["specialty"], m["state"]],
    )[0]
    lo, hi = stats["lo"] or 0.0, stats["hi"] or 1.0
    hi = max(hi, m["v"] or hi)
    width = (hi - lo) / bins if hi > lo else 1.0
    hist = rows(
        f"select least(greatest(floor(({feature} - ?) / ?), 0), ? - 1)::int as b, count(*) as n "
        f"from mart_prescriber_year where data_year = ? and specialty = ? and state = ? and {feature} is not null "
        f"group by 1 order by 1",
        [lo, width, bins, m["data_year"], m["specialty"], m["state"]],
    )
    counts = {h["b"]: h["n"] for h in hist}
    return {
        "feature": feature,
        **FEATURES[feature],
        "year": m["data_year"],
        "value": m["v"],
        "peers": stats["n"],
        "bins": [{"x0": lo + i * width, "x1": lo + (i + 1) * width, "n": counts.get(i, 0)} for i in range(bins)],
    }


@app.get("/api/prescribers/{prescriber_id}/drugs")
def drugs(prescriber_id: str, year: int | None = None) -> dict[str, Any]:
    y = rows(
        "select max(data_year) as y from mart_prescriber_drug where prescriber_id = ? and (? is null or data_year = ?)",
        [prescriber_id, year, year],
    )[0]["y"]
    if y is None:
        return {
            "year": year,
            "items": [],
            "note": "Drug detail is published for the 5,000 highest-ranked prescribers in each year only.",
        }
    items = rows(
        "select * exclude (prescriber_id) from mart_prescriber_drug where prescriber_id = ? and data_year = ? "
        "order by claims desc limit 40",
        [prescriber_id, y],
    )
    return {"year": y, "items": items}


@app.get("/api/study")
def study() -> dict[str, Any]:
    """Event-study estimates of the effect of a manufacturer's first payment on the paid brand's share."""
    est = rows("select * from mart_causal order by brand, event_time")
    brands: dict[str, dict[str, Any]] = {}
    for r in est:
        b = brands.setdefault(
            r["brand"],
            {
                "brand": r["brand"],
                "avg_post_att": r["avg_post_att"],
                "all_post_above_zero": r["all_post_above_zero"],
                "pre_trend_flag": r["pre_trend_flag"],
                "n_treated": r["brand_n_treated"],
                "points": [],
            },
        )
        b["points"].append({k: r[k] for k in ("event_time", "att", "lo", "hi", "n_treated")})
    ordered = sorted(brands.values(), key=lambda b: -(b["avg_post_att"] or 0))
    return {"brands": ordered}


@app.get("/api/validation")
def validation() -> dict[str, Any]:
    return {"rows": rows("select * from mart_validation order by data_year, score, k")}


@app.get("/api/quality")
def quality() -> dict[str, Any]:
    return {
        "expectations": rows(
            "select suite, expectation, kwargs, success, validated_at from mart_quality order by suite, expectation"
        )
    }


@app.exception_handler(duckdb.Error)
def _db_error(_, exc: duckdb.Error) -> JSONResponse:  # pragma: no cover - defensive
    return JSONResponse({"detail": "query failed"}, status_code=500)


# --- single-page app ---------------------------------------------------------------------------------------
if (WEB_DIST / "index.html").exists():  # pragma: no cover - exercised in the container
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(404)
        f = WEB_DIST / path
        return FileResponse(f if path and f.is_file() else WEB_DIST / "index.html")
