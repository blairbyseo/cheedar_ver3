"""meal_analysis_logs: 사진 판정 기록(직접 찍은 사진인지)

Revision ID: 0034_meal_photo_screening
Revises: 0033_step_reference_days
Create Date: 2026-12-04

스크린샷·받은 사진을 막던 것을 임시로 풀고, 판정 결과만 분석 기록에 남긴다.
기존 행은 모두 NULL (그때는 기록하지 않았다).
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_meal_photo_screening"
down_revision: str | Sequence[str] | None = "0033_step_reference_days"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("photo_source", sa.String(16)),
    ("photo_check", sa.String(24)),
    ("photo_has_capture_time", sa.Boolean()),
    ("photo_has_camera_maker", sa.Boolean()),
)


def upgrade() -> None:
    for name, type_ in _COLUMNS:
        op.add_column("meal_analysis_logs", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(_COLUMNS):
        op.drop_column("meal_analysis_logs", name)
