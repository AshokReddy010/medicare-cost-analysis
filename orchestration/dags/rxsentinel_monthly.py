"""RxSentinel monthly pipeline, as an Airflow DAG.

Same steps the GitHub Actions workflows run, in one place with retries, SLAs and dependencies:

    discover/land (one mapped task per source-year)  ┐
    legacy Oracle incremental extract                ┼─> Databricks job (bronze → silver → gold ⇉ governance, causal)
                                                     ┘       └─> serving build (dbt + DuckDB) ─> redeploy the app

Connections and variables (never hard-coded):
    databricks_default   Databricks host + token
    oracle_wallet        (Variable) path of the unzipped wallet on the worker
    RX_*_PASSWORD        worker environment, from the secret backend
"""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow.decorators import dag, task
from airflow.models import Variable
from airflow.operators.bash import BashOperator
from airflow.providers.databricks.operators.databricks import DatabricksRunNowOperator

SOURCES = {
    "partd_prescriber": [2020, 2021, 2022, 2023, 2024],
    "partd_prescriber_drug": [2020, 2021, 2022, 2023, 2024],
    "partd_geo_drug": [2020, 2021, 2022, 2023, 2024],
    "open_payments_general": [2020, 2021, 2022, 2023, 2024],
    "leie_exclusions": ["snapshot"],
}

default_args = {
    "owner": "rxsentinel",
    "retries": 3,
    "retry_delay": timedelta(minutes=10),
    "retry_exponential_backoff": True,
    "execution_timeout": timedelta(hours=2),
}


@dag(
    dag_id="rxsentinel_monthly",
    description="Land CMS/OIG data, migrate legacy Oracle changes, run the Databricks medallion job, rebuild serving.",
    schedule="17 9 4 * *",
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(hours=12),
    default_args=default_args,
    tags=["rxsentinel", "healthcare", "databricks"],
    doc_md=__doc__,
)
def rxsentinel_monthly():
    @task
    def source_years() -> list[dict[str, str]]:
        return [{"source": s, "year": str(y)} for s, years in SOURCES.items() for y in years]

    land = BashOperator.partial(
        task_id="land",
        bash_command="python -m rxsentinel.ingest --source {{ params.source }} --years {{ params.year }} "
        "--work /tmp/rx/{{ params.source }}_{{ params.year }} --out /tmp/rx/out_{{ params.source }}_{{ params.year }} "
        "--publish",
        max_active_tis_per_dag=4,  # (SLAs are not supported on mapped tasks; the DAG-level timeout covers them)
    ).expand(params=source_years())

    legacy_extract = BashOperator(
        task_id="legacy_oracle_extract",
        bash_command="python -m rxsentinel.legacy extract --out /tmp/rx/legacy --publish",
        env={"ORACLE_WALLET_DIR": "{{ var.value.oracle_wallet }}"},
        append_env=True,
    )

    medallion = DatabricksRunNowOperator(
        task_id="databricks_medallion",
        databricks_conn_id="databricks_default",
        job_name="rxsentinel-pipeline",
        wait_for_termination=True,
        polling_period_seconds=60,
        sla=timedelta(hours=6),
    )

    serve = BashOperator(
        task_id="build_serving",
        bash_command="python -m rxsentinel.serve.download --out /tmp/rx/public && "
        "cd {{ var.value.get('rx_repo', '/opt/rxsentinel') }}/serving && "
        "RX_PUBLIC_DIR=/tmp/rx/public RX_SERVING_DB=/tmp/rx/serving.duckdb dbt build --profiles-dir .",
    )

    @task(trigger_rule="all_success")
    def redeploy() -> str:
        import urllib.request

        hook = Variable.get("render_deploy_hook_rx", default_var="")
        if not hook:
            return "no deploy hook configured"
        urllib.request.urlopen(urllib.request.Request(hook, method="POST"), timeout=30)
        return "deploy triggered"

    [land, legacy_extract] >> medallion >> serve >> redeploy()


rxsentinel_monthly()
