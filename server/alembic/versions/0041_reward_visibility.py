"""reward_visibility_changes — 현금 보상 노출 스위치와 변경 이력

추가만 하는 변경이다. 행이 없으면 꺼짐이므로 처음에는 아무 행도 넣지 않는다.

Revision ID: 0041_reward_visibility
Revises: 0040_photo_deletion_owner
Create Date: 2026-12-28
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041_reward_visibility"
down_revision: str | Sequence[str] | None = "0040_photo_deletion_owner"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reward_visibility_changes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "changed_by_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("changed_by_login", sa.String(255), nullable=False),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_table("reward_visibility_changes")
