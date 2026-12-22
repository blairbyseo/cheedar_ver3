"""동기 점검 — 완료 화면의 누적 변화(점수·체중)와 관리자 조회 테스트."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_admin, get_current_user
from app.main import app
from app.models.motivation import MotivationCheck
from app.models.survey import SurveyKind, SurveyResponse, SurveyResponseStatus, SurveySchema
from app.models.user import User

NOW = datetime.now(timezone.utc)


@compiles(JSONB, "sqlite")
def _jsonb_as_json(*_args, **_kw) -> str:
    """설문 표의 JSONB 컬럼을 테스트용 SQLite 에서는 JSON 으로 만든다."""
    return "JSON"


@pytest.fixture
def env(monkeypatch):
    # 기본값 '{}'::jsonb 는 PostgreSQL 문법이라 SQLite 가 못 읽는다(테스트에서만 뺀다)
    for name in ("answers", "derived_flags"):
        monkeypatch.setattr(SurveyResponse.__table__.c[name], "server_default", None)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__, SurveySchema.__table__, SurveyResponse.__table__,
            MotivationCheck.__table__,
        ],
    )
    with sessionmaker(bind=engine)() as db:
        user = User(user_id="a", password_hash="x")
        db.add(user)
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_current_admin] = lambda: user
        try:
            yield TestClient(app), db, user
        finally:
            app.dependency_overrides.clear()


def _survey(db, user, kind, days_ago, imp, conf, weight, flags=None):
    db.add(SurveyResponse(
        user_id=user.id, schema_id=1, kind=kind, status=SurveyResponseStatus.COMPLETED,
        answers={"B-2-1": imp, "B-2-2": conf, "B-1": {"height": 170, "weight": weight}},
        derived_flags=flags or {}, completed_at=NOW - timedelta(days=days_ago),
    ))
    db.commit()


def _check(db, user, days_ago, imp, conf, weight=None):
    db.add(MotivationCheck(
        user_id=user.id, importance=imp, confidence=conf, weight_kg=weight,
        created_at=NOW - timedelta(days=days_ago),
    ))
    db.commit()


def _post(client, imp, conf, weight=None):
    res = client.post(
        "/api/motivation/checkin",
        json={"importance": imp, "confidence": conf, "weight_kg": weight},
    )
    assert res.status_code == 200, res.text
    return res.json()["history"]


def test_history_accumulates_from_first_survey(env):
    client, db, user = env
    _survey(db, user, SurveyKind.ONBOARDING, 40, 8, 5, 92)
    _check(db, user, 30, 7, 6, 91)
    _check(db, user, 20, 7, 7)  # 몸무게를 비운 주는 건너뛴다
    # 재설문 값은 자동으로 복사된 것 → 흐름에 넣지 않는다
    _survey(db, user, SurveyKind.RECURRING, 15, 7, 7, 91)
    assert _post(client, 9, 8, 89.5) == {
        "importance": [8, 7, 7, 9],
        "confidence": [5, 6, 7, 8],
        "weight_kg": [92.0, 91.0, 89.5],
    }


def test_weight_hidden_when_not_entered(env):
    client, db, user = env
    _survey(db, user, SurveyKind.ONBOARDING, 40, 8, 5, 92)
    _check(db, user, 30, 7, 6, 91)
    assert _post(client, 9, 8)["weight_kg"] == []


def test_weight_hidden_for_eating_high_risk(env):
    client, db, user = env
    _survey(db, user, SurveyKind.ONBOARDING, 40, 8, 5, 45, flags={"purging_flag": True})
    history = _post(client, 9, 8, 44)
    assert history["weight_kg"] == []
    assert history["importance"] == [8, 9]


def test_first_check_without_survey_scores(env):
    client, _, _ = env
    assert _post(client, 5, 4, 60) == {
        "importance": [5], "confidence": [4], "weight_kg": [60.0],
    }


def test_admin_baseline_is_first_survey(env):
    client, db, user = env
    _survey(db, user, SurveyKind.ONBOARDING, 40, 8, 5, 92)
    _check(db, user, 16, 7, 7, 90)
    _survey(db, user, SurveyKind.RECURRING, 15, 7, 7, 90)
    body = client.get(f"/api/admin/users/{user.id}/motivation").json()
    base = body["baseline"]
    assert (base["importance"], base["confidence"], base["weight_kg"]) == (8, 5, 92.0)
    assert [c["weight_kg"] for c in body["checks"]] == [90.0]
