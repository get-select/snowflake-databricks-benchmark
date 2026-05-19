#!/usr/bin/env python3
"""
Apply clustering and OPTIMIZE to the benchmark schema tables.

Why this exists
---------------
The Snowflake side of this benchmark reads SNOWFLAKE_SAMPLE_DATA.TPCH_SF1000,
which ships pre-clustered by Snowflake:

    LINEITEM  -> CLUSTER BY (l_shipdate)
    ORDERS    -> CLUSTER BY (o_orderdate)

Automatic Clustering keeps that layout maintained at no cost to the user.

If we leave the Databricks copy as plain Delta with no clustering, every
read-side scenario (sequential, concurrent, DML) is comparing a clustered
table on Snowflake to an unclustered table on Databricks. That is not a
fair engine comparison; it is a layout comparison.

This script brings the Databricks layout into line with what a real
customer would have on Unity Catalog managed tables today: explicit
cluster keys on the large tables that match Snowflake's keys where they
exist, plus a single OPTIMIZE to physically reorganize the data.

Run after the TPC-H tables have been loaded, before benchmarking.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from common.connections import DatabricksConnection
from common.logging_config import get_logger
from config import (
    CATALOG,
    SCHEMA,
    DATABRICKS_HOST,
    DATABRICKS_TOKEN,
    WAREHOUSES,
)

logger = get_logger(__name__)

# Cluster keys chosen to match Snowflake's sample-data clustering where it
# exists, and to align with the dominant join/filter columns on the rest.
# nation/region are tiny (5/25 rows) so clustering is irrelevant.
CLUSTER_KEYS = {
    "lineitem": ["l_shipdate"],   # matches SNOWFLAKE_SAMPLE_DATA.TPCH_SF1000.LINEITEM
    "orders":   ["o_orderdate"],  # matches SNOWFLAKE_SAMPLE_DATA.TPCH_SF1000.ORDERS
    "partsupp": ["ps_partkey"],
    "customer": ["c_custkey"],
    "part":     ["p_partkey"],
    "supplier": ["s_suppkey"],
}


def apply_clustering(cursor, table: str, keys: list[str]) -> None:
    fq = f"{CATALOG}.{SCHEMA}.{table}"
    key_list = ", ".join(keys)

    logger.info(f"\n[{table}] CLUSTER BY ({key_list})")
    cursor.execute(f"ALTER TABLE {fq} CLUSTER BY ({key_list})")

    logger.info(f"[{table}] OPTIMIZE (physically clustering data)")
    cursor.execute(f"OPTIMIZE {fq}")

    logger.info(f"[{table}] done")


def main() -> int:
    logger.info("=" * 70)
    logger.info("APPLY TABLE OPTIMIZATION (clustering + OPTIMIZE)")
    logger.info("=" * 70)
    logger.info(f"Target: {CATALOG}.{SCHEMA}")
    logger.info("")

    admin_warehouse_id = WAREHOUSES.get("admin")
    if not admin_warehouse_id:
        logger.error(
            "DATABRICKS_ADMIN_WAREHOUSE not set in .env - required for setup queries"
        )
        return 1

    conn = DatabricksConnection(
        host=DATABRICKS_HOST,
        token=DATABRICKS_TOKEN,
        warehouse_id=admin_warehouse_id,
        catalog=CATALOG,
        schema=SCHEMA,
    )
    conn.connect()
    cursor = conn.connection.cursor()

    try:
        for table, keys in CLUSTER_KEYS.items():
            try:
                apply_clustering(cursor, table, keys)
            except Exception as e:
                logger.error(f"[{table}] failed: {e}")
                return 1

        logger.info("\n" + "=" * 70)
        logger.info("OPTIMIZATION COMPLETE")
        logger.info("=" * 70)
        logger.info(
            "Run 'uv run databricks/validate_tpch_data.py' to confirm clustering is in place."
        )
        return 0
    finally:
        cursor.close()
        conn.disconnect()


if __name__ == "__main__":
    sys.exit(main())
