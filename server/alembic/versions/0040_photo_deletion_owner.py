"""meal_photo_deletions.user_id — 남겨 둔 식단 사진이 어느 회원 것인지

회원이 탈퇴하면 전에 지우거나 바꿔서 남겨 둔 사진도 지워야 해서 주인을 적는다.
이미 적혀 있던 행은 분석 기록(meal_analysis_logs — 사진을 올릴 때 남는다)에서 올린 회원이
한 명으로 확인될 때만 채운다. 확인되지 않으면 비워 두고, 빈 행은 탈퇴로 지워지지 않는다.

Revision ID: 0040_photo_deletion_owner
Revises: 0039_meal_photo_deletions
Create Date: 2026-12-28
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040_photo_deletion_owner"
down_revision: str | Sequence[str] | None = "0039_meal_photo_deletions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("meal_photo_deletions", sa.Column("user_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_meal_photo_deletions_user_id",
        "meal_photo_deletions",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_meal_photo_deletions_user_id", "meal_photo_deletions", ["user_id"])
    op.execute(
        """
        UPDATE meal_photo_deletions AS d
        SET user_id = o.user_id
        FROM (
            SELECT image_path, min(user_id) AS user_id
            FROM meal_analysis_logs
            WHERE image_path IS NOT NULL
            GROUP BY image_path
            HAVING count(DISTINCT user_id) = 1
        ) AS o
        WHERE o.image_path = d.image_path
        """
    )


def downgrade() -> None:
    op.drop_index("ix_meal_photo_deletions_user_id", table_name="meal_photo_deletions")
    op.drop_constraint(
        "fk_meal_photo_deletions_user_id", "meal_photo_deletions", type_="foreignkey"
    )
    op.drop_column("meal_photo_deletions", "user_id")
