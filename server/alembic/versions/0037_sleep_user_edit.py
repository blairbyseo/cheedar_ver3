"""daily_sleep — 회원이 고친 잠든·일어난 시각과 앱이 잰 원래 값, 회원이 "맞아요"라고 확인한 때

Revision ID: 0037_sleep_user_edit
Revises: 0036_sleep_empty_nights
Create Date: 2026-12-17
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_sleep_user_edit"
down_revision: str | Sequence[str] | None = "0036_sleep_empty_nights"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("daily_sleep", sa.Column("app_asleep_minutes", sa.Integer(), nullable=True))
    op.add_column("daily_sleep", sa.Column("app_bed_start", sa.DateTime(timezone=True), nullable=True))
    op.add_column("daily_sleep", sa.Column("app_wake_end", sa.DateTime(timezone=True), nullable=True))
    op.add_column("daily_sleep", sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("daily_sleep", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("daily_sleep", "confirmed_at")
    op.drop_column("daily_sleep", "edited_at")
    op.drop_column("daily_sleep", "app_wake_end")
    op.drop_column("daily_sleep", "app_bed_start")
    op.drop_column("daily_sleep", "app_asleep_minutes")
