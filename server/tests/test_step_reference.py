"""워치(건강 앱) 걸음수 참고 기록 — 수신(/api/health/steps-reference) · 관리자 비교 · 탈퇴 삭제 테스트."""
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_admin, get_current_user
from app.main import app
from app.models.daily_sleep import DailySleep
from app.models.daily_steps import DailySteps
from app.models.sleep_reference import SleepReferenceSession
from app.models.sleep_empty_night import SleepEmptyNight
from app.models.step_reference import StepReferenceDay
from app.models.site import UserSite
from app.models.user import User

TODAY = date(2026, 12, 6)


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 6, 3, 0, tzinfo=tz or timezone.utc)


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__, UserSite.__table__,
            DailySteps.__table__,
            DailySleep.__table__,
            SleepReferenceSession.__table__,
            StepReferenceDay.__table__,
            SleepEmptyNight.__table__,
        ],
    )
    Session = sessionmaker(bind=engine)
    with Session() as session:
        user = User(user_id="walker", password_hash="x")
        session.add(user)
        session.commit()
        session.refresh(user)
        yield session, user


@pytest.fixture
def client(db_session, monkeypatch):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: TODAY)
    monkeypatch.setattr("app.routers.admin.datetime", _FixedDatetime)
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_current_admin] = lambda: user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_reference_steps_saved_and_daily_steps_untouched(client, db_session):
    session, user = db_session
    session.add(DailySteps(user_id=user.id, day=TODAY, steps=4000, source="phone_sensor"))
    session.commit()

    res = client.post(
        "/api/health/steps-reference",
        json={"source": "healthkit", "days": [{"day": "2026-12-05", "steps": 8000}, {"day": "2026-12-06", "steps": 5200}]},
    )
    assert res.status_code == 200
    assert res.json() == {"saved": 2, "latest_day": "2026-12-06"}

    rows = {r.day: r for r in session.execute(select(StepReferenceDay)).scalars()}
    assert rows[TODAY].steps == 5200 and rows[TODAY].source == "healthkit"
    # 회원에게 보이는 걸음수는 그대로
    assert session.execute(select(DailySteps.steps)).scalar_one() == 4000


def test_reference_steps_same_day_replaced_and_out_of_range_dropped(client, db_session):
    session, _ = db_session
    client.post("/api/health/steps-reference", json={"source": "health_connect", "days": [{"day": "2026-12-06", "steps": 100}]})
    res = client.post(
        "/api/health/steps-reference",
        json={"source": "health_connect", "days": [{"day": "2026-12-06", "steps": 900}, {"day": "2025-01-01", "steps": 5}]},
    )
    assert res.json()["saved"] == 1
    rows = list(session.execute(select(StepReferenceDay)).scalars())
    assert [(r.day, r.steps) for r in rows] == [(TODAY, 900)]


def test_admin_overview_and_user_detail_compare_steps(client, db_session):
    session, user = db_session
    session.add_all(
        [
            DailySteps(user_id=user.id, day=TODAY, steps=4000, source="phone_sensor"),
            StepReferenceDay(user_id=user.id, day=TODAY, steps=6100, source="healthkit"),
            StepReferenceDay(user_id=user.id, day=date(2026, 12, 5), steps=7000, source="healthkit"),
        ]
    )
    session.commit()

    ov = client.get("/api/admin/health/overview?days=7").json()
    rows = {r["day"]: r for r in ov["steps_compare"]}
    assert rows["2026-12-06"]["watch_steps"] == 6100 and rows["2026-12-06"]["phone_steps"] == 4000
    assert rows["2026-12-05"]["phone_steps"] is None
    assert ov["daily"][0]["watch_steps_users"] == 1

    detail = client.get(f"/api/admin/users/{user.id}/health?days=3").json()
    by_day = {d["day"]: d for d in detail["days"]}
    assert by_day["2026-12-06"]["watch_steps"] == 6100 and by_day["2026-12-06"]["steps"] == 4000
    assert by_day["2026-12-04"]["watch_steps"] is None


def test_withdraw_deletes_reference_steps(db_session):
    from app.models.meal import Meal
    from app.models.meal_photo_deletion import MealPhotoDeletion
    from app.services import account

    session, user = db_session
    for model in (Meal, MealPhotoDeletion):
        model.__table__.create(session.get_bind(), checkfirst=True)
    session.add(StepReferenceDay(user_id=user.id, day=TODAY, steps=10, source="healthkit"))
    session.commit()
    account.anonymize_user(session, user)
    assert session.query(StepReferenceDay).count() == 0
