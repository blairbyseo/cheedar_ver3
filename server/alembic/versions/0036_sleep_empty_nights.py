"""sleep_empty_nights — 측정은 했지만 수면 결과가 없는 밤의 이유와 30초 기록

Revision ID: 0036_sleep_empty_nights
Revises: 0035_survey_v3_c10_wording
Create Date: 2026-12-16
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036_sleep_empty_nights"
down_revision: str | Sequence[str] | None = "0035_survey_v3_c10_wording"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sleep_empty_nights",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("measured_minutes", sa.Integer(), nullable=False),
        sa.Column("candidate_minutes", sa.Integer(), nullable=False),
        sa.Column("gap_minutes", sa.Integer(), nullable=False),
        sa.Column("exit_reason", sa.String(length=160), nullable=True),
        sa.Column("exit_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("interrupted", sa.Boolean(), nullable=False),
        sa.Column("sensor_series", postgresql.JSONB(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("user_id", "started_at", name="uq_sleep_empty_user_started"),
    )
    op.create_index("ix_sleep_empty_nights_user_id", "sleep_empty_nights", ["user_id"])
    op.create_index("ix_sleep_empty_nights_day", "sleep_empty_nights", ["day"])


def downgrade() -> None:
    op.drop_index("ix_sleep_empty_nights_day", table_name="sleep_empty_nights")
    op.drop_index("ix_sleep_empty_nights_user_id", table_name="sleep_empty_nights")
    op.drop_table("sleep_empty_nights")
