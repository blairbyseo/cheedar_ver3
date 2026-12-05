"""step_reference_days — 워치 등 건강 앱의 하루 걸음수 참고 보관

휴대폰 센서 걸음수(daily_steps)와 같은 날을 비교하기 위한 연구용 표. 관리자 화면에서만 본다.

Revision ID: 0033_step_reference_days
Revises: 0032_survey_v3_adult_variants
Create Date: 2026-12-06
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_step_reference_days"
down_revision: str | Sequence[str] | None = "0032_survey_v3_adult_variants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "step_reference_days",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("steps", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "day", "source", name="uq_step_reference_user_day_source"),
    )
    op.create_index("ix_step_reference_days_user_id", "step_reference_days", ["user_id"])
    op.create_index("ix_step_reference_days_day", "step_reference_days", ["day"])


def downgrade() -> None:
    op.drop_index("ix_step_reference_days_day", table_name="step_reference_days")
    op.drop_index("ix_step_reference_days_user_id", table_name="step_reference_days")
    op.drop_table("step_reference_days")
