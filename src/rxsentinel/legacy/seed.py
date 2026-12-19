"""Play the legacy system: load one data year of Part D provider reference data into Oracle as that year's
changes.

Year *Y* is applied as if the legacy system processed it on 15 January of *Y+1*: new providers are inserted,
providers whose name, credentials, specialty or location changed are updated, and providers missing from the
year are soft-deleted (``ACTIVE_FLAG = 'N'``). Every touched row gets ``LAST_UPDATED_TS`` = that date, which
is what the incremental extract keys on. Unchanged rows are not touched, so the extract only moves changes.

Years must be applied in order; re-applying the latest year is a no-op.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from rxsentinel.legacy.schema import SCHEMA

log = logging.getLogger("rxsentinel")

STAGE_COLUMNS = [
    "NPI",
    "ENTITY_CD",
    "LAST_ORG_NAME",
    "FIRST_NAME",
    "MIDDLE_INITIAL",
    "CREDENTIALS",
    "SPECIALTY_DESC",
    "SPECIALTY_SRC",
    "CITY",
    "STATE_CD",
    "ZIP5",
]
SOURCE_COLUMNS = {  # Part D "by Provider" column -> staging column
    "Prscrbr_NPI": "NPI",
    "Prscrbr_Ent_Cd": "ENTITY_CD",
    "Prscrbr_Last_Org_Name": "LAST_ORG_NAME",
    "Prscrbr_First_Name": "FIRST_NAME",
    "Prscrbr_MI": "MIDDLE_INITIAL",
    "Prscrbr_Crdntls": "CREDENTIALS",
    "Prscrbr_Type": "SPECIALTY_DESC",
    "Prscrbr_Type_Src": "SPECIALTY_SRC",
    "Prscrbr_City": "CITY",
    "Prscrbr_State_Abrvtn": "STATE_CD",
    "Prscrbr_Zip5": "ZIP5",
}
WIDTHS = {
    "NPI": 10,
    "ENTITY_CD": 1,
    "LAST_ORG_NAME": 200,
    "FIRST_NAME": 100,
    "MIDDLE_INITIAL": 10,
    "CREDENTIALS": 100,
    "SPECIALTY_DESC": 200,
    "SPECIALTY_SRC": 30,
    "CITY": 100,
    "STATE_CD": 2,
    "ZIP5": 5,
}


class SeedOrderError(RuntimeError):
    pass


def system_ts(year: int) -> datetime:
    return datetime(year + 1, 1, 15, 2, 0, 0)


def clean_row(raw: dict[str, Any]) -> tuple[str | None, ...]:
    """Map one source row to staging values: trim, blank -> None, cut to the column width (logged by caller)."""
    out = []
    for src, col in SOURCE_COLUMNS.items():
        v = raw.get(src)
        v = None if v is None else str(v).strip() or None
        out.append(v[: WIDTHS[col]] if v else None)
    return tuple(out)


MERGE_SPECIALTY = f"""
MERGE INTO {SCHEMA}.SPECIALTY t
USING (SELECT DISTINCT SPECIALTY_DESC FROM {SCHEMA}.STG_PROVIDER WHERE SPECIALTY_DESC IS NOT NULL) s
   ON (t.SPECIALTY_DESC = s.SPECIALTY_DESC)
 WHEN NOT MATCHED THEN INSERT (SPECIALTY_DESC, CREATED_TS) VALUES (s.SPECIALTY_DESC, :ts)"""

MERGE_PROVIDER = f"""
MERGE INTO {SCHEMA}.PROVIDER t
USING (SELECT st.*, sp.SPECIALTY_ID FROM {SCHEMA}.STG_PROVIDER st
         LEFT JOIN {SCHEMA}.SPECIALTY sp ON sp.SPECIALTY_DESC = st.SPECIALTY_DESC) s
   ON (t.NPI = s.NPI)
 WHEN MATCHED THEN UPDATE SET
      t.ENTITY_CD = s.ENTITY_CD, t.LAST_ORG_NAME = s.LAST_ORG_NAME, t.FIRST_NAME = s.FIRST_NAME,
      t.MIDDLE_INITIAL = s.MIDDLE_INITIAL, t.CREDENTIALS = s.CREDENTIALS, t.SPECIALTY_ID = s.SPECIALTY_ID,
      t.SPECIALTY_SRC = s.SPECIALTY_SRC, t.ACTIVE_FLAG = 'Y', t.LAST_UPDATED_TS = :ts
      WHERE DECODE(t.ENTITY_CD, s.ENTITY_CD, 0, 1) + DECODE(t.LAST_ORG_NAME, s.LAST_ORG_NAME, 0, 1)
          + DECODE(t.FIRST_NAME, s.FIRST_NAME, 0, 1) + DECODE(t.MIDDLE_INITIAL, s.MIDDLE_INITIAL, 0, 1)
          + DECODE(t.CREDENTIALS, s.CREDENTIALS, 0, 1) + DECODE(t.SPECIALTY_ID, s.SPECIALTY_ID, 0, 1)
          + DECODE(t.SPECIALTY_SRC, s.SPECIALTY_SRC, 0, 1) + DECODE(t.ACTIVE_FLAG, 'Y', 0, 1) > 0
 WHEN NOT MATCHED THEN INSERT
      (NPI, ENTITY_CD, LAST_ORG_NAME, FIRST_NAME, MIDDLE_INITIAL, CREDENTIALS, SPECIALTY_ID, SPECIALTY_SRC,
       ACTIVE_FLAG, CREATED_TS, LAST_UPDATED_TS)
      VALUES (s.NPI, s.ENTITY_CD, s.LAST_ORG_NAME, s.FIRST_NAME, s.MIDDLE_INITIAL, s.CREDENTIALS, s.SPECIALTY_ID,
              s.SPECIALTY_SRC, 'Y', :ts, :ts)"""

DEACTIVATE = f"""
UPDATE {SCHEMA}.PROVIDER t SET t.ACTIVE_FLAG = 'N', t.LAST_UPDATED_TS = :ts
 WHERE t.ACTIVE_FLAG = 'Y' AND NOT EXISTS (SELECT 1 FROM {SCHEMA}.STG_PROVIDER s WHERE s.NPI = t.NPI)"""

MERGE_LOCATION = f"""
MERGE INTO {SCHEMA}.PROVIDER_LOCATION t
USING (SELECT p.PROVIDER_ID, st.CITY, st.STATE_CD, st.ZIP5 FROM {SCHEMA}.STG_PROVIDER st
         JOIN {SCHEMA}.PROVIDER p ON p.NPI = st.NPI) s
   ON (t.PROVIDER_ID = s.PROVIDER_ID)
 WHEN MATCHED THEN UPDATE SET t.CITY = s.CITY, t.STATE_CD = s.STATE_CD, t.ZIP5 = s.ZIP5, t.LAST_UPDATED_TS = :ts
      WHERE DECODE(t.CITY, s.CITY, 0, 1) + DECODE(t.STATE_CD, s.STATE_CD, 0, 1) + DECODE(t.ZIP5, s.ZIP5, 0, 1) > 0
 WHEN NOT MATCHED THEN INSERT (PROVIDER_ID, CITY, STATE_CD, ZIP5, LAST_UPDATED_TS)
      VALUES (s.PROVIDER_ID, s.CITY, s.STATE_CD, s.ZIP5, :ts)"""


def apply_year(con: Any, year: int, rows: Iterable[dict[str, Any]], batch: int = 20_000) -> dict[str, int]:
    """Stage the year's rows and apply them as one transaction. Returns change counts."""
    cur = con.cursor()
    cur.execute(f"SELECT NVL(MAX(DATA_YEAR), 0) FROM {SCHEMA}.SEED_LOG")
    latest = int(cur.fetchone()[0])
    if year < latest:
        raise SeedOrderError(f"year {year} is older than the latest applied year {latest}; apply years in order")

    ts = system_ts(year)
    cur.execute(f"TRUNCATE TABLE {SCHEMA}.STG_PROVIDER")
    insert = (
        f"INSERT INTO {SCHEMA}.STG_PROVIDER ({', '.join(STAGE_COLUMNS)}) "
        f"VALUES ({', '.join(':' + str(i + 1) for i in range(len(STAGE_COLUMNS)))})"
    )
    staged, seen = 0, set()
    buf: list[Sequence[str | None]] = []
    for raw in rows:
        r = clean_row(raw)
        if not r[0] or r[0] in seen:  # no NPI or a duplicate NPI: the legacy system's unique key would reject it
            continue
        seen.add(r[0])
        buf.append(r)
        if len(buf) >= batch:
            cur.executemany(insert, buf)
            staged += len(buf)
            buf.clear()
    if buf:
        cur.executemany(insert, buf)
        staged += len(buf)

    counts = {"staged": staged}
    cur.execute(MERGE_SPECIALTY, ts=ts)
    cur.execute(f"SELECT COUNT(*) FROM {SCHEMA}.PROVIDER")
    before = int(cur.fetchone()[0])
    cur.execute(MERGE_PROVIDER, ts=ts)
    merged = cur.rowcount
    cur.execute(f"SELECT COUNT(*) FROM {SCHEMA}.PROVIDER")
    counts["inserted"] = int(cur.fetchone()[0]) - before
    counts["updated"] = merged - counts["inserted"]
    cur.execute(DEACTIVATE, ts=ts)
    counts["deactivated"] = cur.rowcount
    cur.execute(MERGE_LOCATION, ts=ts)
    counts["locations_changed"] = cur.rowcount
    cur.execute(f"DELETE FROM {SCHEMA}.SEED_LOG WHERE DATA_YEAR = :y", y=year)
    cur.execute(
        f"INSERT INTO {SCHEMA}.SEED_LOG (DATA_YEAR, SYSTEM_TS, STAGED, INSERTED, UPDATED, DEACTIVATED, "
        "LOCATIONS_CHANGED) VALUES (:y, :ts, :s, :i, :u, :d, :l)",
        y=year,
        ts=ts,
        s=counts["staged"],
        i=counts["inserted"],
        u=counts["updated"],
        d=counts["deactivated"],
        l=counts["locations_changed"],
    )
    cur.execute(f"DELETE FROM {SCHEMA}.STG_PROVIDER")
    con.commit()  # one commit: the year is applied completely or not at all
    log.info("legacy year %d applied at %s: %s", year, ts.date(), counts)
    return counts
