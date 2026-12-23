"""Unity Catalog governance as code: groups, grants, column masks and row filters.

Three roles, matching docs/DESIGN.md §6:

* ``rx_analysts``                 gold only; person names masked; risk rows limited to the states mapped to
                                  their group in ``rx_ops.analyst_state_access``
* ``rx_integrity_investigators``  gold and silver; names visible; all states
* ``rx_engineers``                every layer, including quarantine and audit tables

Masks and filters are SQL functions in ``rx_ops`` and are attached to the tables, so they apply to every tool
that reads the tables (SQL editor, notebooks, BI connectors), not just to this app. The pipeline re-applies all of
it on every run, so the live state never drifts from this file.
"""

from __future__ import annotations

import logging
from datetime import UTC

from pyspark.sql import SparkSession

from rxsentinel.spark.session import Env

log = logging.getLogger("rxsentinel")

ANALYSTS, INVESTIGATORS, ENGINEERS = "rx_analysts", "rx_integrity_investigators", "rx_engineers"
GROUPS = [ANALYSTS, INVESTIGATORS, ENGINEERS]


def _member(group: str) -> str:
    # workspace-local groups (Free Edition) and account groups (full platform) both count
    return f"(is_account_group_member('{group}') OR is_member('{group}'))"


def statements(env: Env) -> list[str]:
    c = env.layout.catalog
    ops, silver, gold, bronze, landing = (
        env.layout.ops,
        env.layout.silver,
        env.layout.gold,
        env.layout.bronze,
        env.layout.landing,
    )
    privileged = f"({_member(INVESTIGATORS)} OR {_member(ENGINEERS)} OR {_member('admins')})"
    stmts = [
        f"CREATE TABLE IF NOT EXISTS {c}.{ops}.analyst_state_access (group_name STRING, state STRING) "
        "COMMENT 'Which analyst group may see risk rows for which state (row-level security).'",
        f"""CREATE OR REPLACE FUNCTION {c}.{ops}.mask_person_name(name STRING) RETURNS STRING
            COMMENT 'Shows a person name only to investigators, engineers and admins; others see an initial.'
            RETURN CASE WHEN {privileged} THEN name
                        WHEN name IS NULL THEN NULL ELSE concat(substr(name, 1, 1), '***') END""",
        f"""CREATE OR REPLACE FUNCTION {c}.{ops}.risk_row_filter(row_state STRING) RETURNS BOOLEAN
            COMMENT 'Analysts see risk rows only for the states mapped to one of their groups.'
            RETURN {privileged} OR EXISTS (
                SELECT 1 FROM {c}.{ops}.analyst_state_access a
                 WHERE a.state = row_state AND (is_account_group_member(a.group_name) OR is_member(a.group_name)))""",
        f"ALTER TABLE {c}.{silver}.provider_history ALTER COLUMN last_org_name SET MASK {c}.{ops}.mask_person_name",
        f"ALTER TABLE {c}.{silver}.provider_history ALTER COLUMN first_name SET MASK {c}.{ops}.mask_person_name",
        f"ALTER TABLE {c}.{silver}.exclusions ALTER COLUMN last_name SET MASK {c}.{ops}.mask_person_name",
        f"ALTER TABLE {c}.{silver}.exclusions ALTER COLUMN first_name SET MASK {c}.{ops}.mask_person_name",
        f"ALTER TABLE {c}.{gold}.dim_prescriber ALTER COLUMN last_org_name SET MASK {c}.{ops}.mask_person_name",
        f"ALTER TABLE {c}.{gold}.dim_prescriber ALTER COLUMN first_name SET MASK {c}.{ops}.mask_person_name",
        f"ALTER TABLE {c}.{gold}.risk_prescriber_year SET ROW FILTER {c}.{ops}.risk_row_filter ON (state)",
        f"GRANT USE CATALOG ON CATALOG {c} TO `{ANALYSTS}`",
        f"GRANT USE CATALOG ON CATALOG {c} TO `{INVESTIGATORS}`",
        f"GRANT USE CATALOG ON CATALOG {c} TO `{ENGINEERS}`",
        f"GRANT USE SCHEMA, SELECT ON SCHEMA {c}.{gold} TO `{ANALYSTS}`",
        f"GRANT EXECUTE ON FUNCTION {c}.{ops}.mask_person_name TO `{ANALYSTS}`",
        f"GRANT EXECUTE ON FUNCTION {c}.{ops}.risk_row_filter TO `{ANALYSTS}`",
        f"GRANT USE SCHEMA, SELECT ON SCHEMA {c}.{gold} TO `{INVESTIGATORS}`",
        f"GRANT USE SCHEMA, SELECT ON SCHEMA {c}.{silver} TO `{INVESTIGATORS}`",
    ]
    for s in (landing, bronze, silver, gold, ops):
        stmts.append(f"GRANT ALL PRIVILEGES ON SCHEMA {c}.{s} TO `{ENGINEERS}`")
    return stmts


def ensure_groups() -> None:  # pragma: no cover - needs a workspace
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    existing = {g.display_name for g in w.groups.list(attributes="displayName")}
    for g in GROUPS:
        if g not in existing:
            w.groups.create(display_name=g)
            log.info("created group %s", g)


def run(spark: SparkSession, env: Env | None = None) -> None:  # pragma: no cover - needs Unity Catalog
    """Apply everything. Masks and row filters always apply. A GRANT to a group that Unity Catalog cannot see
    (workspace-local groups on Databricks Free Edition are not account principals) is recorded as skipped in
    rx_ops.governance_audit instead of failing the run; on a full account the same statements succeed."""
    from datetime import datetime

    env = env or Env()
    try:
        ensure_groups()
    except Exception as e:  # noqa: BLE001 - group management may be unavailable on the plan
        log.warning("could not manage groups: %s", e)
    audit = []
    for stmt in statements(env):
        status = "applied"
        try:
            spark.sql(stmt)
        except Exception as e:
            if stmt.startswith("GRANT") and "PRINCIPAL_DOES_NOT_EXIST" in str(e):
                status = "skipped: principal is not a Unity Catalog account group"
                log.warning("%s -> %s", stmt, status)
            else:
                raise
        audit.append((stmt, status, datetime.now(UTC).replace(tzinfo=None)))
    spark.createDataFrame(audit, "statement string, status string, applied_at timestamp").write.format("delta").mode(
        "overwrite"
    ).saveAsTable(env.table(env.layout.ops, "governance_audit"))
    applied = sum(a[1] == "applied" for a in audit)
    log.info("governance: %d of %d statements applied", applied, len(audit))
