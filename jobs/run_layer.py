"""Databricks entry point: run one pipeline layer. Used by the job defined in databricks.yml."""

import argparse
import logging

from rxsentinel.spark.session import Env, get_spark


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("layer", choices=["bronze", "silver", "gold", "governance", "causal"])
    ap.add_argument("--run-id", default=None)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="causal only: compute and print, write nothing")
    mode.add_argument("--write", action="store_true", help="causal only: write results (the default)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    spark = get_spark()
    env = Env()
    if a.layer == "bronze":
        from rxsentinel.spark import bronze

        print(bronze.run(spark, env))
    elif a.layer == "silver":
        from rxsentinel.spark import silver

        silver.run(spark, env, a.run_id)
    elif a.layer == "gold":
        from rxsentinel.spark import gold

        gold.run(spark, env, a.run_id)
    elif a.layer == "causal":
        from rxsentinel.spark import causal

        print(causal.run(spark, env, write=not a.dry_run).to_string())
    else:
        from rxsentinel.spark import governance

        governance.run(spark, env)


if __name__ == "__main__":
    main()  # no sys.exit: Databricks' Python task treats SystemExit, even 0, as a failure
