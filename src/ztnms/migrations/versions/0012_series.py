"""Core: time series (TimescaleDB), last values on monitored items, poller cycles (M6, ADR-035).

``sample``/``sample_status`` are hypertables keyed by ``catalog_item.id`` (no foreign key: samples
outlive a catalog change and are removed by retention, not by cascades). ``sample_1h`` is a
continuous aggregate with real-time aggregation. Retention and compression policies are applied by
the poller from ``ZTNMS_RETENTION_*`` (so changing the environment changes the policy).

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.execute(
        "CREATE TABLE sample ("
        " time timestamptz NOT NULL,"
        " item_id integer NOT NULL,"
        " value double precision NOT NULL)"
    )
    op.execute(
        "SELECT create_hypertable('sample', 'time', chunk_time_interval => INTERVAL '1 day')"
    )
    op.execute("CREATE INDEX ix_sample_item_time ON sample (item_id, time DESC)")
    op.execute(
        "ALTER TABLE sample SET (timescaledb.compress, "
        "timescaledb.compress_segmentby = 'item_id', timescaledb.compress_orderby = 'time DESC')"
    )

    op.execute(
        "CREATE TABLE sample_status ("
        " time timestamptz NOT NULL,"
        " item_id integer NOT NULL,"
        " value_text text NOT NULL)"
    )
    op.execute(
        "SELECT create_hypertable('sample_status', 'time', "
        "chunk_time_interval => INTERVAL '7 days')"
    )
    op.execute("CREATE INDEX ix_sample_status_item_time ON sample_status (item_id, time DESC)")

    with op.get_context().autocommit_block():
        op.execute(
            "CREATE MATERIALIZED VIEW sample_1h WITH (timescaledb.continuous, "
            "timescaledb.materialized_only = false) AS "
            "SELECT time_bucket(INTERVAL '1 hour', time) AS bucket, item_id, "
            "avg(value) AS avg, min(value) AS min, max(value) AS max, count(*) AS n "
            "FROM sample GROUP BY 1, 2 WITH NO DATA"
        )
        op.execute(
            "SELECT add_continuous_aggregate_policy('sample_1h', "
            "start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 hour', "
            "schedule_interval => INTERVAL '30 minutes')"
        )

    op.add_column("monitored_item", sa.Column("last_value", sa.Float))
    op.add_column("monitored_item", sa.Column("last_text", sa.String(64)))
    op.add_column("monitored_item", sa.Column("last_at", TS))
    op.add_column("monitored_item", sa.Column("last_error", sa.String(200)))
    op.add_column("monitored_item", sa.Column("last_polled_at", TS))

    op.create_table(
        "poller_cycle",
        sa.Column("id", sa.BigInteger, nullable=False),
        sa.Column("at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("shard", sa.String(16), nullable=False),
        sa.Column("nodes", sa.Integer, nullable=False),
        sa.Column("items", sa.Integer, nullable=False),
        sa.Column("samples", sa.Integer, nullable=False),
        sa.Column("errors", sa.Integer, nullable=False),
        sa.Column("duration_ms", sa.Integer, nullable=False),
        sa.Column("lag_s", sa.Float, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_poller_cycle"),
    )
    op.create_index("ix_poller_cycle_at", "poller_cycle", ["at"])


def downgrade() -> None:
    op.drop_table("poller_cycle")
    for col in ("last_polled_at", "last_error", "last_at", "last_text", "last_value"):
        op.drop_column("monitored_item", col)
    with op.get_context().autocommit_block():
        op.execute("DROP MATERIALIZED VIEW IF EXISTS sample_1h")
    op.execute("DROP TABLE IF EXISTS sample_status")
    op.execute("DROP TABLE IF EXISTS sample")
