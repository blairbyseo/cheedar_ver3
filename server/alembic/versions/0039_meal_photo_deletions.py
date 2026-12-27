"""meal_photo_deletions — 지워야 하는데 아직 못 지운 식단 사진 파일 목록

표 하나를 추가만 한다. 옛 서버 코드는 이 표를 몰라도 동작한다.
단, 옛 코드로 되돌릴 때는 그 전에 `alembic downgrade 0038_sites` 를 해야 한다
(옛 코드에는 이 파일이 없어 부팅 때 `alembic upgrade head` 가 실패한다).

Revision ID: 0039_meal_photo_deletions
Revises: 0038_sites
Create Date: 2026-12-28
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039_meal_photo_deletions"
down_revision: str | Sequence[str] | None = "0038_sites"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "meal_photo_deletions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("image_path", sa.String(255), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_tried_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("meal_photo_deletions")
