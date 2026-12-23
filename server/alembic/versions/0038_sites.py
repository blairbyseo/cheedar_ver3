"""기관 분리 — sites, user_sites, 관리자 계정 종류, 초대코드의 기관

추가만 하는 변경이다. 옛 서버 코드는 새 열·표를 몰라도 그대로 동작하므로
마이그레이션을 먼저 올리고 서버를 나중에 올려도 된다.
기존 관리자 계정은 기본값 덕분에 전부 'staff'·기관 없음이 되어 보이는 범위가 지금과 같다.

Revision ID: 0038_sites
Revises: 0037_sleep_user_edit
Create Date: 2026-12-23
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038_sites"
down_revision: str | Sequence[str] | None = "0037_sleep_user_edit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sites",
        sa.Column("code", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("code ~ '^[a-z0-9_]+$'", name="ck_sites_code_format"),
    )
    op.create_table(
        "user_sites",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "site_code", sa.String(40), sa.ForeignKey("sites.code"), nullable=False
        ),
        sa.Column(
            "tagged_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_user_sites_site_code", "user_sites", ["site_code"])

    op.add_column(
        "users",
        sa.Column(
            "admin_role", sa.String(16), nullable=False, server_default="staff"
        ),
    )
    op.create_check_constraint(
        "ck_users_admin_role", "users", "admin_role IN ('staff', 'super')"
    )
    op.add_column(
        "users",
        sa.Column(
            "admin_site_code", sa.String(40), sa.ForeignKey("sites.code"), nullable=True
        ),
    )
    op.add_column(
        "invite_codes",
        sa.Column(
            "site_code", sa.String(40), sa.ForeignKey("sites.code"), nullable=True
        ),
    )


def downgrade() -> None:
    op.drop_column("invite_codes", "site_code")
    op.drop_column("users", "admin_site_code")
    op.drop_constraint("ck_users_admin_role", "users", type_="check")
    op.drop_column("users", "admin_role")
    op.drop_index("ix_user_sites_site_code", table_name="user_sites")
    op.drop_table("user_sites")
    op.drop_table("sites")
