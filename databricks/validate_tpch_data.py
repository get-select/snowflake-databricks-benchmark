#!/usr/bin/env python3
"""
Validate TPC-H SF1000 Dataset in Databricks

This script validates that TPC-H data has been correctly loaded into Databricks by:
1. Checking row counts match TPC-H SF1000 specification
2. Verifying table schemas
3. Running sample queries to ensure data quality
4. Checking that large tables have clustering applied

Clustering note
---------------
The Snowflake side of this benchmark reads SNOWFLAKE_SAMPLE_DATA.TPCH_SF1000,
which ships pre-clustered (LINEITEM on l_shipdate, ORDERS on o_orderdate) and
is maintained by Snowflake's Automatic Clustering. To compare query engines
rather than storage layouts, the Databricks copy must have equivalent
clustering — see databricks/apply_table_optimization.py.
"""

import sys
from pathlib import Path

# Add parent directory to path so we can import common modules
sys.path.insert(0, str(Path(__file__).parent.parent))

# Initialize centralized logging
from common.logging_config import get_logger
from config import (
    CATALOG,
    SCHEMA,
    SCALE_FACTOR,
    WAREHOUSES,
    DATABRICKS_HOST,
    DATABRICKS_TOKEN,
)
from common.connections import DatabricksConnection

logger = get_logger(__name__)

# Expected row counts for TPC-H SF1000
EXPECTED_ROW_COUNTS = {
    "region": 5,
    "nation": 25,
    "supplier": 10_000_000,  # 10M
    "customer": 150_000_000,  # 150M
    "part": 200_000_000,  # 200M
    "partsupp": 800_000_000,  # 800M
    "orders": 1_500_000_000,  # 1.5B
    "lineitem": 6_000_000_000,  # 6B
}


def get_databricks_connection():
    """Get Databricks connection using the connection abstraction layer."""
    if not DATABRICKS_HOST or not DATABRICKS_TOKEN:
        raise ValueError("DATABRICKS_HOST and DATABRICKS_TOKEN must be set in config")

    # Use the small warehouse for validation
    warehouse_id = WAREHOUSES["small"]

    return DatabricksConnection(
        host=DATABRICKS_HOST,
        token=DATABRICKS_TOKEN,
        warehouse_id=warehouse_id,
        catalog=CATALOG,
        schema=SCHEMA,
    )


def validate_row_counts():
    """Validate that table row counts match TPC-H specification."""
    logger.info("=" * 70)
    logger.info("VALIDATING ROW COUNTS")
    logger.info("=" * 70)

    connection = get_databricks_connection()
    connection.connect()

    try:
        all_valid = True

        for table, expected_count in EXPECTED_ROW_COUNTS.items():
            try:
                cursor = connection.get_cursor()
                cursor.execute(f"SELECT COUNT(*) as cnt FROM {table}")
                result = cursor.fetchone()
                actual_count = result[0] if result else 0

                # Allow some tolerance for very large tables (due to generation randomness)
                tolerance = 0.01  # 1% tolerance
                min_count = int(expected_count * (1 - tolerance))
                max_count = int(expected_count * (1 + tolerance))

                if min_count <= actual_count <= max_count:
                    match = "✅"
                    status = "PASS"
                else:
                    match = "❌"
                    status = "FAIL"
                    all_valid = False

                logger.info(
                    f"{match} {table:12s}: {actual_count:>15,} (expected: {expected_count:>15,}) - {status}"
                )

            except Exception as e:
                logger.error(f"❌ {table:12s}: ERROR - {e}")
                all_valid = False

    finally:
        connection.disconnect()

    return all_valid


# Tables we expect to have clustering applied (large tables only).
# nation/region are tiny (5/25 rows) so clustering is irrelevant.
EXPECTED_CLUSTERED_TABLES = {
    "lineitem",
    "orders",
    "partsupp",
    "customer",
    "part",
    "supplier",
}


def validate_table_properties():
    """Validate that large tables have clustering applied.

    The Snowflake side of this benchmark reads pre-clustered sample data,
    so the Databricks side must also be clustered for a fair engine
    comparison. Run databricks/apply_table_optimization.py if any large
    table is unclustered.
    """
    logger.info("\n" + "=" * 70)
    logger.info("VALIDATING TABLE CLUSTERING")
    logger.info("=" * 70)
    logger.info(
        "Large tables should be clustered to mirror Snowflake's pre-clustered "
        "TPCH_SF1000 sample data."
    )

    connection = get_databricks_connection()
    connection.connect()

    try:
        all_valid = True

        for table in EXPECTED_ROW_COUNTS.keys():
            try:
                cursor = connection.get_cursor()
                cursor.execute(f"DESCRIBE DETAIL {table}")
                columns = [c[0] for c in cursor.description]
                row = cursor.fetchone()
                details = dict(zip(columns, row)) if row else {}

                fmt = details.get("format", "unknown")
                partition_cols = details.get("partitionColumns") or []
                cluster_cols = details.get("clusteringColumns") or []

                logger.info(f"\n{table.upper()}:")
                logger.info(f"  Format: {fmt}")
                logger.info(
                    f"  Partition columns: {partition_cols if partition_cols else '(none)'}"
                )
                logger.info(
                    f"  Cluster columns:   {cluster_cols if cluster_cols else '(none)'}"
                )

                if table in EXPECTED_CLUSTERED_TABLES:
                    if cluster_cols:
                        logger.info("  ✅ Clustering present")
                    else:
                        logger.warning(
                            f"  ⚠ Large table '{table}' has NO clustering. "
                            "Run 'uv run databricks/apply_table_optimization.py' "
                            "for an apples-to-apples comparison against Snowflake."
                        )
                        all_valid = False

            except Exception as e:
                logger.error(f"  ❌ Error checking {table}: {e}")
                all_valid = False

    finally:
        connection.disconnect()

    return all_valid


def run_sample_queries():
    """Run sample queries to verify data quality."""
    logger.info("\n" + "=" * 70)
    logger.info("RUNNING SAMPLE QUERIES")
    logger.info("=" * 70)

    connection = get_databricks_connection()
    connection.connect()

    try:
        # Sample query 1: Check REGION table
        logger.info("\n1. Checking REGION table (should have 5 regions):")
        cursor = connection.get_cursor()
        cursor.execute("SELECT r_name FROM region ORDER BY r_name")
        regions = [row[0] for row in cursor.fetchall()]
        logger.info(f"   Regions: {', '.join(regions)}")

        # Sample query 2: Check date ranges in ORDERS
        logger.info("\n2. Checking date range in ORDERS table:")
        cursor = connection.get_cursor()
        cursor.execute("""
            SELECT
                MIN(o_orderdate) as min_date,
                MAX(o_orderdate) as max_date,
                COUNT(DISTINCT o_orderdate) as distinct_dates
            FROM orders
        """)
        result = cursor.fetchone()
        logger.info(f"   Min date: {result[0]}")
        logger.info(f"   Max date: {result[1]}")
        logger.info(f"   Distinct dates: {result[2]:,}")

        # Sample query 3: Check LINEITEM aggregates
        logger.info("\n3. Running aggregate query on LINEITEM (may take a minute):")
        cursor = connection.get_cursor()
        cursor.execute("""
            SELECT
                l_returnflag,
                l_linestatus,
                COUNT(*) as count_order
            FROM lineitem
            WHERE l_shipdate <= DATE '1998-09-02'
            GROUP BY l_returnflag, l_linestatus
            ORDER BY l_returnflag, l_linestatus
        """)
        logger.info("   Return Flag | Line Status | Count")
        logger.info("   " + "-" * 45)
        for row in cursor.fetchall():
            logger.info(f"   {row[0]:11s} | {row[1]:11s} | {row[2]:>15,}")

        logger.info("\n✅ Sample queries completed successfully")

    finally:
        connection.disconnect()


def main():
    """Main entry point."""
    logger.info("=" * 70)
    logger.info("TPC-H SF1000 DATA VALIDATION")
    logger.info("=" * 70)
    logger.info(f"Catalog: {CATALOG}")
    logger.info(f"Schema: {SCHEMA}")
    logger.info(f"Scale Factor: SF{SCALE_FACTOR}")
    logger.info("=" * 70)

    try:
        # 1. Validate row counts
        counts_valid = validate_row_counts()

        # 2. Validate table properties
        props_valid = validate_table_properties()

        # 3. Run sample queries
        run_sample_queries()

        # Summary
        logger.info("\n" + "=" * 70)
        logger.info("VALIDATION SUMMARY")
        logger.info("=" * 70)

        if counts_valid and props_valid:
            logger.info("✅ All validations passed!")
            logger.info("\nNext steps:")
            logger.info("1. Review validation results above")
            logger.info("2. Ready to run benchmark: uv run databricks/benchmark.py")
            return 0
        else:
            logger.warning("⚠ Some validations failed - review results above")
            logger.info("\nBefore running benchmarks:")
            logger.info("1. Fix any row count mismatches")
            logger.info(
                "2. Apply clustering via 'uv run databricks/apply_table_optimization.py' "
                "if any large table is unclustered"
            )
            return 1

    except Exception as e:
        logger.error(f"\n❌ Validation error: {e}")
        logger.info("\nTroubleshooting:")
        logger.info("1. Ensure TPC-H data has been generated")
        logger.info("2. Check DATABRICKS_HOST and DATABRICKS_TOKEN are set")
        logger.info("3. Verify catalog and schema names in config.py")
        return 1


if __name__ == "__main__":
    exit(main())
