"""사전설문 v3: 19세 이상용 문구·선택지(variants) 추가 (스키마 통째 UPDATE)

Revision ID: 0032_survey_v3_adult_variants
Revises: 0031_sleep_reference_sessions
Create Date: 2026-12-04

학생 기준으로 쓰인 15문항(A-3·4·5·6·8·9, B-2-4, C-6-2, C-8-2, C-12-1·3, D-4-4,
E-1-3, E-1-5, F-2)에 ``variants`` 를 붙였다. A-1(나이)이 19 이상이면 프론트가 성인용
text/options 로 바꿔 보여주고, 나이를 모르거나 19 미만이면 원래 문항 그대로다.
문항 id·type·분기는 그대로라 채점(scoring/v3.py)은 영향이 없다 — 선택지가 바뀐 문항
(A-3·4·5·9, B-2-4, D-4-4, F-2)은 채점·채팅 개인화에서 쓰지 않는다.

런타임은 DB(survey_schemas)의 schema_json 을 읽으므로 0018 과 동일하게 활성 v3 행을
파일 내용으로 통째 UPDATE 한다. 기존 응답은 건드리지 않는다.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.services.survey.loader import load_schema

revision: str = "0032_survey_v3_adult_variants"
down_revision: str | Sequence[str] | None = "0031_sleep_reference_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_survey_schemas = sa.table(
    "survey_schemas",
    sa.column("version", sa.String()),
    sa.column("name", sa.String()),
    sa.column("description", sa.Text()),
    sa.column("schema_json", JSONB()),
)


def upgrade() -> None:
    schema_dict = load_schema("v3")
    op.execute(
        _survey_schemas.update()
        .where(_survey_schemas.c.version == "v3")
        .values(
            name=schema_dict["name"],
            description=schema_dict.get("description"),
            schema_json=schema_dict,
        )
    )


def downgrade() -> None:
    # 이전 스키마 본문을 보관하지 않으므로 정확히 되돌릴 수 없다. no-op.
    pass
