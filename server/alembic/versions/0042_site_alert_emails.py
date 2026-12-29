"""sites.alert_emails — 기관 회원의 위험 신호 알림을 받을 메일(쉼표 구분)

추가만 하는 변경이다. 비어 있으면 기본 수신자(SAFETY_ALERT_EMAILS)에게 간다.

Revision ID: 0042_site_alert_emails
Revises: 0041_reward_visibility
Create Date: 2026-12-29
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042_site_alert_emails"
down_revision: str | Sequence[str] | None = "0041_reward_visibility"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sites", sa.Column("alert_emails", sa.String(500), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("sites", "alert_emails")
