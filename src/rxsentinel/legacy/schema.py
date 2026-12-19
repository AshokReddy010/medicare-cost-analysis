"""The simulated legacy provider system in Oracle, and the checksum both sides of the migration agree on.

``RX_LEGACY`` is modelled the way an older payer system holds provider reference data: normalised tables with
surrogate keys, a specialty lookup, soft deletes (``ACTIVE_FLAG``) and a ``LAST_UPDATED_TS`` on every row, which
is what the incremental extract keys on. The schema is a schema-only account (no password, nobody logs in as
it); ``RX_EXTRACT`` is a read-only login used by the pipeline.

The reconciliation checksum is defined once here, in SQL for Oracle and as a Spark expression for silver, so
"the migration lost nothing" is a comparison of two numbers computed the same way.
"""

from __future__ import annotations

SCHEMA = "RX_LEGACY"
EXTRACT_USER = "RX_EXTRACT"

# Each statement is run on its own; "already exists" errors are ignored so setup is re-runnable.
DDL: list[str] = [
    f"CREATE USER {SCHEMA} NO AUTHENTICATION",
    f"ALTER USER {SCHEMA} QUOTA 2G ON DATA",
    f"""CREATE TABLE {SCHEMA}.SPECIALTY (
        SPECIALTY_ID    NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        SPECIALTY_DESC  VARCHAR2(200) NOT NULL CONSTRAINT UQ_SPECIALTY_DESC UNIQUE,
        CREATED_TS      TIMESTAMP NOT NULL
    )""",
    f"""CREATE TABLE {SCHEMA}.PROVIDER (
        PROVIDER_ID     NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        NPI             VARCHAR2(10) NOT NULL CONSTRAINT UQ_PROVIDER_NPI UNIQUE,
        ENTITY_CD       VARCHAR2(1),
        LAST_ORG_NAME   VARCHAR2(200),
        FIRST_NAME      VARCHAR2(100),
        MIDDLE_INITIAL  VARCHAR2(10),
        CREDENTIALS     VARCHAR2(100),
        SPECIALTY_ID    NUMBER REFERENCES {SCHEMA}.SPECIALTY (SPECIALTY_ID),
        SPECIALTY_SRC   VARCHAR2(30),
        ACTIVE_FLAG     VARCHAR2(1) DEFAULT 'Y' NOT NULL CONSTRAINT CK_PROVIDER_ACTIVE CHECK (ACTIVE_FLAG IN ('Y','N')),
        CREATED_TS      TIMESTAMP NOT NULL,
        LAST_UPDATED_TS TIMESTAMP NOT NULL
    )""",
    f"CREATE INDEX {SCHEMA}.IX_PROVIDER_UPDATED ON {SCHEMA}.PROVIDER (LAST_UPDATED_TS)",
    f"""CREATE TABLE {SCHEMA}.PROVIDER_LOCATION (
        PROVIDER_ID     NUMBER PRIMARY KEY REFERENCES {SCHEMA}.PROVIDER (PROVIDER_ID),
        CITY            VARCHAR2(100),
        STATE_CD        VARCHAR2(2),
        ZIP5            VARCHAR2(5),
        LAST_UPDATED_TS TIMESTAMP NOT NULL
    )""",
    f"CREATE INDEX {SCHEMA}.IX_LOCATION_UPDATED ON {SCHEMA}.PROVIDER_LOCATION (LAST_UPDATED_TS)",
    f"""CREATE TABLE {SCHEMA}.STG_PROVIDER (
        NPI VARCHAR2(10), ENTITY_CD VARCHAR2(1), LAST_ORG_NAME VARCHAR2(200), FIRST_NAME VARCHAR2(100),
        MIDDLE_INITIAL VARCHAR2(10), CREDENTIALS VARCHAR2(100), SPECIALTY_DESC VARCHAR2(200),
        SPECIALTY_SRC VARCHAR2(30), CITY VARCHAR2(100), STATE_CD VARCHAR2(2), ZIP5 VARCHAR2(5)
    )""",
    f"""CREATE TABLE {SCHEMA}.SEED_LOG (
        DATA_YEAR NUMBER PRIMARY KEY, SYSTEM_TS TIMESTAMP NOT NULL, STAGED NUMBER, INSERTED NUMBER,
        UPDATED NUMBER, DEACTIVATED NUMBER, LOCATIONS_CHANGED NUMBER, SEEDED_AT TIMESTAMP DEFAULT SYSTIMESTAMP
    )""",
    f"""CREATE OR REPLACE VIEW {SCHEMA}.V_PROVIDER_CURRENT AS
        SELECT p.NPI, p.ENTITY_CD, p.LAST_ORG_NAME, p.FIRST_NAME, p.MIDDLE_INITIAL, p.CREDENTIALS,
               s.SPECIALTY_DESC, p.SPECIALTY_SRC, l.CITY, l.STATE_CD, l.ZIP5, p.ACTIVE_FLAG,
               GREATEST(p.LAST_UPDATED_TS, NVL(l.LAST_UPDATED_TS, p.LAST_UPDATED_TS)) AS LAST_UPDATED_TS
          FROM {SCHEMA}.PROVIDER p
          LEFT JOIN {SCHEMA}.SPECIALTY s ON s.SPECIALTY_ID = p.SPECIALTY_ID
          LEFT JOIN {SCHEMA}.PROVIDER_LOCATION l ON l.PROVIDER_ID = p.PROVIDER_ID""",
]

EXTRACT_GRANTS: list[str] = [
    f"GRANT CREATE SESSION TO {EXTRACT_USER}",
    *[f"GRANT READ ON {SCHEMA}.{t} TO {EXTRACT_USER}" for t in ("SPECIALTY", "PROVIDER", "PROVIDER_LOCATION")],
    f"GRANT READ ON {SCHEMA}.V_PROVIDER_CURRENT TO {EXTRACT_USER}",
]

# Columns compared by the reconciliation checksum, in order. Same list drives the Oracle SQL and the Spark
# expression; every value is coalesced to '' and joined with '|' (Oracle treats '' as NULL, so both sides
# must agree that "missing" and "empty" are the same thing).
CHECKSUM_COLUMNS = [
    "NPI",
    "ENTITY_CD",
    "LAST_ORG_NAME",
    "FIRST_NAME",
    "MIDDLE_INITIAL",
    "CREDENTIALS",
    "SPECIALTY_DESC",
    "CITY",
    "STATE_CD",
    "ZIP5",
    "ACTIVE_FLAG",
]


def oracle_checksum_sql(source: str = f"{SCHEMA}.V_PROVIDER_CURRENT") -> str:
    """Row count, distinct NPIs, active rows, and an order-independent checksum: the sum over rows of the
    first 32 bits of MD5(row string)."""
    row = " || '|' || ".join(f"NVL({c}, '')" for c in CHECKSUM_COLUMNS)
    return (
        "SELECT COUNT(*), COUNT(DISTINCT NPI), SUM(CASE WHEN ACTIVE_FLAG = 'Y' THEN 1 ELSE 0 END), "
        f"SUM(TO_NUMBER(SUBSTR(RAWTOHEX(STANDARD_HASH({row}, 'MD5')), 1, 8), 'XXXXXXXX')) FROM {source}"
    )


def spark_checksum_expr() -> str:
    """The same checksum as a Spark SQL aggregate over a frame that has the CHECKSUM_COLUMNS."""
    row = ", ".join(f"coalesce({c}, '')" for c in CHECKSUM_COLUMNS)
    return f"sum(cast(conv(substr(md5(concat_ws('|', {row})), 1, 8), 16, 10) as bigint))"
