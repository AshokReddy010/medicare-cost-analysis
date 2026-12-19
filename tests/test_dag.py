"""DAG integrity: imports cleanly, has the expected shape, and no task lacks retries."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("airflow")
pytest.importorskip("airflow.providers.databricks")

DAGS = Path(__file__).resolve().parents[1] / "orchestration" / "dags"


@pytest.fixture(scope="module")
def dag():
    from airflow.models import DagBag

    bag = DagBag(dag_folder=str(DAGS), include_examples=False)
    assert bag.import_errors == {}
    return bag.get_dag("rxsentinel_monthly")


def test_shape(dag):
    ids = set(dag.task_ids)
    assert {"source_years", "land", "legacy_oracle_extract", "databricks_medallion", "build_serving", "redeploy"} <= ids
    med = dag.get_task("databricks_medallion")
    assert med.upstream_task_ids == {"land", "legacy_oracle_extract"}
    assert dag.get_task("build_serving").upstream_task_ids == {"databricks_medallion"}


def test_policies(dag):
    assert dag.max_active_runs == 1 and not dag.catchup
    for t in dag.tasks:
        assert t.retries >= 3, t.task_id


def test_whole_run_has_a_timeout(dag):
    assert dag.dagrun_timeout is not None
