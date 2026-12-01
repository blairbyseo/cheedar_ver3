"""daily_sleep.sensor_series — 30초 칸별 밝기·움직임 센서 기록

조도센서(밝기)·가속도센서(움직임·폰 자세) 값을 칸별 배열로 담는다. 기록 전용이며 수면 판정에는
쓰지 않는다 — 며칠치를 모아 본 뒤 규칙에 넣을지 정한다. 형식은 app/schemas/health.py.
phone_mic 기록 중 센서 기록을 보내는 앱 버전만 채운다. 기존 행은 NULL.

Revision ID: 0030_sleep_sensor_series
Revises: 0029_sleep_detail_metrics
Create Date: 2026-11-30
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030_sleep_sensor_series"
down_revision: str | Sequence[str] | None = "0029_sleep_detail_metrics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "daily_sleep", sa.Column("sensor_series", postgresql.JSONB(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("daily_sleep", "sensor_series")
