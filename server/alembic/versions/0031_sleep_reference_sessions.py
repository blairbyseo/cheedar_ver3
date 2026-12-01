"""sleep_reference_sessions — 워치 등 건강 앱의 수면 기록(단계 구간 포함) 참고 보관

휴대폰 소리 측정(daily_sleep)과 같은 밤을 비교하기 위한 연구용 표. 관리자 화면에서만 본다.

Revision ID: 0031_sleep_reference_sessions
Revises: 0030_sleep_sensor_series
Create Date: 2026-12-01
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031_sleep_reference_sessions"
down_revision: str | Sequence[str] | None = "0030_sleep_sensor_series"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sleep_reference_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("source_name", sa.String(length=128), nullable=True),
        sa.Column("device_type", sa.String(length=32), nullable=True),
        sa.Column("stages", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "start_at", name="uq_sleep_reference_user_start"),
    )
    op.create_index(
        "ix_sleep_reference_sessions_user_id", "sleep_reference_sessions", ["user_id"]
    )
    op.create_index("ix_sleep_reference_sessions_day", "sleep_reference_sessions", ["day"])


def downgrade() -> None:
    op.drop_index("ix_sleep_reference_sessions_day", table_name="sleep_reference_sessions")
    op.drop_index("ix_sleep_reference_sessions_user_id", table_name="sleep_reference_sessions")
    op.drop_table("sleep_reference_sessions")
