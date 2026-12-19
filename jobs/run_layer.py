"""Databricks entry point: run one pipeline layer. Used by the job defined in databricks.yml."""

import argparse
import logging
import sys

from rxsentinel.spark.session import Env, get_spark


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("layer", choices=["bronze", "silver", "gold"])
    ap.add_argument("--run-id", default=None)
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
    else:
        from rxsentinel.spark import gold

        gold.run(spark, env, a.run_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
