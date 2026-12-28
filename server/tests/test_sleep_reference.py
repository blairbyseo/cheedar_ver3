"""워치(건강 앱) 수면 참고 기록 — 수신(/api/health/sleep-sessions) · 관리자 조회 테스트."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_admin, get_current_user
from app.main import app
from app.models.daily_sleep import DailySleep
from app.models.sleep_reference import SleepReferenceSession
from app.models.user import User


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine,
        tables=[User.__table__, DailySleep.__table__, SleepReferenceSession.__table__],
    )
    Session = sessionmaker(bind=engine)
    with Session() as session:
        user = User(user_id="watcher", password_hash="x")
        session.add(user)
        session.commit()
        session.refresh(user)
        yield session, user


@pytest.fixture
def client(db_session, monkeypatch):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 12, 1))
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_current_admin] = lambda: user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _session(**over):
    base = {
        "day": "2026-12-01",
        "start": "2026-11-30T14:00:00Z",  # KST 밤 11시
        "end": "2026-11-30T22:00:00Z",    # KST 아침 7시
        "source_name": "com.sec.android.app.shealth",
        "device_type": "watch",
        "stages": [
            {"start": "2026-11-30T14:00:00Z", "end": "2026-11-30T14:10:00Z", "stage": "awake"},
            {"start": "2026-11-30T14:10:00Z", "end": "2026-11-30T16:10:00Z", "stage": "light"},
            {"start": "2026-11-30T16:10:00Z", "end": "2026-11-30T17:10:00Z", "stage": "deep"},
            {"start": "2026-11-30T17:10:00Z", "end": "2026-11-30T18:40:00Z", "stage": "rem"},
            {"start": "2026-11-30T18:40:00Z", "end": "2026-11-30T22:00:00Z", "stage": "light"},
        ],
    }
    base.update(over)
    return base


def test_reference_session_saved_with_stages_and_daily_sleep_untouched(client, db_session):
    session, user = db_session
    res = client.post("/api/health/sleep-sessions", json={"sessions": [_session()]})
    assert res.status_code == 200, res.text
    assert res.json() == {"saved": 1}

    row = session.query(SleepReferenceSession).filter_by(user_id=user.id).one()
    assert row.day == date(2026, 12, 1)
    assert row.device_type == "watch"
    assert row.stages[0] == {"s": 0, "e": 600, "st": "awake"}
    assert row.stages[-1] == {"s": 16800, "e": 28800, "st": "light"}
    # 회원에게 보이는 수면(daily_sleep)은 건드리지 않는다
    assert session.query(DailySleep).count() == 0


def test_reference_session_same_start_is_replaced(client, db_session):
    session, user = db_session
    client.post("/api/health/sleep-sessions", json={"sessions": [_session(stages=[])]})
    client.post("/api/health/sleep-sessions", json={"sessions": [_session()]})
    session.expire_all()
    rows = session.query(SleepReferenceSession).filter_by(user_id=user.id).all()
    assert len(rows) == 1
    assert len(rows[0].stages) == 5


def test_reference_session_bad_ranges_dropped(client, db_session):
    session, _ = db_session
    res = client.post(
        "/api/health/sleep-sessions",
        json={
            "sessions": [
                _session(day="2026-09-01"),                      # 너무 오래됨
                _session(start="2026-11-30T22:00:00Z", end="2026-11-30T14:00:00Z"),  # 뒤집힘
                _session(start="2026-11-28T14:00:00Z"),          # 24시간 초과
            ]
        },
    )
    assert res.status_code == 200
    assert res.json() == {"saved": 0}
    assert session.query(SleepReferenceSession).count() == 0


def test_reference_session_clips_stages_to_session(client, db_session):
    session, _ = db_session
    stages = [
        {"start": "2026-11-30T13:50:00Z", "end": "2026-11-30T14:05:00Z", "stage": "light"},  # 앞이 삐져나옴
        {"start": "2026-11-30T23:00:00Z", "end": "2026-11-30T23:30:00Z", "stage": "deep"},   # 기록 밖
    ]
    client.post("/api/health/sleep-sessions", json={"sessions": [_session(stages=stages)]})
    row = session.query(SleepReferenceSession).one()
    assert row.stages == [{"s": 0, "e": 300, "st": "light"}]


def test_admin_reference_sleep_totals(client, db_session, monkeypatch):
    _, user = db_session
    client.post(
        "/api/health/sleep-sessions",
        json={
            "sessions": [
                _session(),
                # 단계 없는 낮잠 기록
                _session(
                    start="2026-12-01T04:00:00Z", end="2026-12-01T05:00:00Z",
                    stages=[], device_type=None,
                ),
            ]
        },
    )
    res = client.get(f"/api/admin/users/{user.id}/reference-sleep?days=30")
    assert res.status_code == 200, res.text
    nap, night = res.json()["sessions"]  # 최신부터
    assert nap["asleep_minutes"] == 60 and nap["has_stages"] is False
    assert night["has_stages"] is True
    assert night["awake_minutes"] == 10
    assert night["light_minutes"] == 120 + 200
    assert night["deep_minutes"] == 60
    assert night["rem_minutes"] == 90
    assert night["asleep_minutes"] == 470
    assert len(night["stages"]) == 5


def test_withdraw_deletes_reference_sessions(client, db_session, monkeypatch):
    session, user = db_session
    client.post("/api/health/sleep-sessions", json={"sessions": [_session()]})
    assert session.query(SleepReferenceSession).count() == 1

    from app.models.daily_steps import DailySteps
    from app.models.meal import Meal
    from app.models.meal_photo_deletion import MealPhotoDeletion
    from app.models.sleep_empty_night import SleepEmptyNight
    from app.models.step_reference import StepReferenceDay
    from app.services import account

    for model in (DailySteps, Meal, MealPhotoDeletion, StepReferenceDay, SleepEmptyNight):
        model.__table__.create(session.get_bind(), checkfirst=True)
    account.anonymize_user(session, user)
    assert session.query(SleepReferenceSession).count() == 0
